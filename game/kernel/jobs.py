"""Independent work with one fixed result, however many threads do it.

A job names what it reads and what it writes, gets its inputs apart from the store and returns its outputs; it never touches the
shared store. Jobs that do not depend on each other form a wave. The outputs of a wave are committed one after the other in the
order of the job ids, so the result does not depend on which thread was faster. Two jobs of one call may not write the same name.
When a job of a wave fails, nothing of that wave is committed; the waves before it stay.

What a value may be, as input and as output (``UnsupportedValue`` for anything else, before any job of the wave runs or any output
of it is committed):

* None, bool, int, float, complex, str, bytes and NumPy numbers: nobody can change them, they are passed as they are;
* a plain ndarray of fixed-width NumPy values, including records. Object references, dtype metadata and custom types are
  refused. A wave snapshots each distinct array once in immutable bytes unless the whole buffer is already bytes. Each job
  gets its own read-only header. Shape, dtype and values are preserved, not arbitrary strides or sharing between distinct views.
* list, tuple, dict, set, frozenset and read-only mappings (``MappingProxyType``) of these, also inside each other: every job gets
  containers of its own, in which one object used twice is still one object. It may change them; nobody else sees it. The arrays
  inside are windows as above. Building the containers costs time with their length, so big data belongs in an array.

Read-only outputs and arrays overlapping an input or an earlier output are copied on commit. Jobs must access only the
given values, return new storage or input views, and relinquish their outputs. The caller keeps the store stable during the
call. This is an API for cooperating jobs, not a sandbox for arbitrary Python or raw memory access.

ETS-20-E01 uses it nowhere in the weekly tick: the kernels there already run in parallel inside Numba, and moving a stage here is
a step of its own (it needs proof that the stage reads and writes only what it names).
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

import numpy as np

from game.kernel.errors import RegistrationError, UnsupportedValue, WriteDenied


@dataclass(frozen=True)
class Job:
    id: str
    reads: frozenset[str]
    writes: frozenset[str]
    work: Callable[[Mapping[str, Any]], Mapping[str, Any]]


def waves(jobs: Iterable[Job]) -> tuple[tuple[Job, ...], ...]:
    """Jobs in groups: a job comes after every job that writes something it reads."""
    left = {}
    writer: dict[str, str] = {}
    for j in sorted(jobs, key=lambda j: j.id):
        if j.id in left:
            raise RegistrationError(f"job twice: {j.id}")
        left[j.id] = j
        for name in sorted(j.writes):
            if name in writer:
                raise RegistrationError(f"jobs {writer[name]} and {j.id} both write {name}")
            writer[name] = j.id
    out: list[tuple[Job, ...]] = []
    while left:
        wave = tuple(j for j in left.values() if not any(writer.get(n) in left and writer[n] != j.id for n in j.reads))
        if not wave:
            raise RegistrationError(f"jobs wait for each other: {sorted(left)}")
        out.append(wave)
        for j in wave:
            del left[j.id]
    return tuple(out)


_PLAIN = frozenset({type(None), bool, int, float, complex, str, bytes}) | (frozenset(np.sctypeDict.values()) - {np.void, np.object_})


def _apart(value: Any, seen: dict[int, Any], array: Callable[[np.ndarray], np.ndarray]) -> Any:
    """``value`` in containers of its own, its arrays given by ``array``. ``seen``: what was already done, by id of the original."""
    kind = type(value)  # the type itself: a subclass may carry more than what is copied here
    if kind in _PLAIN:
        return value
    if id(value) in seen:
        return seen[id(value)]
    if kind is np.ndarray:
        out = array(value)
    elif kind is list:
        out = seen[id(value)] = []  # known before its content: a list may hold itself
        out.extend(value if _PLAIN.issuperset(map(type, value)) else [_apart(v, seen, array) for v in value])
    elif kind is dict or kind is MappingProxyType:
        new: dict = {}
        out = seen[id(value)] = new if kind is dict else MappingProxyType(new)
        new.update((_apart(k, seen, array), _apart(v, seen, array)) for k, v in value.items())
    elif kind in (tuple, set, frozenset):
        out = kind(_apart(v, seen, array) for v in value)
    else:
        raise UnsupportedValue(f"a value of type {kind.__module__}.{kind.__qualname__}")
    # A tuple may already have been rebuilt through a list it contains.
    return seen.setdefault(id(value), out)


def _check_dtype(dtype: np.dtype) -> None:
    """Even without object fields, a dtype can carry arbitrary Python state."""
    if dtype.hasobject:
        raise UnsupportedValue("an array of Python objects")
    if dtype.metadata is not None or (dtype.type is not np.void and dtype.type not in _PLAIN):
        raise UnsupportedValue("custom dtype or dtype metadata")
    if dtype.subdtype is not None:
        _check_dtype(dtype.base)
    for name in dtype.names or ():
        field, _, *title = dtype.fields[name]
        if type(name) is not str or (title and type(title[0]) is not str):
            raise UnsupportedValue("non-string field name or title")
        _check_dtype(field)


class _Snapshot:
    """Only bytes are shared. A read-only memoryview would expose the original via its public owner."""

    def __init__(self, value: np.ndarray) -> None:
        _check_dtype(value.dtype)
        self.source = value  # keep the id alive until the wave ends
        if 0 in value.strides and value.size:
            # Store broadcast axes once, even for a huge logical shape.
            value = value[tuple(slice(1) if stride == 0 else slice(None) for stride in value.strides)]
        self.shape = value.shape
        self.order = "F" if value.flags.f_contiguous else "C"
        owner = value.base
        while type(owner) is np.ndarray:
            owner = owner.base
        if type(owner) is bytes and len(owner) == value.nbytes and (value.flags.c_contiguous or value.flags.f_contiguous):
            self.data = owner
        else:
            self.data = value.tobytes(order=self.order)

    def window(self) -> np.ndarray:
        dtype = self.source.dtype
        if dtype.names is not None:
            dtype = deepcopy(dtype)  # even nested record field names can be reassigned
        out = np.ndarray(self.shape, dtype=dtype, buffer=self.data, order=self.order)
        return out if self.shape == self.source.shape else np.broadcast_to(out, self.source.shape)


class _Memory:
    """Input snapshots and ranges already claimed by the store or an output of this wave."""

    def __init__(self) -> None:
        self._from: list[int] = []  # the taken parts of the memory, apart from each other and in order
        self._to: list[int] = []
        self._snapshots: dict[int, _Snapshot] = {}

    def lend(self, value: np.ndarray) -> np.ndarray:
        if (snapshot := self._snapshots.get(id(value))) is None:
            self._snapshots[id(value)] = snapshot = _Snapshot(value)
            self.take(value)
        return snapshot.window()  # _apart reuses this header only within one job

    def take(self, value: np.ndarray) -> bool:
        """Adds the memory of ``value``. False: some of it was taken before."""
        if not value.nbytes:
            return True
        lo = hi = value.__array_interface__["data"][0]
        for n, stride in zip(value.shape, value.strides):
            lo, hi = lo + min(0, (n - 1) * stride), hi + max(0, (n - 1) * stride)
        hi += value.itemsize
        i, j = bisect_right(self._to, lo), bisect_left(self._from, hi)  # the parts i..j-1 overlap lo..hi
        free = i >= j
        if not free:
            lo, hi = min(lo, self._from[i]), max(hi, self._to[j - 1])
        self._from[i:j], self._to[i:j] = [lo], [hi]
        return free


def _inputs(job: Job, store: Mapping[str, Any], memory: _Memory) -> dict[str, Any]:
    """What the job gets."""
    given = {name: store[name] for name in sorted(job.reads)}  # held here, so no id in ``seen`` is used again meanwhile
    seen: dict[int, Any] = {}
    out = {}
    for name, value in given.items():
        try:
            out[name] = _apart(value, seen, memory.lend)
        except UnsupportedValue as exc:
            raise UnsupportedValue(f"job {job.id} reads {name}: {exc}") from None
    return out


def _outputs(job: Job, result: Mapping[str, Any], memory: _Memory) -> dict[str, Any]:
    """What is committed of a result."""
    def own(value: np.ndarray) -> np.ndarray:
        _check_dtype(value.dtype)
        if not value.flags.writeable or not memory.take(value):
            value = value.copy(order="K")
        return value

    if set(result) != job.writes:
        raise WriteDenied(f"job {job.id} returned {sorted(result)}, not {sorted(job.writes)}")
    out = {}
    for name in sorted(result):
        try:
            out[name] = _apart(result[name], {}, own)
        except UnsupportedValue as exc:
            raise UnsupportedValue(f"job {job.id} writes {name}: {exc}") from None
    return out


def run_jobs(jobs: Iterable[Job], store: MutableMapping[str, Any], workers: int = 1) -> None:
    """Runs every job and commits its outputs to ``store``. A failing job raises, and nothing of its wave is committed."""
    plan = waves(jobs)
    pool = ThreadPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        for wave in plan:
            memory = _Memory()
            inputs = [_inputs(j, store, memory) for j in wave]
            results = list(pool.map(lambda p: p[0].work(p[1]), zip(wave, inputs))) if pool is not None \
                else [j.work(i) for j, i in zip(wave, inputs)]
            ready = [_outputs(j, res, memory) for j, res in zip(wave, results)]
            for res in ready:
                store.update(res)
    finally:
        if pool is not None:
            pool.shutdown()
