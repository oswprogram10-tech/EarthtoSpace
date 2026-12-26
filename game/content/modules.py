"""Content modules in a running game (ETS-20-E01).

``ModuleRuntime`` belongs to one ``SimulationCore``. It keeps the records of the modules that are on (``SimState.module_blocks``: in the
hash, the save and the money and goods totals), runs their weekly steps and orders, and frees what they opened. No module is on in the
game as it ships, and no module here does anything by itself: a game gets one only when it is started with it.

Everything a module does goes through ``Context``. It runs with the state locked (``WriteGuard``) and on a draft of its own record:
either all of a step or order happens, or nothing. Money and goods move through ``ctx.ledger`` alone.
"""

from __future__ import annotations

import copy
import marshal
from collections.abc import Callable, Iterable, Mapping
from typing import Any

import numpy as np

from game.content.blocks import BLOCKS
from game.content.ledger import PURSES, REASON_KO, Ledger
from game.content.readers import READERS
from game.kernel.errors import RecordError, Refused, RegistrationError
from game.kernel.guard import WriteGuard
from game.kernel.modules import ModuleSet, ModuleSpec, OrderSpec, StepSpec, field_error
from game.kernel.records import freeze, new_record, record_errors
from game.kernel.rng import keyed_float64
from game.kernel.triggers import holds
from game.kernel.week import WeekStep

FIELD = "module_blocks"
OFF, UNKNOWN, BAD_FIELDS, PLAYER_ONLY = "MODULE_OFF", "MODULE_ORDER_UNKNOWN", "MODULE_ORDER_FIELDS", "MODULE_PLAYER_ONLY"
REASONS = {OFF: "이 게임에는 이 모듈이 켜져 있지 않습니다", UNKNOWN: "이 모듈이 모르는 명령입니다", BAD_FIELDS: "명령의 항목이 맞지 않습니다",
           PLAYER_ONLY: "플레이어만 낼 수 있는 명령입니다", **REASON_KO}


class Context:
    """What a function of a module gets. ``state`` is read-only except the fields the module declared in ``writes``."""

    __slots__ = ("module", "state", "data", "ledger", "handle", "catalogs", "_events", "_new", "_blocks", "_spec")

    def __init__(self, runtime: "ModuleRuntime", spec: ModuleSpec, record: dict, events: list[dict], guard: WriteGuard | None) -> None:
        self.module = spec.id
        self.state = runtime.state
        self.data = record["data"] if guard is not None else freeze(record["data"])  # its own record: plain data only
        self.ledger = Ledger(runtime.state, record, guard)
        self.handle = runtime.handles.get(spec.id)  # what the module's ``open`` gave for this game
        self.catalogs = runtime.specs.catalogs
        self._spec, self._events, self._new, self._blocks = spec, events, [], getattr(runtime.state, FIELD)

    @property
    def week(self) -> int:
        return int(self.state.current_week)

    def random(self, *key: int | str) -> float:
        """A number in [0, 1) that depends only on the game's seed, the module, the week and ``key``. Moves no shared stream."""
        return keyed_float64(int(self.state.seed), self.module, self.week, *key)

    def other(self, module_id: str) -> Mapping[str, Any]:
        """The data of a module this one requires, read-only."""
        if module_id not in self._spec.requires:
            raise RecordError(f"{self.module}: {module_id}을(를) 필요한 모듈로 적지 않고 읽으려 했습니다")
        return freeze(self._blocks[module_id]["data"])

    def events(self, kind: str) -> tuple[Mapping[str, Any], ...]:
        """What was reported so far this week, by the game or a module, in the order it happened."""
        return tuple(freeze(e) for e in (*self._events, *self._new) if e.get("type") == kind)

    def report(self, kind: str, **fields: Any) -> None:
        """Reports an event the module declared. It is kept only if the step or order goes through."""
        spec = next((e for e in self._spec.events if e.type == kind), None)
        why = "선언하지 않은 이벤트" if spec is None else field_error(spec.fields, fields)
        if why:
            raise RecordError(f"{self.module}: {kind}: {why}")
        self._new.append({"type": kind, "week": self.week, "module": self.module, **fields})

    def holds(self, condition: Mapping[str, Any], country: int) -> bool:
        return holds(condition, READERS, self.state, country)


def _copy(value: Any) -> Any:
    return value.copy() if isinstance(value, np.ndarray) else copy.deepcopy(value)


def _note(exc: BaseException, failed: Iterable[BaseException]) -> None:
    for other in failed:
        exc.add_note(f"그 밖에 모듈을 닫지 못했습니다: {type(other).__name__}: {other} ({'; '.join(other.__notes__)})")


class ModuleRuntime:
    def __init__(self, specs: ModuleSet, state: Any) -> None:
        """For a state that may already hold records (a loaded game): each must be of a module of the set, in its version."""
        self.specs, self.state = specs, state
        self.handles: dict[str, Any] = {}
        blocks = getattr(state, FIELD)
        problems = list(record_errors(blocks))
        for mid in sorted(blocks) if not problems else ():
            spec = specs.get(mid)
            if spec is None:
                problems.append(f"모듈 {mid}이(가) 이 게임에 없습니다")
            elif blocks[mid]["version"] != spec.version:
                problems.append(f"모듈 {mid}: 기록의 판 {blocks[mid]['version']}이(가) 모듈의 판 {spec.version}과(와) 다릅니다")
            elif lacking := sorted(set(spec.requires) - set(blocks)):
                problems.append(f"모듈 {mid}에 필요한 기록이 없습니다: {', '.join(lacking)}")
            elif spec.check is not None:
                problems.extend(f"모듈 {mid}: {p}" for p in self._look(spec, lambda ctx, s=spec: s.check(ctx.state, ctx.data)))
        if problems:
            raise RecordError("; ".join(problems[:3]))
        try:
            for spec in self.active:
                self._open(spec)
        except BaseException as exc:
            self.abandon(exc)  # nobody gets this object: what did open would stay open for ever
            raise

    @property
    def active(self) -> tuple[ModuleSpec, ...]:
        blocks = getattr(self.state, FIELD)
        return tuple(s for s in self.specs if s.id in blocks)

    def _open(self, spec: ModuleSpec) -> None:
        if spec.open is not None:
            self.handles[spec.id] = spec.open(self.specs.catalogs)

    def _close(self, module_id: str) -> None:
        if module_id in self.handles:
            handle, spec = self.handles.pop(module_id), self.specs[module_id]  # taken out first: never closed twice
            if spec.close is not None:
                spec.close(handle)

    def _close_all(self, module_ids: Iterable[str]) -> list[BaseException]:
        """Closes them in this order. One that fails to close keeps no other open; what they raised is returned."""
        failed: list[BaseException] = []
        for mid in module_ids:
            try:
                self._close(mid)
            except BaseException as exc:  # noqa: BLE001 - the others must still be closed; the caller raises or notes it
                exc.add_note(f"모듈 {mid}을(를) 닫는 중")
                failed.append(exc)
        return failed

    def close(self) -> None:
        """The game is over: frees everything, last opened first. Safe to call twice. If a module fails to close, the first failure
        is raised after all the others were closed."""
        if failed := self._close_all(reversed(list(self.handles))):
            _note(failed[0], failed[1:])
            raise failed[0]

    def abandon(self, exc: BaseException) -> None:
        """``close`` on the way out of the failure ``exc``: raises nothing, so ``exc`` stays the reason that is reported."""
        _note(exc, self._close_all(reversed(list(self.handles))))

    # --- one change, all or nothing ---------------------------------------------------------------------------------------
    def _look(self, spec: ModuleSpec, ask: Callable[[Context], Any]) -> Any:
        """Asks the module something. It can change nothing."""
        with WriteGuard(self.state, frozenset(), f"모듈 {spec.id}"):
            return ask(Context(self, spec, getattr(self.state, FIELD)[spec.id], [], None))

    def _change(self, spec: ModuleSpec, events: list[dict], act: Callable[[Context], None]) -> None:
        st, blocks = self.state, getattr(self.state, FIELD)
        draft = marshal.loads(marshal.dumps(blocks[spec.id]))  # plain data, checked at the last commit
        kept = {n: _copy(getattr(st, n)) for n in sorted(spec.writes)}
        guard = WriteGuard(st, spec.writes, f"모듈 {spec.id}")
        ctx = Context(self, spec, draft, events, guard)
        try:
            with guard:
                act(ctx)
            draft["data"] = ctx.data
            if problems := record_errors({spec.id: draft}):
                raise RecordError("; ".join(problems[:3]))
        except BaseException:
            ctx.ledger.undo()
            self._put_back(kept)
            raise
        blocks[spec.id] = draft
        events.extend(ctx._new)

    def _put_back(self, kept: Mapping[str, Any]) -> None:
        for name, value in kept.items():
            now = getattr(self.state, name)
            if isinstance(now, np.ndarray):
                now[...] = value
            else:
                setattr(self.state, name, value)

    # --- on and off, between two weeks ------------------------------------------------------------------------------------
    def switch_on(self, module_ids: Iterable[str], events: list[dict]) -> None:
        """Starts modules in this game, new or running. All of them, or on a failure none."""
        want, blocks = set(module_ids), getattr(self.state, FIELD)
        if unknown := sorted(want - {s.id for s in self.specs}):
            raise RegistrationError(f"no such module: {unknown}")
        if other := [b.name_of(getattr(self.state, b.field_name)) for b in BLOCKS.active(self.state) if b.field_name != FIELD]:
            raise RegistrationError(f"추가 모듈은 시험 설정과 함께 켤 수 없습니다: {', '.join(other)}")
        done: list[str] = []
        held = {n: _copy(getattr(self.state, n)) for n in sorted({*PURSES.values(), "region_stockpile", "tick_goods_consumed"}.union(
            *(self.specs[m].writes for m in want)))}
        told = len(events)
        try:
            for spec in self.specs:
                if spec.id not in want or spec.id in blocks:
                    continue
                if lacking := sorted(set(spec.requires) - set(blocks)):
                    raise RegistrationError(f"module {spec.id} needs {lacking} to be on")
                blocks[spec.id] = new_record(spec.version, {})
                done.append(spec.id)
                self._open(spec)
                if spec.start is not None:
                    self._change(spec, events, lambda ctx, s=spec: setattr(ctx, "data", s.start(ctx)))
        except BaseException as exc:
            _note(exc, self._close_all(reversed(done)))
            for mid in done:
                blocks.pop(mid, None)
            self._put_back(held)
            del events[told:]
            raise

    def switch_off(self, module_id: str, events: list[dict]) -> None:
        """Takes a module out of the running game. It must first pay back everything it holds."""
        blocks = getattr(self.state, FIELD)
        if module_id not in blocks:
            raise RegistrationError(f"module {module_id} is not on")
        if users := [s.id for s in self.active if module_id in s.requires]:
            raise RegistrationError(f"module {module_id} is needed by {users}")
        spec = self.specs[module_id]

        def leave(ctx: Context) -> None:
            if spec.stop is not None:
                spec.stop(ctx)
            rec = ctx.ledger._record
            if left := sorted(k for part in (rec["accounts"], rec["stock"]) for k, v in part.items() if v != 0.0):
                raise RecordError(f"모듈 {module_id}이(가) 돈이나 물자를 가진 채로는 뺄 수 없습니다: {left}")

        self._change(spec, events, leave)
        del blocks[module_id]
        self._close(module_id)

    # --- the week and the orders ------------------------------------------------------------------------------------------
    def week_steps(self) -> list[tuple[str, WeekStep]]:
        """(host step it runs after, step) of every module of the set; a module that is off is skipped when its turn comes."""
        def step(spec: ModuleSpec, s: StepSpec) -> WeekStep:
            return WeekStep(f"{spec.id}.{s.name}", lambda core, week: self._change(spec, core.last_week_events, s.run),
                            lambda core, week: spec.id in getattr(self.state, FIELD))

        return [(s.after, step(spec, s)) for spec in self.specs for s in spec.steps]

    def find_order(self, module_id: str, action: str) -> tuple[ModuleSpec, OrderSpec] | str:
        if module_id not in getattr(self.state, FIELD):
            return OFF
        spec = self.specs[module_id]
        order = next((o for o in spec.orders if o.action == action), None)
        return UNKNOWN if order is None else (spec, order)

    def why_not(self, spec: ModuleSpec, order: OrderSpec, country: int, args: Mapping[str, Any]) -> str | None:
        """The module's own answer to an order, before anything changes. A window may ask it too."""
        if field_error(order.fields, args):
            return BAD_FIELDS
        return self._look(spec, lambda ctx: order.check(ctx, country, freeze(args)))

    def carry_out(self, spec: ModuleSpec, order: OrderSpec, country: int, args: Mapping[str, Any], events: list[dict]) -> str | None:
        """Applies an accepted order. A refusal by the ledger on the way takes everything back: the reason, or None = done."""
        try:
            self._change(spec, events, lambda ctx: order.apply(ctx, country, freeze(args)))
        except Refused as no:
            return no.code
        return None

    def reason_text(self, module_id: str, code: str) -> str:
        spec = self.specs.get(module_id)
        return (spec.reasons.get(code) if spec is not None else None) or REASONS.get(code, code)
