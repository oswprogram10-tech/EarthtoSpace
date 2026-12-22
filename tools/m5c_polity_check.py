"""ETS-M5C-POLITY-FOUNDATION-R1: the preview changes nothing — same game with the switch OFF and ON, three scenarios.

For every scenario, seed and AI setting it plays the same weeks twice (ETS_M5C_POLITY_FOUNDATION 0 and 1) with the
weekly StateDiff the window's worker builds, and compares every week's state hash, the save file's bytes, and the hash
after "save at half time, reopen, play on". It also checks that every inhabited space base keeps its people (per base,
never the world total: a base below the --keep share of its starting population is a failure) and that no view reported
an error. AI off = no AI command for any country.

    .venv\\Scripts\\python tools/m5c_polity_check.py --json result.json                        (60 weeks, seed 42)
    .venv\\Scripts\\python tools/m5c_polity_check.py --scenario 2035 --weeks 400 --seeds 42 777 1000
    .venv\\Scripts\\python tools/m5c_polity_check.py --screens <folder>      (the real window's tab, every page, PNG)

Saves go to a temporary folder, never to saves/. Exit code 0 = every check passed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.politics import polity_foundation as pf  # noqa: E402

FLAG = pf.ENV_FLAG


def _people(st) -> dict[str, int]:
    space = np.flatnonzero(st.region_layer != 0)
    return {st.region_idx_to_code[r]: int(st.pop_size[st.pop_region_id == r].sum()) for r in space.tolist()}


def _week(core, ai: bool):
    if ai:
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(1, int(core.state.country_id.shape[0]))))
        if cmds:
            core.enqueue_commands(cmds)
    core.step_week()
    return build_state_diff(core, player_country_id=0)


def play(scenario: str, seed: int, weeks: int, ai: bool, on: bool) -> dict:
    os.environ[FLAG] = "1" if on else "0"
    core = SimulationCore.load_scenario(ROOT / "data" / f"scenario_{scenario}.json", seed=seed)
    start, hashes, built, errors, half = _people(core.state), [], 0, [], weeks // 2
    with tempfile.TemporaryDirectory() as tmp:
        saved = None
        for w in range(1, weeks + 1):
            d = _week(core, ai)
            hashes.append(core.state.compute_state_hash())
            built += d.polity is not None
            if d.polity is not None and d.polity.error:
                errors.append(f"W{w}: {d.polity.error}")
            if w == half:
                saved = save_simulation(core, Path(tmp) / "half.sgs")
        end_save = hashlib.sha256(Path(save_simulation(core, Path(tmp) / "end.sgs")).read_bytes()).hexdigest()
        again = load_simulation(saved)
        for _ in range(weeks - half):
            _week(again, ai)
    return {"hashes": hashes, "save_sha256": end_save, "reopened_hash": again.state.compute_state_hash(),
            "views_built": built, "view_errors": errors, "people_start": start, "people_end": _people(core.state)}


def compare(scenario: str, seed: int, weeks: int, ai: bool, keep: float) -> dict:
    off, on = play(scenario, seed, weeks, ai, False), play(scenario, seed, weeks, ai, True)
    lost = {k: [n, on["people_end"][k]] for k, n in on["people_start"].items() if n > 0 and on["people_end"][k] < keep * n}
    checks = {
        "every_week_hash_same": off["hashes"] == on["hashes"], "save_bytes_same": off["save_sha256"] == on["save_sha256"],
        "reopened_same": off["reopened_hash"] == on["reopened_hash"] == on["hashes"][-1],
        "off_builds_nothing": off["views_built"] == 0, "on_builds_every_week": on["views_built"] == weeks,
        "no_view_error": not on["view_errors"], "bases_keep_their_people": not lost,
    }
    return {"scenario": scenario, "seed": seed, "weeks": weeks, "ai": ai, "ok": all(checks.values()), "checks": checks,
            "final_hash": on["hashes"][-1], "save_sha256": on["save_sha256"], "people_start": on["people_start"],
            "people_end": on["people_end"], "below_keep_share": lost, "view_errors": on["view_errors"][:5]}


def screens(folder: Path) -> list[str]:
    from PySide6.QtWidgets import QApplication

    from game.ui.main_window import MainWindow
    from game.ui.panels.politics_panel import PoliticsPanel
    from game.ui.theme import AEROSPACE_TELEMETRY_QSS

    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(AEROSPACE_TELEMETRY_QSS)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for scenario in ("1836", "1957", "2035"):
        for on in (False, True):
            os.environ[FLAG] = "1" if on else "0"
            w = MainWindow(str(ROOT / "data" / f"scenario_{scenario}.json"), player_country_id=0, start_worker=False)
            w._on_state_diff(w.worker._execute_one_week(True, 1, 0))
            panel = w.findChild(PoliticsPanel)
            panel.setParent(None)
            panel.resize(420, 760)
            panel.show()
            pages = pf.PAGES if on else (("off", ""),)
            for i, (key, _t) in enumerate(pages):
                if on:
                    panel._tabs.setCurrentWidget(panel._polity_tab)
                    panel._polity_tab.page_combo.setCurrentIndex(i)
                app.processEvents()
                p = folder / f"{scenario}_{key}.png"
                panel.grab().save(str(p))
                out.append(p.name)
            panel.close()
            w.close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", nargs="+", default=["1836", "1957", "2035"], choices=["1836", "1957", "2035"])
    ap.add_argument("--weeks", type=int, default=60)
    ap.add_argument("--seeds", type=int, nargs="+", default=[42])
    ap.add_argument("--ai", choices=["on", "off", "both"], default="both")
    ap.add_argument("--keep", type=float, default=0.8, help="lowest acceptable share of a base's starting people")
    ap.add_argument("--json")
    ap.add_argument("--screens", type=Path)
    a = ap.parse_args()
    if a.screens:
        print("\n".join(screens(a.screens)))
        return 0
    if a.weeks < 2:
        ap.error("--weeks must be at least 2")
    rows = []
    for s in a.scenario:
        for seed in a.seeds:
            for ai in {"on": (True,), "off": (False,), "both": (True, False)}[a.ai]:
                r = compare(s, seed, a.weeks, ai, a.keep)
                rows.append(r)
                bad = [k for k, v in r["checks"].items() if not v]
                print(f"{'OK  ' if r['ok'] else 'FAIL'} {s} seed {seed} {a.weeks}w AI {'on ' if ai else 'off'} "
                      f"hash {r['final_hash'][:16]} save {r['save_sha256'][:16]} {bad or ''} {r['below_keep_share'] or ''}",
                      flush=True)
    if a.json:
        Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
