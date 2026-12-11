"""B2-FIX-03: run the B2-AUDIT-02 counterexamples against a code tree (before: 519e4e4 / c99c0c9, after: HEAD).

Each check prints DEFECT (the counterexample still gets through) or FIXED, using only APIs both trees have.
B202-01 has its own script (repro_b202_01.py, run from a copy inside the tree under test); B202-03 is the real
approved-ZIP run of tools/prepare_dplus_b.py (logged separately).

    python tools/b2_fix03/before_after.py --repo D:/e2s-fix03-base
    python tools/b2_fix03/before_after.py --repo "D:/지도 게임"
"""

from __future__ import annotations

import argparse
import copy
import sys
import tempfile
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, required=True)
    args = ap.parse_args(argv)
    repo = args.repo.resolve()
    sys.path.insert(0, str(repo))
    import numpy as np

    import game.core  # noqa: F401
    assert Path(game.core.__file__).resolve().is_relative_to(repo), game.core.__file__
    from game.ai import evaluate_all_ai_countries
    from game.core.constants import ESCROW_EMPTY, ESCROW_IN_TRANSIT
    from game.core.engine import SimulationCore
    from game.core.layout import permute_rows
    from game.core.persistence import SaveLoadError, load_simulation, save_simulation
    from game.politics.ideology_compiler import compile_dplus, load_dplus_inputs
    from game.politics.ideology_registry import AXES, decode_axis_value

    print(f"tree: {repo}")
    results: dict[str, str] = {}

    # B202-02: 41 cargo rows in transit with 40 distinct ids
    core = SimulationCore.load_scenario(str(repo / "data" / "scenario_2035.json"), seed=42)
    st = core.state
    for _ in range(200):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
        core.step_week()
        if int((st.escrow_status == ESCROW_IN_TRANSIT).sum()) >= 41:
            break
    live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
    st.escrow_status[live[41:]] = ESCROW_EMPTY
    live = live[:41]
    st.escrow_cargo_id[live[-1]] = st.escrow_cargo_id[live[0]]
    print(f"B202-02 week {st.current_week}: in transit {live.size}, distinct ids {np.unique(st.escrow_cargo_id[live]).size}")
    with tempfile.TemporaryDirectory() as d:
        p = save_simulation(core, Path(d) / "dup.sav")
        try:
            load_simulation(p)
            results["B202-02"] = "DEFECT (duplicate active cargo id loaded)"
        except SaveLoadError as e:
            results["B202-02"] = f"FIXED (refused: {str(e)[:120]})"

    # B202-04: permute rows; does every external id stay with its UID?
    st = copy.deepcopy(SimulationCore.load_scenario(str(repo / "data" / "scenario_1836.json"), seed=42).state)
    before = (dict(zip(st.pop_uid.tolist(), st.pop_id.tolist())), dict(zip(st.bldg_uid.tolist(), st.bldg_id.tolist())))
    rng = np.random.default_rng(17)
    for g in ("pop", "bldg"):
        permute_rows(st, g, rng.permutation(int(getattr(st, f"{g}_uid").shape[0])))
    after = (dict(zip(st.pop_uid.tolist(), st.pop_id.tolist())), dict(zip(st.bldg_uid.tolist(), st.bldg_id.tolist())))
    moved = sum(before[0][u] != after[0][u] for u in before[0]), sum(before[1][u] != after[1][u] for u in before[1])
    results["B202-04"] = ("FIXED (pop_id / bldg_id stay with their UID)" if moved == (0, 0)
                          else f"DEFECT (pop_id on {moved[0]} pops and bldg_id on {moved[1]} buildings changed owner)")

    # B202-05: decoder inputs that are not stored codes / masks
    accepted = []
    for code, valid in ((True, True), (1.9, True), ("2", True), (2.0, True), (2, 1), (3, False)):
        try:
            accepted.append(f"{code!r},{valid!r}->{decode_axis_value(code, valid)!r}")
        except Exception:
            pass
    results["B202-05"] = f"DEFECT (accepted {accepted})" if accepted else "FIXED (all six refused)"

    # B202-06: half value without axis_basis through the direct compile API
    x = load_dplus_inputs()
    src = copy.deepcopy(x["source"])
    row = src["ideologies"][0]
    a = next(n for n, v in enumerate(row["vector"]) if v not in (None, 0))
    row["vector"][a] = row["vector"][a] - 0.5 if row["vector"][a] > 0 else row["vector"][a] + 0.5
    try:
        compile_dplus(src, x["exceptions"], x["constraints"])
        results["B202-06"] = f"DEFECT (compile_dplus accepted {row['id']} {AXES[a]}={row['vector'][a]} without axis_basis)"
    except Exception as e:
        results["B202-06"] = f"FIXED (refused: {str(e)[:120]})"

    for k, v in results.items():
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
