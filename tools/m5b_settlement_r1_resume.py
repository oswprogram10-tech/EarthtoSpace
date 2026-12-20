"""ETS-M5B-FIRST-SETTLEMENT-R2: an R1 settlement save (format 5201) opens and continues deterministically under R2.

Opens each given save through the normal load path in a session of the test start (the same context the window's
worker uses), plays ``--weeks`` weeks twice from two separate loads and once with a save + reopen half way, and
reports whether the three runs agree week by week, plus the life-support staffing R2 applied after the load.

    .venv\\Scripts\\python tools/m5b_settlement_r1_resume.py SAVE.sav [SAVE2.sav ...] [--weeks 40] [--json OUT.json]
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core.engine  # noqa: E402,F401
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.population import movement_ledger as moves  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"


def _play(core, weeks: int, reopen_at: int | None = None, tmp: Path | None = None) -> tuple[list[str], list[dict], object]:
    hashes, notes = [], []
    for i in range(weeks):
        if reopen_at is not None and i == reopen_at:
            p = save_simulation(core, tmp / "half.sav")
            core = load_simulation(p, experiment=context_of(core))
        core.step_week()
        st = core.state
        site = S.site_region(st)
        assert moves.check(st) == []
        hashes.append(core.get_state_hash())
        ev = [e for e in core.last_week_events if e.get("type") == "M5B_LIFE_SUPPORT_STAFFED"]
        ls = [b for b in np.flatnonzero(st.bldg_region_id == site) if S._is_ls_plant(st, int(b))]
        notes.append({"week": int(st.current_week), "residents": S.residents(st, site),
                      "ls_staff": int(st.bldg_employed_by_prof[ls].sum()), "ls_staffed_event": ev[0] if ev else None})
    return hashes, notes, core


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("saves", nargs="+", type=Path)
    ap.add_argument("--weeks", type=int, default=40)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    ctx_core = SimulationCore.load_scenario(SCENARIO, m5b_settlement=True)
    ctx_core.set_player_country(0)
    ctx = context_of(ctx_core)
    out = {}
    ok = True
    for sp in a.saves:
        c1 = load_simulation(sp, experiment=ctx)
        c2 = load_simulation(sp, experiment=ctx)
        c3 = load_simulation(sp, experiment=ctx)
        w0 = int(c1.state.current_week)
        h1, n1, _ = _play(c1, a.weeks)
        h2, _n2, _ = _play(c2, a.weeks)
        with tempfile.TemporaryDirectory() as td:
            h3, _n3, _ = _play(c3, a.weeks, reopen_at=a.weeks // 2, tmp=Path(td))
        same = h1 == h2 == h3
        ok = ok and same
        out[sp.name] = {"loaded_week": w0, "player": int(c1.player_country_id), "weeks": a.weeks,
                        "two_loads_equal": h1 == h2, "reopen_half_way_equal": h1 == h3,
                        "final_hash": h1[-1], "notes": n1[:6] + n1[-2:]}
        print(sp.name, out[sp.name]["loaded_week"], "equal", same, n1[0], n1[-1])
    if a.json:
        a.json.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
