"""M4-5 R9 forecast pair: timing, CPU, memory and exactness, OFF against ON (ETS-M45-R9-FORECAST-PAIR).

Plays 1836 with the relief pilot on (Prussia the player, every other country by the AI), places the Windows review's
order (3,000 / 1,000 at W8) and times the W11 re-judgment week (six 30-week projections) from a fixed start, in two
long-lived child processes set up exactly as the game would be:

  OFF  the default game: no pair, Numba's default thread pool;
  ON   ``ETS_M45_FORECAST_PAIR=1`` as ``build/m2_app.py`` applies it (the game's Numba pool sized by
       ``apply_forecast_pair_thread_budget`` unless NUMBA_NUM_THREADS is set) and the pair's warm second process;
  OFF2 (with ``--attribution``) no pair, but the same Numba pool as ON: separates the pair's effect from the pool's.

The two children take turns, one run at a time, in alternating order (OFF ON, ON OFF, ...), so a slow stretch of the
machine hits both alike; the idle child waits on its input and uses no CPU. Each run copies the same W11 start and
steps one week. Reported per mode: median / p95 / min wall time, the game process's CPU time, the second process's
CPU time (ON), total CPU, peak memory of each process, and how often the pair's answer was used or the trial ran in
the game process instead. Every ON run must leave the same state hash and the same relief decision record as OFF.

    python tools/m45_r9_forecast_pair_check.py                 (n = 25 per mode)
    python tools/m45_r9_forecast_pair_check.py --repeat 40 --json out.json

Run it alone on an idle machine. Exit code 0 only if every run was identical and the pair's answer was used.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ------------------------------------------------------------------------------------------------- child process
def _child(qty: float, rate: float, order_week: int, week: int) -> int:
    sys.path.insert(0, ROOT)
    from build.numba_cache import apply_forecast_pair_thread_budget

    apply_forecast_pair_thread_budget()  # exactly as build/m2_app.py, before Numba loads (no effect when OFF)
    import copy

    import numba

    from game.ai import evaluate_all_ai_countries
    from game.core.commands import PlaceReliefOrderCommand
    from game.core.engine import SimulationCore
    from game.economy import forecast_pair as FP
    from game.economy import relief_pilot as R

    core = SimulationCore.load_scenario(os.path.join(ROOT, "data", "scenario_1836.json"), relief_pilot=True)
    st = core.state
    pru = list(st.country_idx_to_code).index("PRU")
    core.set_player_country(pru)
    posen = list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE)
    others = [c for c in range(st.country_id.shape[0]) if c != pru]

    def ai(c):
        cmds = evaluate_all_ai_countries(c.create_snapshot(), others)
        if cmds:
            c.enqueue_commands(cmds)

    for w in range(week):
        if w == order_week:
            core.enqueue_commands([PlaceReliefOrderCommand(pru, posen, qty, rate)])
        ai(core)
        core.step_week()  # ON: the judgments of the earlier weeks start and warm the second process
    ai(core)
    start = copy.deepcopy(core)
    pair = FP.session()
    if pair is not None:
        pair.wait_ready(300)  # R10: the worker warms itself in the background; this tool measures it ready
    warm = copy.deepcopy(start)
    warm.step_week()  # Numba / caches warm in this process; ON: the second process warm too
    time.sleep(1.0)
    print(json.dumps({"ready": True, "pid": os.getpid(), "numba_threads": int(numba.config.NUMBA_NUM_THREADS),
                      "layer": str(numba.threading_layer()), "pair_on": pair is not None,
                      "worker_pid": pair.pid() if pair is not None else -1}), flush=True)
    for line in sys.stdin:
        if line.strip() != "run":
            break
        s0 = dict(pair.stats) if pair is not None else {}
        c = copy.deepcopy(start)
        cpu0 = time.process_time()
        t0 = time.perf_counter()
        c.step_week()
        wall = (time.perf_counter() - t0) * 1000.0
        cpu = time.process_time() - cpu0
        o = c.state.m45_relief["orders"][0]
        s1 = dict(pair.stats) if pair is not None else {}
        d = {k: (s1.get(k, 0) - s0.get(k, 0)) for k in ("used", "submitted", "not_ready", "fallback_wait",
                                                       "fallback_error", "discarded")} if pair is not None else {}
        print(json.dumps({"wall_ms": wall, "cpu_s": cpu, "hash": c.state.compute_state_hash(),
                          "dispatch": repr(o.get("last_dispatch")), "pair": d,
                          "worker_cpu_s": float(s1.get("worker_cpu_s", 0.0)),
                          "peak_mb": FP.peak_rss_mb(), "worker_peak_mb": float(s1.get("worker_peak_mb", 0.0))}),
              flush=True)
    FP.shutdown()
    return 0


# ---------------------------------------------------------------------------------------------- orchestration
def _spawn(mode: str, args) -> subprocess.Popen:
    env = dict(os.environ)
    env.pop("ETS_M45_FORECAST_PAIR", None)
    if mode == "ON":
        env["ETS_M45_FORECAST_PAIR"] = "1"
    if mode == "OFF2" and not env.get("NUMBA_NUM_THREADS"):
        sys.path.insert(0, ROOT)
        from build.numba_cache import apply_forecast_pair_thread_budget

        probe = {"ETS_M45_FORECAST_PAIR": "1"}
        apply_forecast_pair_thread_budget(probe)
        env["NUMBA_NUM_THREADS"] = probe["NUMBA_NUM_THREADS"]
    cmd = [sys.executable, os.path.abspath(__file__), "--child", "--qty", str(args.qty), "--rate", str(args.rate),
           "--order-week", str(args.order_week), "--week", str(args.week)]
    return subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT)


def _read(p: subprocess.Popen) -> dict:
    while True:
        line = p.stdout.readline()
        if not line:
            raise RuntimeError("child ended")
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)


def _p95(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--qty", type=float, default=3000.0)
    ap.add_argument("--rate", type=float, default=1000.0)
    ap.add_argument("--order-week", type=int, default=8)
    ap.add_argument("--week", type=int, default=11)
    ap.add_argument("--repeat", type=int, default=25)
    ap.add_argument("--json", default="")
    ap.add_argument("--attribution", action="store_true", help="also time OFF2 (no pair, ON's thread pool)")
    args = ap.parse_args()
    if args.child:
        return _child(args.qty, args.rate, args.order_week, args.week)

    modes = ["OFF", "ON"] + (["OFF2"] if args.attribution else [])
    procs = {m: _spawn(m, args) for m in modes}
    try:
        info = {m: _read(p) for m, p in procs.items()}
        for m in modes:
            i = info[m]
            print(f"{m:3s} child: Numba threads {i['numba_threads']} ({i['layer']}), pair "
                  f"{'on, worker pid ' + str(i['worker_pid']) if i['pair_on'] else 'off'}")
        res = {m: [] for m in modes}
        w0 = {m: 0.0 for m in modes}
        for k in range(args.repeat):
            for m in (modes if k % 2 == 0 else modes[::-1]):
                procs[m].stdin.write("run\n")
                procs[m].stdin.flush()
                r = _read(procs[m])
                r["worker_cpu_run_s"] = r["worker_cpu_s"] - w0[m]
                w0[m] = r["worker_cpu_s"]
                res[m].append(r)
        ref = (res["OFF"][0]["hash"], res["OFF"][0]["dispatch"])
        same = all((r["hash"], r["dispatch"]) == ref for m in res for r in res[m])
        out = {"repeat": args.repeat, "children": info, "identical": same, "modes": {}}
        print(f"W{args.week} (order {args.qty:g} / {args.rate:g} at W{args.order_week}), n={args.repeat} per mode, "
              f"alternating:")
        for m in modes:
            wall = [r["wall_ms"] for r in res[m]]
            cpu = [r["cpu_s"] for r in res[m]]
            wcpu = [max(0.0, r["worker_cpu_run_s"]) for r in res[m]] if m == "ON" else [0.0] * len(res[m])
            pair = {k: sum(r["pair"].get(k, 0) for r in res[m]) for k in
                    ("used", "submitted", "not_ready", "fallback_wait", "fallback_error", "discarded")}
            row = {"median_ms": statistics.median(wall), "p95_ms": _p95(wall), "min_ms": min(wall),
                   "game_cpu_s_median": statistics.median(cpu), "worker_cpu_s_median": statistics.median(wcpu),
                   "total_cpu_s_median": statistics.median([a + b for a, b in zip(cpu, wcpu)]),
                   "game_peak_mb": max(r["peak_mb"] for r in res[m]),
                   "worker_peak_mb": max(r["worker_peak_mb"] for r in res[m]), "pair": pair, "wall_ms": wall}
            out["modes"][m] = row
            print(f"  {m:3s} median {row['median_ms']:7.1f} ms  p95 {row['p95_ms']:7.1f}  min {row['min_ms']:7.1f}  "
                  f"CPU game {row['game_cpu_s_median']:.3f}s + 2nd {row['worker_cpu_s_median']:.3f}s = "
                  f"{row['total_cpu_s_median']:.3f}s  peak MB game {row['game_peak_mb']:.0f}"
                  + (f" + 2nd {row['worker_peak_mb']:.0f}" if m == "ON" else "")
                  + (f"  pair {pair}" if m == "ON" else ""))
        off, on = out["modes"]["OFF"], out["modes"]["ON"]
        print(f"  ON vs OFF: median {100 * (on['median_ms'] - off['median_ms']) / off['median_ms']:+.1f}%  "
              f"p95 {100 * (on['p95_ms'] - off['p95_ms']) / off['p95_ms']:+.1f}%  "
              f"total CPU {100 * (on['total_cpu_s_median'] - off['total_cpu_s_median']) / off['total_cpu_s_median']:+.1f}%")
        if "OFF2" in out["modes"]:
            o2 = out["modes"]["OFF2"]
            print(f"  ON vs OFF2 (same thread pool, the pair's own effect): median "
                  f"{100 * (on['median_ms'] - o2['median_ms']) / o2['median_ms']:+.1f}%  "
                  f"p95 {100 * (on['p95_ms'] - o2['p95_ms']) / o2['p95_ms']:+.1f}%")
        used_all = on["pair"]["used"] == args.repeat
        print("identical state hash and relief decision in every run:", same)
        print("the pair's answer used in every ON run:", used_all, on["pair"])
        if args.json:
            with open(args.json, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=1)
        print("RESULT:", "PASS" if same and used_all else "FAIL")
        return 0 if same and used_all else 1
    finally:
        for p in procs.values():
            try:
                p.stdin.close()
                p.wait(20)
            except Exception:  # noqa: BLE001
                p.kill()


if __name__ == "__main__":
    sys.exit(main())
