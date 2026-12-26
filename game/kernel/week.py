"""The weekly tick as a list of named steps.

The host writes the whole week once, as stages of step names (``WeekPlan.build(stages=...)``), and registers a function for each
name. A name without a function, a function without a place, or a name used twice is refused at start: a step can neither get
lost nor run twice. Modules that the host's list does not know add their own step after a named one (``extra``); several at the
same place run in the order given, which is that of the ``ModuleSet``: what a module needs comes first, the rest by id.

A step reads and changes the game only through what it is given: ``run(host, tick)``. ``tick`` is the host's own object for
values one step hands to a later one within the same week; it is thrown away when the week ends.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from game.kernel.clock import StageClock
from game.kernel.errors import RegistrationError


@dataclass(frozen=True)
class WeekStep:
    id: str  # "<owner>.<what>", e.g. "treaty.open_week"
    run: Callable[[Any, Any], None]
    on: Callable[[Any, Any], bool] | None = None  # (host, tick): asked right before the step; None = always runs


@dataclass(frozen=True)
class WeekPlan:
    """Steps in their final order, each with the stage its time is booked on."""

    steps: tuple[tuple[str, WeekStep], ...]

    @classmethod
    def build(cls, stages: Iterable[tuple[str, tuple[str, ...]]], steps: Iterable[WeekStep],
              extra: Iterable[tuple[str, WeekStep]] = ()) -> "WeekPlan":
        """``stages``: (stage name, step ids in order). ``extra``: (after which step id, step)."""
        known: dict[str, WeekStep] = {}
        for s in steps:
            if s.id in known:
                raise RegistrationError(f"week step registered twice: {s.id}")
            known[s.id] = s
        order = [(stage, sid) for stage, ids in stages for sid in ids]
        placed = [sid for _stage, sid in order]
        twice = sorted({sid for sid in placed if placed.count(sid) > 1})
        missing = sorted(set(placed) - set(known))
        unplaced = sorted(set(known) - set(placed))
        if twice or missing or unplaced:
            raise RegistrationError(f"week plan: placed twice {twice}, no function {missing}, no place {unplaced}")
        added: dict[str, list[WeekStep]] = {}
        for after, s in extra:
            if after not in known:
                raise RegistrationError(f"week step {s.id}: there is no step {after!r} to run after")
            if s.id in known or any(s.id == x.id for xs in added.values() for x in xs):
                raise RegistrationError(f"week step registered twice: {s.id}")
            added.setdefault(after, []).append(s)
        out: list[tuple[str, WeekStep]] = []
        for stage, sid in order:
            out.append((stage, known[sid]))
            out.extend((stage, s) for s in added.get(sid, ()))
        return cls(tuple(out))

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(s.id for _stage, s in self.steps)

    def run(self, host: Any, tick: Any, clock: StageClock, spy: Callable[[str, bool], None] | None = None) -> None:
        """One week. A stage in which no step ran leaves no entry on the clock. ``spy(step id, done)`` is called right before
        and after every step that runs (measurement and audit tools only; it must not change anything)."""
        open_stage = ""
        for stage, step in self.steps:
            if step.on is not None and not step.on(host, tick):
                continue
            if open_stage and stage != open_stage:
                clock.close(open_stage)
            open_stage = stage
            if spy is None:
                step.run(host, tick)
            else:
                spy(step.id, False)
                step.run(host, tick)
                spy(step.id, True)
        if open_stage:
            clock.close(open_stage)
