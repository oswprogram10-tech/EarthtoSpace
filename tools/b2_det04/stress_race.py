"""B2-DET-04: N rounds of two real processes converting to the same destination at the same moment.

    python -I tools/b2_det04/stress_race.py --root TREE --work NEW_EMPTY_DIR --rounds 200 --out OUT.csv

Two spawned processes; in every round both reach the publication call, wait at a barrier, and publish together
(even rounds: same source; odd rounds: each its own source). Requirement per round: exactly one "OK" and one
ConversionError; the destination is byte-identical to the winner's validated bytes and loads as a B_cos save;
both sources unchanged; no temporary file left. Same design as the B2-AUDIT-07 POSIX stress (200 rounds).
"""
import argparse
import csv
import hashlib
import sys
from multiprocessing import get_context
from pathlib import Path


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def worker(root, i, paths, out, barrier, q, n):
    sys.path.insert(0, root)
    from game.core import numeric_contract_migration as m
    pub = m._publish_no_clobber

    def coordinated(*args):
        barrier.wait(timeout=120)
        return pub(*args)

    m._publish_no_clobber = coordinated
    for j in range(n):
        dst = Path(out) / f"case{j:03}.sav"
        src = Path(paths[i] if j % 2 else paths[0])
        try:
            rec = m.convert_save_numeric_contract(src, dst, "DETERMINISTIC_B_COS", utc="2026-12-12T00:00:00+00:00")
            q.put((j, i, src.name, "OK", rec["target_sha256"], rec.get("status", "")))
        except m.ConversionError as exc:
            q.put((j, i, src.name, type(exc).__name__, str(exc), ""))
        except Exception as exc:  # noqa: BLE001 - recorded as a failure of the requirement
            q.put((j, i, src.name, "UNEXPECTED:" + type(exc).__name__, str(exc), ""))
            barrier.abort()
            return


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--rounds", type=int, default=200)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.work.exists() and any(a.work.iterdir()):
        raise SystemExit(f"{a.work} must be new or empty")
    a.work.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(a.root))
    from game.core import numeric_contract_migration as m
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    paths = []
    for k, weeks in enumerate((0, 2)):
        core = SimulationCore.load_scenario(str(a.root / "data" / "m1_scenario.json"), seed=42)
        for _ in range(weeks):
            core.step_week()
        paths.append(str(save_simulation(core, a.work / f"src{k}.sav")))
    original = [_sha(Path(p)) for p in paths]
    ctx = get_context("spawn")
    bar, q = ctx.Barrier(2), ctx.Queue()
    ps = [ctx.Process(target=worker, args=(str(a.root), i, paths, str(a.work), bar, q, a.rounds)) for i in range(2)]
    for p in ps:
        p.start()
    rows = [q.get(timeout=600) for _ in range(a.rounds * 2)]
    for p in ps:
        p.join(120)
    ok_rounds = 0
    out_rows = []
    for j in range(a.rounds):
        pair = sorted((r for r in rows if r[0] == j), key=lambda r: r[1])
        dst = a.work / f"case{j:03}.sav"
        outcomes = sorted(r[3] for r in pair)
        winner = [r for r in pair if r[3] == "OK"]
        good = outcomes == ["ConversionError", "OK"] and dst.exists() and _sha(dst) == winner[0][4]
        if good:
            good = load_simulation(dst).state.numeric_contract == 1
        ok_rounds += good
        for r in pair:
            out_rows.append([j, r[1], r[2], r[3], r[4][:200], r[5], _sha(dst) if dst.exists() else "absent", good])
    sources_ok = original == [_sha(Path(p)) for p in paths]
    temps = sorted(x.name for x in a.work.iterdir() if m.TEMP_TAG in x.name)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["round", "worker", "source", "outcome", "target_sha_or_reason", "status", "destination_sha256", "round_ok"])
        w.writerows(out_rows)
    print({"platform": sys.platform, "rounds": a.rounds, "rounds_ok": ok_rounds, "sources_unchanged": sources_ok,
           "temps_left": temps, "exit_codes": [p.exitcode for p in ps]})
    return 0 if ok_rounds == a.rounds and sources_ok and not temps and all(p.exitcode == 0 for p in ps) else 1


if __name__ == "__main__":
    sys.exit(main())
