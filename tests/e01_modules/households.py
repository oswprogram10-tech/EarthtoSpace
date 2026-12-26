"""A sample for area A (people and society): age cohorts of every region that always add up to the people who really live there.

It has no effect on the game. What it proves: whole numbers that follow the real population week by week, permanent region codes
instead of rows, and a record that grew from version 1 (one number per region) to version 2 (three ages with a trade each)."""

from __future__ import annotations

import numpy as np

from game.kernel.modules import ModuleSpec, StepSpec

AGES, SHARE = ("child", "adult", "elder"), (30, 60, 10)  # TODO(balance): sample numbers, not used by the game
ID = "people.households"


def split(total: int, weights) -> list[int]:
    """``total`` people by weight, whole numbers, nobody lost: the rest goes to the largest remainders, equal ones in order."""
    whole = sum(weights) or 1
    out = [total * w // whole for w in weights]
    for i in sorted(range(len(weights)), key=lambda i: (-(total * weights[i] % whole), i))[: total - sum(out)]:
        out[i] += 1
    return out


def people(st) -> dict[str, int]:
    n = np.bincount(st.pop_region_id, weights=st.pop_size, minlength=st.region_id.shape[0])
    return {str(code): int(n[r]) for r, code in enumerate(st.region_idx_to_code)}


def fresh(total: int) -> dict:
    return dict(zip(AGES, split(total, SHARE)))


def follow(ctx) -> None:
    """Births and arrivals, deaths and departures of the week, spread over the ages as they are now."""
    regions = ctx.data["regions"]
    for code, now in people(ctx.state).items():
        ages = regions.setdefault(code, fresh(0))
        if sum(ages.values()) != now:
            regions[code] = dict(zip(AGES, split(now, [ages[a] for a in AGES] if sum(ages.values()) else SHARE)))


def problems(st, data) -> list[str]:
    real = people(st)
    return [f"{code}: 코호트 합 {sum(a.values())}명이 실제 인구 {real.get(code)}명과 다릅니다"
            for code, a in data["regions"].items() if sum(a.values()) != real.get(code)][:3]


def spec(version: int = 2) -> ModuleSpec:
    if version == 1:
        return ModuleSpec(id=ID, version=1, title="가구(시험)", start=lambda ctx: {"count": people(ctx.state)},
                          steps=(StepSpec("follow", "stage8.pops", lambda ctx: ctx.data.update(count=people(ctx.state))),))
    return ModuleSpec(
        id=ID, version=2, title="가구(시험)",
        start=lambda ctx: {"regions": {code: fresh(n) for code, n in people(ctx.state).items()}},
        check=problems,
        migrations={1: lambda old: {"regions": {code: fresh(n) for code, n in old["count"].items()}}},
        # after everything that moves, creates or takes over people this week
        steps=(StepSpec("follow", "frame.layout", follow),))
