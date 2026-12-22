"""Save/load continuity: a run that is saved and loaded part-way must end in the same state as an uninterrupted run.

Part of the 10/30/50-year regression plan (docs/installer_foundation_r1_report.md, section 8, item 5). Each cut point saves with
``save_simulation`` (the atomic writer) and continues from ``load_simulation`` of that file, so the check covers the bytes the
installed game writes. AI on = every country driven by ``evaluate_all_ai_countries``, as in ``tools/run_headless.py``.

Usage: python tools/save_continuity_check.py --scenario data/scenario_2035.json --weeks 520 --seed 1000 [--all-ai] [--cuts 130 260]
Exit code 0 identical, 1 different.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402


def advance(core: SimulationCore, weeks: int, all_ai: bool) -> None:
    for _ in range(weeks):
        if all_ai:
            snap = core.create_snapshot()
            core.enqueue_commands(evaluate_all_ai_countries(snap, list(range(int(core.state.country_id.shape[0])))))
        core.step_week()


def check(scenario: str, seed: int, weeks: int, all_ai: bool, cuts: list[int]) -> tuple[bool, str, str]:
    """(identical, uninterrupted hash, interrupted hash)."""
    if not cuts or any(not 0 < c < weeks for c in cuts) or cuts != sorted(set(cuts)):
        raise ValueError("cuts must be increasing weeks inside (0, weeks)")
    full = SimulationCore.load_scenario(scenario, seed=seed)
    advance(full, weeks, all_ai)
    part = SimulationCore.load_scenario(scenario, seed=seed)
    done = 0
    with tempfile.TemporaryDirectory(prefix="ets continuity ") as tmp:
        for cut in [*cuts, weeks]:
            advance(part, cut - done, all_ai)
            done = cut
            if cut != weeks:
                part = load_simulation(save_simulation(part, Path(tmp) / f"cut_{cut}.sgs"))
    a, b = full.state.compute_state_hash(), part.state.compute_state_hash()
    return a == b, a, b


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--weeks", type=int, default=520)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--all-ai", action="store_true")
    ap.add_argument("--cuts", type=int, nargs="+", default=None, help="weeks at which to save and reload (default: a quarter and a half)")
    args = ap.parse_args(argv)
    cuts = args.cuts or [args.weeks // 4, args.weeks // 2]
    same, a, b = check(args.scenario, args.seed, args.weeks, args.all_ai, cuts)
    print(f"{args.scenario} seed {args.seed} AI-{'on' if args.all_ai else 'off'} {args.weeks} weeks, save+load at {cuts}: "
          f"{'IDENTICAL' if same else 'DIFFERENT'} (uninterrupted {a[:12]}, interrupted {b[:12]})")
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
