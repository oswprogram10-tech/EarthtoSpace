"""B2 Phase 6 check: one long run with checkpoints, ledgers and conservation checked every week.

For one scenario / seed / AI on or off it runs to the last checkpoint (default 52, 400, 1000 weeks) and
records at each checkpoint:
- every populated region's population against the start (lowest ratio, regions below 0.8);
- per-country population, treasury and pop cash;
- money: each week the total must equal last week's total + minted - burned (rel 1e-9); AI off must
  also keep the total unchanged;
- the pop movement ledger every week (all scenarios) and the income ledger every week (pop model 2):
  number of weeks with any error;
- the official state hash and the semantic hash (game.core.semantic_hash);
- AI: commands per country and the number of weeks in which every country issued the same command
  kinds (all countries doing the same thing in the same week).

Timing numbers in its output come from a process that may share the CPU with others: use
tools/bench_scale.py for performance.

    .venv\\Scripts\\python tools/verify_b2.py --scenario data/scenario_1836.json --seed 42 --all-ai --json out.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run(scenario: str, seed: int, all_ai: bool, checkpoints: list[int]) -> dict:
    import numpy as np

    import game.core  # noqa: F401
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore
    from game.core.semantic_hash import compute_semantic_hash
    from game.population import income_ledger as IL
    from game.population import movement_ledger as M

    core = SimulationCore.load_scenario(scenario, seed=seed)
    st = core.state
    n_r = int(st.region_id.shape[0])
    v2 = int(st.pop_model_version) == 2

    def region_pop():
        return np.bincount(st.pop_region_id, weights=st.pop_size.astype(np.float64), minlength=n_r)[:n_r]

    p0, m0 = region_pop(), float(st.total_system_money())
    move_bad = income_bad = money_bad = 0
    first_errors: list[str] = []
    cmd_by_country: Counter = Counter()
    same_kind_weeks = 0
    ai_weeks = 0
    out = {"scenario": Path(scenario).name, "seed": seed, "ai": all_ai, "pop_model_version": int(st.pop_model_version),
           "money_start": round(m0, 2), "checkpoints": []}
    for week in range(1, max(checkpoints) + 1):
        if all_ai:
            n_c = int(st.country_id.shape[0])
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c)))
            kinds: dict[int, Counter] = {c: Counter() for c in range(n_c)}
            for c in cmds:
                cid = int(getattr(c, "country_id", -1))
                if cid in kinds:
                    kinds[cid][type(c).__name__] += 1
                cmd_by_country[st.country_idx_to_code[cid] if 0 <= cid < len(st.country_idx_to_code) else "?"] += 1
            if n_c > 1 and any(kinds.values()):
                ai_weeks += 1
                sigs = {tuple(sorted(k.keys())) for k in kinds.values()}
                same_kind_weeks += int(len(sigs) == 1)
            core.enqueue_commands(cmds)
        money_before = st.total_system_money()
        core.step_week()
        want = money_before + st.tick_money_minted - st.tick_money_burned
        if abs(st.total_system_money() - want) > max(1e-3, 1e-9 * abs(want)):
            money_bad += 1
            if len(first_errors) < 5:
                first_errors.append(f"week {week}: money {st.total_system_money()!r} != {want!r}")
        e = M.check(st)
        if e:
            move_bad += 1
            if len(first_errors) < 5:
                first_errors.append(f"week {week}: movement {e[:2]}")
        if v2:
            e = IL.check(st)
            if e:
                income_bad += 1
                if len(first_errors) < 5:
                    first_errors.append(f"week {week}: income {e[:2]}")
        if week in checkpoints:
            p1 = region_pop()
            populated = p0 > 0
            ratio = np.where(populated, p1 / np.maximum(p0, 1), np.nan)
            n_c = int(st.country_id.shape[0])
            c_of_pop = st.region_owner_country_id[st.pop_region_id]
            codes = list(st.country_idx_to_code)
            worst = [int(i) for i in np.argsort(np.nan_to_num(ratio, nan=9e9))[:3]]
            out["checkpoints"].append({
                "week": week,
                "regions_populated": int(populated.sum()),
                "min_region_ratio": round(float(np.nanmin(ratio)), 4),
                "regions_below_0.8": int((ratio < 0.8).sum()),
                "worst": [(st.region_idx_to_code[i], int(p0[i]), int(p1[i])) for i in worst],
                "population": int(st.pop_size.sum()),
                "money_end": round(float(st.total_system_money()), 2),
                "pop_by_country": {codes[c]: int(st.pop_size[c_of_pop == c].sum()) for c in range(n_c)},
                "treasury": {codes[c]: round(float(st.country_treasury[c]), 1) for c in range(n_c)},
                "pop_cash": {codes[c]: round(float(st.pop_cash[c_of_pop == c].sum()), 1) for c in range(n_c)},
                "weeks_money_error": money_bad, "weeks_movement_error": move_bad, "weeks_income_error": income_bad,
                "hash": st.compute_state_hash()[:12], "semantic_hash": compute_semantic_hash(st)[:12],
            })
    out["errors"] = first_errors
    out["ai_commands_by_country"] = dict(sorted(cmd_by_country.items()))
    out["ai_weeks_with_commands"] = ai_weeks
    out["ai_weeks_all_countries_same_kinds"] = same_kind_weeks
    last = out["checkpoints"][-1]
    out["ok"] = bool(
        all(cp["regions_below_0.8"] == 0 for cp in out["checkpoints"])
        and money_bad == 0 and move_bad == 0 and income_bad == 0
        and (all_ai or last["money_end"] == out["money_start"])
    )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--all-ai", action="store_true")
    ap.add_argument("--checkpoints", type=int, nargs="+", default=[52, 400, 1000])
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    res = run(args.scenario, args.seed, args.all_ai, sorted(args.checkpoints))
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if args.json:
        args.json.write_text(text, encoding="utf-8")
    print(text)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
