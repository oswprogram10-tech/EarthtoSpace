"""H01 Linux/Windows evidence. Run from a clean checkout in a fresh process per configuration."""
import argparse
import csv
import hashlib
import json
import os
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

import msgpack
import numba
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.reference_hashes import environment

# Include all official prefixes as checkpoints and all six prior audit workloads.
RUNS = [
    ("2035", 42, True, 400), ("2035", 777, False, 400),
    ("1957", 1000, True, 400), ("M1", 42, False, 400),
    ("2035", 42, False, 400), ("1957", 777, False, 400),
    ("1836", 42, False, 400), ("2035", 1000, True, 1000),
]
FIELDS = "contract scenario seed ai week state full commands cost escrow".split()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pack(data):
    return msgpack.packb(data, use_bin_type=True, default=lambda v: v.item())


def run(out, rows, mode, name, seed, ai, weeks):
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore
    from game.core.persistence import _encode_state, save_simulation, load_simulation
    from game.economy.market import compute_phase_penalty_c

    path = ROOT / "data" / ("m1_scenario.json" if name == "M1" else f"scenario_{name}.json")
    core = SimulationCore.load_scenario(path, seed=seed, numeric_contract=mode)
    key = [("A0", "B_cos")[mode], name, seed, int(ai)]
    print(*key, flush=True)
    chain = hashlib.sha256()
    saves = {}

    def hashes(s, commands):
        return [s.compute_state_hash(), digest(pack(_encode_state(s))), commands.hexdigest(),
                digest(s.route_transport_cost.tobytes()), digest(s.escrow_amount_money.tobytes())]

    def advance(sim, commands, record):
        s = sim.state
        w = int(s.current_week) + 1
        start = time.perf_counter_ns()
        cmds = evaluate_all_ai_countries(sim.create_snapshot(), list(range(len(s.country_id)))) if ai else []
        if ai:
            sim.enqueue_commands(cmds)
        tick = time.perf_counter_ns()
        sim.step_week()
        end = time.perf_counter_ns()
        log = [w, [[type(c).__name__, asdict(c)] for c in cmds]]
        commands.update(pack(log))
        if record:
            out["timing"].writerow(key + [w, end - tick, end - start, len(cmds)])
            if cmds:
                out["orders"].writerow(key + [w, pack(log).hex()])
        return hashes(s, commands)

    with tempfile.TemporaryDirectory() as tmp:
        history = [hashes(core.state, chain)]
        rows.writerow(key + [0] + history[0])
        for w in range(1, weeks + 1):
            s = core.state
            if any(abs(w - probe) <= 1 for probe in (86, 103, 156)):
                for e, (off, syn) in enumerate(zip(s.edge_window_offset, s.edge_synodic_weeks)):
                    pp = compute_phase_penalty_c(w - 1, int(off), int(syn), mode)
                    out["phase"].writerow(key + [w, e, off, syn, float(pp).hex()])
            history.append(advance(core, chain, True))
            rows.writerow(key + [w] + history[w])
            if w in (500, 993):
                saves[w] = save_simulation(core, Path(tmp) / f"{w}.sav"), chain.copy()
        for w, (path, prior) in saves.items():
            restored = load_simulation(path)
            for i in range(w, weeks + 1):
                actual = hashes(restored.state, prior) if i == w else advance(restored, prior, False)
                out["resume"].writerow(key + [w, i] + actual)
                if actual != history[i]:
                    raise RuntimeError((key, w, i, actual, history[i]))


def compare(folder, reference, cross):
    for file in ("hashes", "resume", "phase", "orders"):
        def read(base):
            with (base / (file + ".csv")).open(newline="") as f:
                return [r for r in csv.reader(f) if not cross or r[0] == "B_cos"]
        a, b = read(folder), read(reference)
        if not a or a != b:
            first = next((i for i, pair in enumerate(zip(a, b)) if pair[0] != pair[1]), min(len(a), len(b)))
            raise RuntimeError((file, first, a[first:first+1], b[first:first+1]))


def main():
    from contextlib import ExitStack
    from numba.core.dispatcher import Dispatcher

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--threads", type=int, default=1)
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--compare", type=Path)
    p.add_argument("--cross", action="store_true", help="require B_cos parity only, retain A0 diagnostics")
    args = p.parse_args()
    os.chdir(ROOT)
    os.environ["EARTHTOSPACE_SIM_THREADS"] = str(args.threads)
    if args.no_cache:
        # Disable the Numba disk cache before any game decorators run. Keep JIT enabled.
        Dispatcher.enable_caching = lambda self: None
    meta = environment()
    if meta["dirty"] or meta["commit"] == "unknown" or numba.config.DISABLE_JIT:
        p.error("clean Git checkout and active JIT required")
    meta.update(threads=args.threads, disk_cache=not args.no_cache,
                inputs={f.name: digest(f.read_bytes().replace(b"\r\n", b"\n")) for f in (ROOT / "data").glob("*scenario*.json")})
    if args.compare:
        other = json.loads((args.compare / "meta.json").read_text())
        if any(meta[k] != other[k] for k in ("commit", "inputs")) or other["dirty"]:
            p.error("different SHA or input files")
    args.output.mkdir(parents=True, exist_ok=False)
    with ExitStack() as stack:
        def writer(name, header):
            f = stack.enter_context((args.output / (name + ".csv")).open("w", newline=""))
            result = csv.writer(f)
            result.writerow(header)
            return result
        out = {k: writer(k, FIELDS[:4] + v.split()) for k, v in {
            "resume": "saved " + " ".join(FIELDS[4:]), "timing": "week engine_ns whole_ns count",
            "phase": "week edge offset period penalty", "orders": "week msgpack_hex"}.items()}
        rows = writer("hashes", FIELDS)
        for case in RUNS:
            for mode in (0, 1):
                run(out, rows, mode, *case)
    if numba.get_num_threads() != args.threads:
        raise RuntimeError("thread count capped")
    from game.core.detmath import det_cos
    from numba.core.caching import NullCache
    if isinstance(det_cos._cache, NullCache) != args.no_cache:
        raise RuntimeError("unexpected Numba cache mode")
    meta["layer"] = numba.threading_layer()
    (args.output / "meta.json").write_text(json.dumps(meta, indent=2))
    if args.compare:
        compare(args.output, args.compare, args.cross)
    print("PASS", args.output)


if __name__ == "__main__":
    main()
