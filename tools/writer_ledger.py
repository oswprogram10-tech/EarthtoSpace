"""Which step of the week writes which part of the state, measured (ETS-20-E01).

Before and after every step every field of ``SimState`` is compared bit by bit. So the table shows what the code does, not what a
document says. The games are those of ``tools/e01_compare.py``: every scenario and every test setting, the AI, and a player who
gives random orders of every kind. A field that no run touched is listed as such: that is no proof that nothing ever writes it.

    python tools/writer_ledger.py                       # the ledgers (money, goods, people, ownership, laws)
    python tools/writer_ledger.py --all --json out.json # every field
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import os
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.content.week import STAGES  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from tools.e01_compare import CASES, play, start  # noqa: E402

# The fields that hold what must not appear or vanish, and who may decide about it.
LEDGERS: dict[str, tuple[str, ...]] = {
    "돈": ("country_treasury", "country_investment_pool", "corp_capital", "bldg_cash_reserve", "bldg_reserved_cash", "pop_cash",
          "escrow_amount_money"),
    "돈의 발행·소각 기록": ("tick_money_minted", "tick_money_burned"),
    "재화": ("region_stockpile", "region_local_goods", "escrow_qty", "tick_goods_produced", "tick_goods_consumed",
           "tick_goods_lost"),
    "공사(예치금·자재)": ("construction_queue",),
    "사람": ("pop_size", "pop_region_id", "pop_profession", "bldg_employed_by_prof"),
    "영토·주권": ("region_owner_country_id", "country_subject_of", "market_owner_country_id"),
    "법": ("country_laws", "country_enacting_law_id", "country_law_progress"),
    "연구": ("country_tech_owned", "country_tech_progress", "country_active_tech_id"),
    "시간·난수": ("current_week", "rng_state", "era"),
}
STEP_ORDER = [step for _stage, steps in STAGES for step in steps]


def _same(a, b) -> bool:
    if isinstance(a, np.ndarray):
        return a is b or (a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes())
    return a == b


class Spy:
    """Hangs on ``SimulationCore.step_spy``. Copies the state before a step and notes the fields that differ after it."""

    def __init__(self, core: SimulationCore, fields: tuple[str, ...]) -> None:
        self.core, self.fields = core, fields
        self.wrote: dict[str, set[str]] = {}  # field -> steps
        self._before: dict = {}
        core.step_spy = self

    def __call__(self, step: str, done: bool) -> None:
        st = self.core.state
        if not done:
            for f in self.fields:
                v = getattr(st, f)
                self._before[f] = v.copy() if isinstance(v, np.ndarray) else copy.deepcopy(v)
            return
        for f in self.fields:
            if not _same(self._before[f], getattr(st, f)):
                self.wrote.setdefault(f, set()).add(step)


def fields_of(state) -> tuple[str, ...]:
    return tuple(f.name for f in dataclasses.fields(state))


def measure(case: str, weeks: int, fields: tuple[str, ...] | None = None) -> dict[str, set[str]]:
    core, player, ai, _weeks = start(case)
    spy = Spy(core, fields or fields_of(core.state))
    play(core, player, ai, weeks, random.Random(f"ledger:{case}"), None)
    return spy.wrote


def _job(job) -> tuple[str, dict[str, set[str]] | str]:
    case, weeks, fields = job
    try:
        return case, measure(case, weeks, fields)
    except Exception as exc:  # a setting whose data is not in this copy: said, not hidden
        return case, f"{type(exc).__name__}: {exc}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--weeks", type=int, default=40)
    ap.add_argument("--all", action="store_true", help="every field, not only the ledgers")
    ap.add_argument("--json", type=Path, help="write the measured table here")
    ap.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
    a = ap.parse_args(argv)
    os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")
    wanted = None if a.all else tuple(f for fs in LEDGERS.values() for f in fs)
    total: dict[str, set[str]] = {}
    ran, not_run = [], {}
    with ProcessPoolExecutor(a.workers) as pool:
        for case, got in pool.map(_job, [(c, a.weeks, wanted) for c in CASES]):
            if isinstance(got, str):
                not_run[case] = got
                continue
            ran.append(case)
            for f, steps in got.items():
                total.setdefault(f, set()).update(steps)
    rows = {f: sorted(s, key=STEP_ORDER.index) for f, s in sorted(total.items())}
    if a.json:
        a.json.write_text(json.dumps({"weeks": a.weeks, "ran": ran, "not_run": not_run, "writers": rows}, ensure_ascii=False,
                                     indent=1), encoding="utf-8")
    print(f"{len(ran)}가지 실행 × {a.weeks}주에서 실제로 값을 바꾼 단계\n\n| 장부 | 필드 | 쓴 단계 |\n|---|---|---|")
    named = [(k, f) for k, fs in LEDGERS.items() for f in fs]
    for kind, f in named + ([("그 밖", f) for f in rows if f not in {x for _k, x in named}] if a.all else []):
        print(f"| {kind} | `{f}` | {', '.join(rows.get(f, ())) or '이 실행에서는 바뀌지 않음'} |")
    for case, why in not_run.items():
        print(f"\n안 돌림: {case}: {why}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
