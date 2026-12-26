"""What a content module is, and the checked set of modules a game runs with.

A module describes itself completely in one ``ModuleSpec``: its version and what it needs, the definitions it brings, the state
it keeps, the step it takes in the week, the orders it accepts, the events it reports and the host state it may write. The set is
checked as a whole when it is built, before any game starts, and never changes afterwards; ``plus`` and ``without`` give a new one.

Being in the set does not switch anything on. A module is on in a game only if that game was started with it: its record is then
part of the state, the hash and the save.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from game.kernel import KERNEL_API
from game.kernel.catalog import Catalog, Catalogs, Definition, Schema
from game.kernel.errors import RegistrationError
from game.kernel.migrate import check_steps

MODULE_ID = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
EVENT_TYPE = re.compile(r"[A-Z][A-Z0-9_]*")
FIELD_TYPES = (int, float, str, bool)


@dataclass(frozen=True)
class StepSpec:
    name: str
    after: str  # id of the host's week step it runs after
    run: Callable[[Any], None]  # (module context)


@dataclass(frozen=True)
class OrderSpec:
    action: str
    fields: Mapping[str, type]
    check: Callable[[Any, int, Mapping[str, Any]], str | None]  # (context, country row, args): a reason code refuses; reads only
    apply: Callable[[Any, int, Mapping[str, Any]], None]
    permission: str = ""  # host permission that is asked first ("" = none)
    player_only: bool = False


@dataclass(frozen=True)
class EventSpec:
    type: str
    fields: Mapping[str, type]


@dataclass(frozen=True)
class ModuleSpec:
    id: str
    version: int
    title: str
    kernel_api: int = KERNEL_API
    requires: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()  # definitions it refers to, "<kind>:<id>"
    kinds: tuple[Schema, ...] = ()  # kinds of definition it introduces, for itself and for modules and packs that build on it
    provides: tuple[Definition, ...] = ()
    writes: frozenset[str] = frozenset()  # host state fields its steps and orders may change (never a money or goods ledger)
    start: Callable[[Any], dict] | None = None  # (context) -> its data when it is switched on in a game
    stop: Callable[[Any], None] | None = None  # (context) pays back what it holds when it is taken out of a running game
    check: Callable[[Any, Mapping[str, Any]], list[str]] | None = None  # (state, data) -> problems of a loaded record
    migrations: Mapping[int, Callable[[dict], dict]] = field(default_factory=dict)  # n -> data of version n as n + 1
    steps: tuple[StepSpec, ...] = ()
    orders: tuple[OrderSpec, ...] = ()
    events: tuple[EventSpec, ...] = ()
    open: Callable[[Catalogs], Any] | None = None  # (definitions) -> what it keeps outside the state for one game, e.g. an index
    close: Callable[[Any], None] | None = None  # frees what ``open`` gave when that game is closed
    reasons: Mapping[str, str] = field(default_factory=dict)  # refusal code -> text for the player


@dataclass(frozen=True)
class HostFacts:
    """What the host offers to modules; the set is checked against it."""

    steps: frozenset[str] = frozenset()  # week steps a module step may follow
    fields: frozenset[str] = frozenset()  # state fields
    ledgers: frozenset[str] = frozenset()  # state fields only the host's ledger services may write
    permissions: frozenset[str] = frozenset()
    closed: frozenset[str] = frozenset()  # kinds a module may refer to but not add to, because the rules hold them in fixed tables
    catalogs: Catalogs = field(default_factory=lambda: Catalogs({}))


def _check(spec: ModuleSpec, host: HostFacts) -> None:
    def no(why: str) -> None:
        raise RegistrationError(f"module {spec.id}: {why}")

    if not MODULE_ID.fullmatch(spec.id):
        no("an id looks like 'area.name'")
    if spec.kernel_api != KERNEL_API:
        no(f"made for kernel API {spec.kernel_api}, this is {KERNEL_API}")
    check_steps(spec.migrations, spec.version, f"module {spec.id}")
    if spec.id in spec.requires or spec.id in spec.conflicts:
        no("requires or excludes itself")
    if unknown := sorted(spec.writes - host.fields):
        no(f"writes unknown state {unknown}")
    if closed := sorted(spec.writes & host.ledgers):
        no(f"writes a ledger directly {closed}; money and goods move only through the ledger services")
    names = [s.name for s in spec.steps]
    if len(set(names)) != len(names):
        no("a step name twice")
    if unknown := sorted({s.after for s in spec.steps} - host.steps):
        no(f"a step after an unknown week step {unknown}")
    actions = [o.action for o in spec.orders]
    if len(set(actions)) != len(actions):
        no("an order twice")
    for o in spec.orders:
        if o.permission and o.permission not in host.permissions:
            no(f"order {o.action}: unknown permission {o.permission}")
    for what, fields in [(o.action, o.fields) for o in spec.orders] + [(e.type, e.fields) for e in spec.events]:
        if bad := sorted(k for k, t in fields.items() if t not in FIELD_TYPES):
            no(f"{what}: fields {bad} are not int, float, str or bool")
    prefix = spec.id.replace(".", "_").upper() + "_"
    for e in spec.events:
        if not EVENT_TYPE.fullmatch(e.type) or not e.type.startswith(prefix):
            no(f"event {e.type} does not start with {prefix}")
        if {"type", "week", "module"} & set(e.fields):
            no(f"event {e.type}: type, week and module are filled in by the host")
    if any(d.owner != spec.id for d in spec.provides):
        no("provides a definition under another owner")
    if closed := sorted({d.kind for d in spec.provides} & host.closed):
        no(f"adds to {closed}: these are fixed tables of the rules, a definition alone would do nothing")
    if spec.close is not None and spec.open is None:
        no("closes what it never opened")


class ModuleSet:
    """Modules in an order in which each comes after what it requires; equal ranks by id, never by registration order."""

    def __init__(self, specs: Iterable[ModuleSpec] = (), host: HostFacts = HostFacts()) -> None:
        by_id: dict[str, ModuleSpec] = {}
        for s in specs:
            if s.id in by_id:
                raise RegistrationError(f"module registered twice: {s.id}")
            _check(s, host)
            by_id[s.id] = s
        order: list[ModuleSpec] = []
        left = dict(sorted(by_id.items()))
        while left:
            ready = next((s for s in left.values() if not (set(s.requires) & set(left))), None)
            if ready is None:
                raise RegistrationError(f"modules require each other in a circle: {sorted(left)}")
            order.append(left.pop(ready.id))
        for s in order:
            if missing := sorted(set(s.requires) - set(by_id)):
                raise RegistrationError(f"module {s.id} requires {missing}")
            if clash := sorted(set(s.conflicts) & set(by_id)):
                raise RegistrationError(f"module {s.id} cannot be together with {clash}")
        self.host = host
        self.catalogs = Catalogs.of(*host.catalogs.kinds.values(), *(Catalog(k) for s in order for k in s.kinds)).plus(
            d for s in order for d in s.provides)
        for s in order:
            if unknown := sorted(r for r in s.needs if r not in self.catalogs):
                raise RegistrationError(f"module {s.id} refers to definitions that do not exist: {unknown}")
        self._specs = tuple(order)
        self._by_id = by_id

    def __iter__(self) -> Iterator[ModuleSpec]:
        return iter(self._specs)

    def __len__(self) -> int:
        return len(self._specs)

    def __contains__(self, module_id: str) -> bool:
        return module_id in self._by_id

    def __getitem__(self, module_id: str) -> ModuleSpec:
        return self._by_id[module_id]

    def get(self, module_id: str) -> ModuleSpec | None:
        return self._by_id.get(module_id)

    def plus(self, *specs: ModuleSpec) -> "ModuleSet":
        return ModuleSet([*self, *specs], self.host)

    def without(self, module_id: str) -> "ModuleSet":
        """The set without one module. Refused while another module needs it or a definition it brings."""
        if module_id not in self._by_id:
            raise RegistrationError(f"no such module: {module_id}")
        return ModuleSet([s for s in self if s.id != module_id], self.host)

    def replaced(self, spec: ModuleSpec) -> "ModuleSet":
        return ModuleSet([spec if s.id == spec.id else s for s in self], self.host)


def owned_by(module_id: str, *definitions: Definition) -> tuple[Definition, ...]:
    """The definitions marked as the module's own, for ``ModuleSpec.provides``."""
    return tuple(replace(d, owner=module_id) for d in definitions)


def field_error(fields: Mapping[str, type], values: Mapping[str, Any]) -> str:
    """Why ``values`` do not fit ``fields`` ("" = they do). An int is accepted where a float is asked, nothing else is turned."""
    if set(fields) != set(values):
        return f"항목이 다릅니다 (필요 {sorted(fields)}, 받음 {sorted(values)})"
    for k, t in fields.items():
        v = values[k]
        ok = (type(v) in (int, float) and v == v and v not in (float("inf"), float("-inf"))) if t is float else type(v) is t
        if not ok:
            return f"{k}: {t.__name__} 값이 아닙니다 ({v!r})"
    return ""
