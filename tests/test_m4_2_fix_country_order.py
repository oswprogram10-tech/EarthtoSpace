"""M42-006: reordering only the scenario's country list must not change any country's results.

Codex audit: the 1836 run with the country list reversed diverged from week 153. Two causes: the AI's
build tie-break hashed the country's array index, and commands were applied (and same-route conflicts
won) in array-index order. Both now use a stable key of the country code. Before the fix 1836
diverged at week 5 and 2035 at week 125, so the runs below cover 140 weeks.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.ai.determinism import country_key
from game.core.commands import BuildModuleCommand, country_order_ranks, sort_commands
from game.core.engine import SimulationCore

ROOT = Path(__file__).resolve().parents[1]


def _reversed_copy(name: str, tmp_path: Path) -> Path:
    raw = json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))
    raw["countries"] = list(reversed(raw["countries"]))
    if "geography" in raw:
        raw["geography"] = dict(raw["geography"])
        raw["geography"]["geo_dir"] = str(ROOT / "assets" / "maps" / "earth")
    out = tmp_path / f"rev_{name}"
    out.write_text(json.dumps(raw), encoding="utf-8")
    return out


def _by_code(core):
    st = core.state
    codes = list(st.country_idx_to_code)
    order = np.argsort(np.array(codes))
    own = st.region_owner_country_id
    n_c = len(codes)
    rows = [
        st.country_treasury,
        st.country_investment_pool,
        np.bincount(own[st.pop_region_id], weights=st.pop_cash, minlength=n_c),
        np.bincount(own[st.pop_region_id], weights=st.pop_size.astype(np.float64), minlength=n_c),
        np.bincount(own[st.bldg_region_id], weights=st.bldg_level.astype(np.float64), minlength=n_c),
    ]
    act = st.route_active != 0
    routes = sorted(zip(st.route_exporter_market[act].tolist(), st.route_importer_market[act].tolist(),
                        st.route_good_id[act].tolist(), np.round(st.route_volume[act], 6).tolist()))
    return np.array([r[order] for r in rows]), routes


def _run_both(name, tmp_path, weeks, seed):
    a = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=seed)
    b = SimulationCore.load_scenario(str(_reversed_copy(name, tmp_path)), seed=seed)
    assert list(b.state.country_idx_to_code) == list(reversed(a.state.country_idx_to_code))
    n_c = int(a.state.country_id.shape[0])
    for w in range(1, weeks + 1):
        for core in (a, b):
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c))))
            core.step_week()
        (va, ra), (vb, rb) = _by_code(a), _by_code(b)
        assert np.abs(va - vb).max() <= 1e-6, f"{name}: week {w} differs by country order"
        assert ra == rb, f"{name}: week {w} trade routes differ by country order"


def test_1836_reversed_country_list_gives_the_same_results(tmp_path):
    _run_both("scenario_1836.json", tmp_path, 140, 42)


def test_2035_reversed_country_list_gives_the_same_results(tmp_path):
    _run_both("scenario_2035.json", tmp_path, 140, 42)


def test_command_order_and_tie_break_depend_on_codes_only():
    codes = ["GBR", "FRA", "USA", "PRU", "BRZ", "DEI"]
    r1 = country_order_ranks(codes)
    r2 = country_order_ranks(list(reversed(codes)))
    assert {c: r1[i] for i, c in enumerate(codes)} == {c: r2[i] for i, c in enumerate(reversed(codes))}
    assert sorted(r1) == list(range(len(codes)))
    assert country_key("GBR") == country_key("GBR") and country_key("GBR") != country_key("FRA")
    cmds = [BuildModuleCommand(i, 0, "building.x", priority_slot=1, priority=50) for i in range(len(codes))]
    first = sort_commands(cmds, r1)[0]
    assert r1[int(first.country_id)] == 0
    # without codes the old index order is kept (unit callers)
    assert [int(c.country_id) for c in sort_commands(cmds)] == list(range(len(codes)))
