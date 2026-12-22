"""M5-B/C/D Windows review candidate against main: same seed and same input must give the same game.

Every case is played three times, each in its own process: the main checkout (switches do not exist there), this
checkout with the three switches OFF, and this checkout with them ON. Compared: the input of every week (command log
digest), the state hash of every week, the save files at week 0, half time and the end (bytes), and the hash after
reopening the half-time save and playing to the end.

Input: ai = every country is played by the AI; off = no command at all; player = AI for the other countries plus a
fixed input for country 0 (its advisor commands every 4th week and a tax change every 13th week).

    git worktree add --detach ..\\ets-main ff7dbf9464f88dfce098ac5887a46d51f6eefcc0
    .venv\\Scripts\\python tools\\m5_bcd_review_parity.py --main ..\\ets-main                       (26 weeks, seed 42)
    .venv\\Scripts\\python tools\\m5_bcd_review_parity.py --main ..\\ets-main --scenario 2035 --weeks 400 --seeds 42 777 1000

Read-only towards both checkouts; saves go to a temporary folder. Exit code 0 = every case is the same.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLAGS = ("ETS_M5B_ARCADIA_FLOW", "ETS_M5C_POLITY_FOUNDATION", "EARTHTOSPACE_ENGINE1")
SAME = ("inputs", "hashes", "save_w0", "save_half", "save_end", "resumed")


def play(root: Path, scenario: str, weeks: int, seed: int, mode: str) -> dict:
    os.chdir(root)
    sys.path.insert(0, str(root))
    import numpy as np

    import game

    assert Path(game.__file__).resolve().is_relative_to(root), f"wrong checkout: {game.__file__}"
    from game.ai.controller import evaluate_all_ai_countries as ai
    from game.core.commands import SetTaxRateCommand, hash_command_log
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation
    from game.core.state_diff import build_state_diff

    def week(core, w: int):
        others = list(range(1, int(core.state.country_id.shape[0])))
        cmds = []
        if mode != "off":
            snap = core.create_snapshot()
            cmds = list(ai(snap, others + [0] if mode == "ai" else others))
            if mode == "player" and w % 4 == 1:
                cmds += ai(snap, [0])
            if mode == "player" and w % 13 == 5:
                cmds.append(SetTaxRateCommand(country_id=0, new_tax_level=1 + (w // 13) % 3))
        if cmds:
            core.enqueue_commands(cmds)
        core.step_week()
        return (hash_command_log(cmds) if cmds else ""), build_state_diff(core, player_country_id=0)

    def saved(core, path: Path) -> str:
        return hashlib.sha256(Path(save_simulation(core, path)).read_bytes()).hexdigest()

    core = SimulationCore.load_scenario(root / "data" / f"scenario_{scenario}.json", seed=seed)
    out: dict = {"inputs": [], "hashes": [], "arcadia": 0, "polity": 0, "errors": []}
    half = weeks // 2
    with tempfile.TemporaryDirectory() as tmp:
        out["save_w0"] = saved(core, Path(tmp) / "0.sgs")
        for w in range(1, weeks + 1):
            log, d = week(core, w)
            out["inputs"].append(log)
            out["hashes"].append(core.state.compute_state_hash())
            for name in ("arcadia", "polity"):
                view = getattr(d, name, None)
                out[name] += view is not None
                if view is not None and view.error:
                    out["errors"].append(f"W{w} {name}: {view.error}")
            if w == half:
                out["save_half"] = saved(core, Path(tmp) / "half.sgs")
        out["save_end"] = saved(core, Path(tmp) / "end.sgs")
        again = load_simulation(Path(tmp) / "half.sgs")
        for w in range(half + 1, weeks + 1):
            week(again, w)
        out["resumed"] = again.state.compute_state_hash()
    st = core.state
    out["bases"] = {st.region_idx_to_code[r]: int(st.pop_size[st.pop_region_id == r].sum())
                    for r in np.flatnonzero(st.region_layer != 0).tolist()}
    return out


def run(root: Path, on: bool, case: tuple) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ETS_", "EARTHTOSPACE_", "SOLARIS_"))}
    env.update({k: "1" for k in FLAGS} if on else {}, PYTHONPATH=str(root), PYTHONIOENCODING="utf-8", NUMBA_NUM_THREADS="1")
    p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--play", str(root), *map(str, case)], cwd=root,
                       env=env, capture_output=True, text=True, encoding="utf-8")
    if p.returncode:
        raise RuntimeError(p.stderr[-2000:])
    return json.loads(p.stdout.splitlines()[-1])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", type=Path, help="a checkout of the base commit")
    ap.add_argument("--scenario", nargs="+", default=["1836", "1957", "2035"], choices=["1836", "1957", "2035"])
    ap.add_argument("--weeks", type=int, default=26)
    ap.add_argument("--seeds", type=int, nargs="+", default=[42])
    ap.add_argument("--modes", nargs="+", default=["ai", "off", "player"], choices=["ai", "off", "player"])
    ap.add_argument("--jobs", type=int, default=3, help="processes at a time")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--play", nargs=5, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.play:
        root, scenario, weeks, seed, mode = a.play
        print(json.dumps(play(Path(root).resolve(), scenario, int(weeks), int(seed), mode)))
        return 0
    if a.main is None or not (a.main / "game").is_dir() or a.weeks < 2:
        ap.error("--main must be a checkout of the base commit and --weeks at least 2")
    base, rows = a.main.resolve(), []
    cases = [(s, a.weeks, seed, m) for s in a.scenario for seed in a.seeds for m in a.modes]
    with ThreadPoolExecutor(a.jobs) as pool:
        runs = [(c, [pool.submit(run, r, on, c) for r, on in ((base, False), (ROOT, False), (ROOT, True))]) for c in cases]
        for case, futures in runs:
            ref, off, on = (f.result() for f in futures)
            bad = [f"{tag}:{k}" for tag, x in (("OFF", off), ("ON", on)) for k in SAME if x[k] != ref[k]]
            bad += ["OFF builds a view"] * bool(off["arcadia"] or off["polity"]) + on["errors"][:3]
            bad += ["ON polity missing"] * (on["polity"] != case[1])
            bad += ["ON arcadia wrong"] * (on["arcadia"] != (case[1] if case[0] == "2035" else 0))
            bad += ["reopened differs"] * (ref["resumed"] != ref["hashes"][-1])
            rows.append({"case": case, "ok": not bad, "bad": bad, "hash": ref["hashes"][-1], "save_end": ref["save_end"],
                         "weeks_with_input": sum(map(bool, ref["inputs"])), "bases": ref["bases"]})
            print("OK  " if not bad else "FAIL", *case, ref["hashes"][-1][:16], ref["save_end"][:16],
                  f"input weeks {rows[-1]['weeks_with_input']}", bad or "", flush=True)
    if a.json:
        a.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
