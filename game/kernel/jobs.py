"""Independent work with one fixed result, however many threads do it.

A job names what it reads and what it writes, gets read-only inputs and returns its outputs; it never touches the shared store.
Jobs that do not depend on each other form a wave. The outputs of a wave are committed one after the other in the order of the
job ids, so the result does not depend on which thread was faster. Two jobs of one call may not write the same name.

ETS-20-E01 uses it nowhere in the weekly tick: the kernels there already run in parallel inside Numba, and moving a stage here is
a step of its own (it needs proof that the stage reads and writes only what it names).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import numpy as np

from game.kernel.errors import RegistrationError, WriteDenied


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


def _read_only(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        value = value.view()
        value.flags.writeable = False
    return value


def run_jobs(jobs: Iterable[Job], store: MutableMapping[str, Any], workers: int = 1) -> None:
    """Runs every job and commits its outputs to ``store``. A failing job raises, and nothing of its wave is committed."""
    plan = waves(jobs)
    pool = ThreadPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        for wave in plan:
            inputs = [{n: _read_only(store[n]) for n in sorted(j.reads)} for j in wave]
            results = list(pool.map(lambda p: p[0].work(p[1]), zip(wave, inputs))) if pool is not None \
                else [j.work(i) for j, i in zip(wave, inputs)]
            for j, res in zip(wave, results):
                if set(res) != j.writes:
                    raise WriteDenied(f"job {j.id} returned {sorted(res)}, not {sorted(j.writes)}")
            for res in results:
                for name in sorted(res):
                    store[name] = res[name]
    finally:
        if pool is not None:
            pool.shutdown()
