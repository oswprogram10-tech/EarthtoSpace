"""ETS-COLONY-LONGRUN-RULES-R3, diagnosis only: does a long 2035 game give the same numbers on Linux and Windows, and if not, where
does it part? The game is only read. The same tool plays any checkout of the code (--code), so several versions can be compared.

    python tools/colony_os_trace.py play --code . --label r3 --seed 1000 --ai --player 4 --keep 86,120,9000 --out r3.npz
    python tools/colony_os_trace.py phases --out phases.json         the launch-window value of every leg and week, bit by bit
    python tools/colony_os_trace.py compare linux.npz windows.npz    first different week, weeks apart, every array that differs in
                                                                     the kept weeks with its raw values, base populations
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import tempfile
import time
from pathlib import Path

import numpy as np


def _core(code: Path, scenario: str, seed: int, player: int, pop_model: int = 0):
    sys.path.insert(0, str(code.resolve()))
    import game.core.engine as engine

    if not Path(engine.__file__).resolve().is_relative_to(code.resolve()):
        raise SystemExit(f"wrong code: {engine.__file__}")
    path = code / "data" / scenario
    if pop_model:  # set in the scenario itself: the loader also lays the regions out by this number
        raw = json.loads(path.read_text(encoding="utf-8")) | {"pop_model_version": pop_model}
        path = Path(tempfile.mkdtemp()) / scenario
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    core = engine.SimulationCore.load_scenario(str(path), seed=seed)
    if player >= 0:
        core.set_player_country(player)
    return core


def play(a) -> int:
    core = _core(a.code, a.scenario, a.seed, a.player, a.pop_model)
    from game.ai import evaluate_all_ai_countries
    from game.core.layout import permute_rows

    st, keep, out = core.state, {int(w) for w in a.keep.split(",") if w}, {}
    bases = np.flatnonzero(st.region_has_atmosphere == 0)
    hashes, people, t0, rng = [], [], time.perf_counter(), np.random.default_rng(a.seed)
    for week in range(a.weeks + 1):
        hashes.append(core.get_state_hash())
        people.append(np.bincount(st.pop_region_id, weights=st.pop_size, minlength=st.region_id.shape[0])[bases].astype(np.int64))
        if week in keep:
            out |= {f"w{week}/{k}": v.copy() for k, v in vars(st).items() if isinstance(v, np.ndarray) and v.dtype != object}
        if week == a.weeks:
            break
        if a.ai:
            who = [c for c in range(int(st.country_id.shape[0])) if c != a.player]
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), who))
        if a.shuffle:  # the same world, its pop and building rows stored in another order before every tick
            for group in ("pop", "bldg"):
                permute_rows(st, group, rng.permutation(int(getattr(st, f"{group}_uid").shape[0])))
        core.step_week()
    out |= {"hashes": np.array(hashes), "people": np.array(people), "bases": np.array([st.region_idx_to_code[int(r)] for r in bases])}
    np.savez_compressed(a.out, about=json.dumps({"on": platform.platform(), "label": a.label, "seed": a.seed, "ai": a.ai, "player": a.player}), **out)
    every = hashlib.sha256("".join(hashes).encode()).hexdigest()[:12]
    print(f"PLAYED {platform.system()} {a.label} seed {a.seed} ai {int(a.ai)} player {a.player} weeks {a.weeks} last {hashes[-1]} all-weeks {every} "
          f"space {int(people[-1].sum())} {people[-1].tolist()} {time.perf_counter() - t0:.0f}s")
    for week in sorted(keep):
        print("HASH", a.label, a.seed, int(a.ai), week, hashes[week], int(people[week].sum()))
    return 0


def phases(a) -> int:
    st = _core(a.code, a.scenario, 42, -1).state
    from game.economy.escrow import _phase_penalty_escrow as phase

    x = [[phase(w, int(o), int(s)).hex() for w in range(a.weeks + 1)] for o, s in zip(st.edge_window_offset, st.edge_synodic_weeks)]
    a.out.write_text(json.dumps({"on": platform.platform(), "phases": x}))
    print("PHASES", platform.system(), len(x), "legs, digest", hashlib.sha256(json.dumps(x).encode()).hexdigest()[:12])
    return 0


def compare(a) -> int:
    if a.files[0].suffix == ".json":
        p, q = (json.loads(f.read_text())["phases"] for f in a.files)
        far = [(e, w, u, v) for e, (s, t) in enumerate(zip(p, q)) for w, (u, v) in enumerate(zip(s, t)) if u != v]
        print("LAUNCH WINDOWS that differ:", len(far), "of", sum(map(len, p)))
        for row in far:
            print("PHASE", *row)
        return 0
    x, y = (np.load(f) for f in a.files)
    on = [json.loads(str(z["about"]))["on"].split("-")[0] for z in (x, y)]
    apart = np.flatnonzero(x["hashes"] != y["hashes"])
    about = json.loads(str(x["about"]))
    title = f"{about['label']} seed {about['seed']} ai {int(about['ai'])}"
    last = len(x["hashes"]) - 1
    if not apart.size:
        print("COMPARE", title, "SAME in every week", last)
        return 0
    moved = np.flatnonzero((x["people"] != y["people"]).any(axis=1))
    print("COMPARE", title, "first week with another hash", int(apart[0]), "| weeks apart", apart.size, "of", last,
          "| first week with other populations", int(moved[0]) if moved.size else None, "| last hash", "SAME" if apart[-1] != last else "OTHER")
    print("PEOPLE", title, "week", last, list(map(str, x["bases"])), on[0], x["people"][-1].tolist(), on[1], y["people"][-1].tolist())
    for week in sorted({int(k.split("/")[0][1:]) for k in x.files if "/" in k}):
        names = [k for k in x.files if k.startswith(f"w{week}/")]
        bad = [k for k in names if x[k].shape != y[k].shape or not np.array_equal(x[k], y[k], equal_nan=x[k].dtype.kind == "f")]
        print("WEEK", title, week, str(x["hashes"][week])[:12], str(y["hashes"][week])[:12], f"{len(bad)} of {len(names)} arrays differ")
        for k in bad:
            u, v = x[k], y[k]
            if u.shape != v.shape:
                print("  ARRAY", k, u.shape, v.shape)
                continue
            i = np.flatnonzero(u.ravel() != v.ravel())
            gap = np.abs(u.ravel()[i].astype(np.float64) - v.ravel()[i].astype(np.float64)).max()
            shown = " ".join(f"{[int(z) for z in np.unravel_index(j, u.shape)]}:{u.ravel()[j]!r}/{v.ravel()[j]!r}" for j in i[: a.values].tolist())
            print("  ARRAY", k, i.size, "values, largest gap", f"{gap:.3g}", shown.replace("np.", ""))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("play", "phases", "compare"))
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--code", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--scenario", default="scenario_2035.json")
    ap.add_argument("--label", default="")
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--player", type=int, default=-1, help="country without an AI; -1 = no player")
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--weeks", type=int, default=9000)
    ap.add_argument("--pop-model", type=int, default=0, choices=(0, 1, 2), help="0 = the scenario's own; 2 sorts its rows every tick")
    ap.add_argument("--shuffle", action="store_true", help="store the rows in a new order before every week (R4, pop model 2)")
    ap.add_argument("--keep", default="", help="comma list of weeks whose every array is kept")
    ap.add_argument("--values", type=int, default=4, help="compare: how many raw values to print per array")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    return {"play": play, "phases": phases, "compare": compare}[a.what](a)


if __name__ == "__main__":
    raise SystemExit(main())
