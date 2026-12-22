"""ETS-M5C-D04-LIFESUPPORT-R1 follow-up: the week a base's own life-support law ends, as the panel says it and as the
game applies it (read-only check, for Windows review).

For each start year (2035, 1957, 1836) and each end (tick 3 = the first year's W04; tick 52 = next year's W01) it gives
one region its own life-support law, saves and resumes two weeks before the end, and steps past it. Each week it prints
the top bar's date, the law the week's step reads (``effective_law``) and the panel's line. Exit code 0 when the panel
names exactly the top bar date of the first week the country's law is read again, in all six runs.

    .venv\\Scripts\\python tools/m5c_d04_expiry_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.core.constants import LAW_SLOT_LIFE_SUPPORT  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.economy import life_support_account as LS  # noqa: E402
from game.politics.registry import effective_law, set_region_law  # noqa: E402

STARTS = (("scenario_2035", "luna_shackleton"), ("scenario_1957", None), ("scenario_1836", None))
ENDS = (3, 52)


def run(name: str, code: str | None, until: int, workdir: Path) -> bool:
    core = SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42)
    st = core.state
    r = 0 if code is None else int(st.region_code_to_idx[code])  # 1957/1836: no inhabited space base, region 0
    while int(st.current_week) < until - 2:
        core.step_week()
    national = int(st.country_laws[int(st.region_owner_country_id[r]), LAW_SLOT_LIFE_SUPPORT])
    own_value = 1 if national != 1 else 2
    set_region_law(st, r, LAW_SLOT_LIFE_SUPPORT, own_value, "regional_autonomy", "charter")
    st.lawovr_until_week[-1] = until
    core = load_simulation(save_simulation(core, workdir / f"{name}_{until}.sgs"))  # resumed from the save
    st = core.state
    named = LS.account(st, r).own_law_until_date
    first_national, ok = None, True
    print(f"{name} region {r}: own law ends at tick {until}; the panel names {named!r}")
    for _ in range(4):
        date = build_state_diff(core, player_country_id=0).tick.date_str
        own = int(effective_law(st, r, LAW_SLOT_LIFE_SUPPORT)) == own_value
        line = LS.panel_text(LS.account(st, r)).split("<br>")[-1]
        print(f"  {date}: {'own law' if own else 'country law'} | {line}")
        if not own and first_national is None:
            first_national = date
        core.step_week()
    ok = named == first_national
    print(f"  -> first week under the country's law {first_national!r}: {'OK' if ok else 'MISMATCH'}")
    return ok


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        results = [run(name, code, until, Path(d)) for name, code in STARTS for until in ENDS]
    print("ALL OK" if all(results) else "FAILED")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
