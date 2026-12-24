"""The measuring tool of the ICE-R2 comparison: whose region a load landed in, and every country's money (docs/ice_r2_observation_followup_report.md)."""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import ice_r2_ownership as O  # noqa: E402
import ice_r2_probe as R  # noqa: E402
from game.ai import evaluate_all_ai_countries, supply_guard  # noqa: E402
from game.core.commands import ReleaseRegionCommand  # noqa: E402
from game.core.constants import ESCROW_IN_TRANSIT, OWNER_CORP, OWNER_COUNTRY, OWNER_POP, encode_owner_entity_id  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.economy.escrow import dispatch_escrow_cargo  # noqa: E402
from game.politics.independence import release_region_as_subject  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
ICE, GRAIN = 49, 47
SENT_AT = 3


@pytest.fixture
def watched():
    """A game and its probe; the engine gets its own stages back afterwards."""
    stages = R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade
    core = SimulationCore.load_scenario(SCENARIO, seed=42)
    yield core, R.Probe(core.state)
    R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade = stages


def step(core, probe, weeks: int = 1) -> None:
    for _ in range(weeks):
        core.step_week()
        probe.after(core.state)


def free_mars(core) -> int:
    st = core.state
    r = st.region_code_to_idx["mars_arcadia"]
    owner = int(st.region_owner_country_id[r])
    assert release_region_as_subject(st, ReleaseRegionCommand(country_id=owner, region_ids=(r,))) is not None
    return int(st.region_owner_country_id[r])


def test_a_country_is_type_one_and_the_old_check_never_saw_one():
    entity = int(encode_owner_entity_id(OWNER_COUNTRY, 3))
    assert entity >> 56 == 1 and not entity >> 56 == 0  # `>> 56 == 0`, the check of 3e20e9d, was false for every country
    assert R.buyer_country(entity) == 3
    assert R.buyer_country(int(encode_owner_entity_id(OWNER_COUNTRY, 0))) == 0
    assert R.buyer_country(int(encode_owner_entity_id(OWNER_POP, 3))) == R.buyer_country(int(encode_owner_entity_id(OWNER_CORP, 3))) == -1


@pytest.mark.parametrize("buyer, sent, landed, name", [
    (2, 2, 2, "region the buyer's throughout"),
    (2, 2, 6, "region changed owner on the way"),
    (2, 3, 3, "region was not the buyer's when it left"),
    (2, 3, 2, "region was not the buyer's when it left"),
    (2, None, 2, "owner when it left unknown"),
    (-1, 2, 2, "buyer is no country"),
])
def test_the_two_owners_are_told_apart(buyer, sent, landed, name):
    assert R.whose_region(buyer, sent, landed) == name


def test_a_region_that_became_independent_on_the_way_is_no_wrong_delivery(watched):
    core, probe = watched
    st, mars = core.state, core.state.region_code_to_idx["mars_arcadia"]
    step(core, probe, SENT_AT)
    old, sent = int(st.region_owner_country_id[mars]), []
    edge = next(e for e in range(st.edge_id.shape[0]) if int(st.edge_to_region[e]) == mars)
    origin, who = int(st.edge_from_region[edge]), encode_owner_entity_id(OWNER_COUNTRY, old)
    room = float(st.region_stockpile_max[mars, ICE - R.G0] - st.region_stockpile[mars, ICE - R.G0])
    for good, qty in ((ICE, room + 1e6), (GRAIN, 0.5), (0, 2.0)):  # over the store's limit, into it, and a civil good
        sent.append(int(st.escrow_next_cargo_id))
        assert dispatch_escrow_cargo(st, edge, origin, mars, who, who, 0.0, good, qty, int(st.current_week) + 2) >= 0
        probe.sent[sent[-1]] = (int(st.current_week), old, -1)  # as stage4 writes it down for the game's own loads
    new = free_mars(core)
    assert new != old
    step(core, probe, 4)
    rows = {int(x[0]): dict(zip(R.OWNERSHIP, x)) for x in probe.ownership}
    assert set(sent) <= set(rows)
    for cargo in sent:
        x = rows[cargo]
        assert (x["buyer"], x["owner_sent"], x["owner_landed"], x["dest"]) == (old, old, new, mars)
        assert x["landed"] > x["sent"] == SENT_AT
    ice, grain, civil = (rows[c] for c in sent)
    assert ice["wasted"] > 0.0 and ice["stored"] + ice["wasted"] == pytest.approx(ice["qty"])
    assert (grain["stored"], grain["wasted"]) == (0.5, 0.0)
    assert (civil["stored"], civil["wasted"]) == (0.0, 0.0)
    assert probe.odd["region changed owner on the way"] == len(rows)
    assert probe.odd["region was not the buyer's when it left"] == 0


def test_the_games_own_loads_are_seen_when_they_leave(watched):
    core, probe = watched
    step(core, probe, 12)
    st = core.state
    live = {int(c) for c in st.escrow_cargo_id[st.escrow_status == ESCROW_IN_TRANSIT]}
    assert live == set(probe.sent) and probe.odd["landed"] > 0
    assert probe.odd["region the buyer's throughout"] == probe.odd["landed"] and not probe.ownership


def test_a_country_founded_during_the_game_is_in_the_sum(watched):
    core, probe = watched
    step(core, probe, 2)
    new = free_mars(core)
    step(core, probe, 2)
    each = probe.treasury_each()
    assert each.shape == (4, new + 1) and np.isnan(each[1, new]) and each[2, new] > 0.0
    assert np.nansum(each[-1]) == pytest.approx(float(core.state.country_treasury.sum()))
    assert float(np.sum(probe.cols["treasury"][-1])) < float(np.nansum(each[-1]))  # the six of the start alone miss it


def test_watching_changes_nothing(watched):
    core, probe = watched
    probe.watch_slips = True
    step(core, probe, 20)
    R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade = probe.real1, probe.real4
    plain = SimulationCore.load_scenario(SCENARIO, seed=42)
    for _ in range(20):
        plain.step_week()
    assert plain.get_state_hash() == core.get_state_hash()
    slips = np.array(probe.slips)
    assert len(slips) and (slips[:, R.SLIPS.index("expected")] > slips[:, R.SLIPS.index("sent")]).all()


# ------------------------------------------------------------------ what the reader calls each load (docs/ice_r2_observation_r2_report.md)
FIVE = {O.SAME, O.CHANGED, O.WRONG, O.UNKNOWN, O.NO_COUNTRY}
OLD_CSV = ROOT / "docs" / "ice_r2_observation" / "changed_owner_200.csv"


def as_file(path: Path, ownership, slips=(), odd=None, regions=("a", "b"), **more) -> Path:
    """What the probe writes, as far as the reader looks at it."""
    rows = np.array(ownership, dtype=np.float64).reshape(-1, len(R.OWNERSHIP))
    if odd is None:
        z = {"ownership": rows, "ownership_names": np.array(R.OWNERSHIP), "regions": np.array(regions)}
        odd = Counter(r["class"] for r in O.owners(z))
    np.savez(path, begin=0, mode="0", regions=np.array(regions), ownership=rows, ownership_names=np.array(R.OWNERSHIP),
             slips=np.array(slips, dtype=np.float64).reshape(-1, len(R.SLIPS)), slips_names=np.array(R.SLIPS), odd=np.array(json.dumps(odd)),
             treasury=np.zeros((3, 6)), treasury_each=np.zeros((3, 6)), **more)
    return path


def read(monkeypatch, *args) -> int:
    monkeypatch.setattr(sys, "argv", ["ice_r2_ownership.py", *map(str, args)])
    return O.main()


def as_rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def play(core, probe, to: int, player: int = 0) -> None:
    others = [c for c in range(6) if c != player]
    while int(core.state.current_week) < to:
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), others))
        core.step_week()
        if probe is not None:
            probe.after(core.state)


def test_the_five_names_reach_the_csv_and_an_unowned_region_is_not_an_unknown_one(tmp_path, monkeypatch):
    #         cargo sent landed dest good qty money buyer owner_sent owner_landed stored wasted
    rows = [(1, 5, 9, 0, 49, 1.0, 1.0, 2, 2, 6, 1.0, 0.0), (2, 5, 9, 0, 49, 1.0, 1.0, 2, 3, 3, 1.0, 0.0), (3, 5, 9, 0, 49, 1.0, 1.0, 2, 3, 2, 1.0, 0.0),
            (4, 5, 9, 1, 49, 1.0, 1.0, 2, -1, -1, 1.0, 0.0),   # seen when it left: the region was nobody's
            (5, -1, 9, 0, 49, 1.0, 1.0, 2, -1, 2, 1.0, 0.0), (6, -1, 9, 0, 49, 1.0, 1.0, 2, -1, 3, 1.0, 0.0),  # not seen when they left
            (7, 5, 9, 0, 49, 1.0, 1.0, -1, 2, 2, 1.0, 0.0), (8, -1, 9, 0, 49, 1.0, 1.0, -1, -1, 2, 1.0, 0.0)]
    names = [O.CHANGED, O.WRONG, O.WRONG, O.WRONG, O.UNKNOWN, O.UNKNOWN, O.NO_COUNTRY, O.NO_COUNTRY]
    out = tmp_path / "out.csv"
    assert read(monkeypatch, as_file(tmp_path / "run.npz", rows), "--csv", out) == 0
    assert [r["class"] for r in as_rows(out)] == names
    assert set(names) | {O.SAME} == FIVE == set(O.KINDS)
    assert [r["owner_sent"] for r in as_rows(out)] == ["2", "3", "3", "-1", "-1", "-1", "2", "-1"]  # nothing filled in for what nobody saw


def test_the_200_loads_of_the_first_report_stay_byte_for_byte(tmp_path, monkeypatch):
    old, runs = as_rows(OLD_CSV), []
    for run in dict.fromkeys(r["run"] for r in old):
        mine = [r for r in old if r["run"] == run]
        regions = sorted({r["dest"] for r in mine})
        rows = [[regions.index(r["dest"]) if k == "dest" else float(r[k]) for k in R.OWNERSHIP] for r in mine]
        runs.append(as_file(tmp_path / f"{run}.npz", rows, regions=regions))
    assert read(monkeypatch, *runs, "--csv", tmp_path / "new.csv") == 0
    assert len(old) == 200 and (tmp_path / "new.csv").read_bytes() == OLD_CSV.read_bytes().replace(b"\r\n", b"\n")


def test_a_name_the_probe_did_not_count_is_reported(tmp_path, monkeypatch, capsys):
    row = [(5, -1, 9, 0, 49, 1.0, 1.0, 2, -1, 2, 1.0, 0.0)]
    assert read(monkeypatch, as_file(tmp_path / "good.npz", row, odd={O.UNKNOWN: 1})) == 0
    assert read(monkeypatch, as_file(tmp_path / "bad.npz", row, odd={O.WRONG: 1})) == 1
    assert "NOT AS COUNTED" in capsys.readouterr().out


def test_loads_in_flight_when_a_save_is_opened_are_unknown_not_foreign(watched, tmp_path, monkeypatch):
    """2035, the United States, seed 777, saved in W4 and opened again: 75 loads are in flight, all to regions of their buyers."""
    stages = R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade
    first = watched[1]
    R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade = first.real1, first.real4
    whole = SimulationCore.load_scenario(SCENARIO, seed=777)
    whole.set_player_country(0)
    play(whole, None, 4)
    core = R.save_and_load(whole, 0)
    assert core.get_state_hash() == whole.get_state_hash()
    probe = R.Probe(core.state)
    st = core.state
    live = {int(c) for c in st.escrow_cargo_id[st.escrow_status == ESCROW_IN_TRANSIT]}
    play(core, probe, 30)
    R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade = first.real1, first.real4
    play(whole, None, 30)
    assert core.get_state_hash() == whole.get_state_hash()  # neither the save nor the watching changed the game
    R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade = stages
    assert len(live) == probe.odd[O.UNKNOWN] == 75 and probe.odd[O.WRONG] == probe.odd[O.CHANGED] == 0
    run = as_file(tmp_path / "run.npz", probe.ownership, odd=probe.odd, regions=[st.region_idx_to_code[r] for r in range(st.region_id.shape[0])])
    assert read(monkeypatch, run, "--csv", tmp_path / "out.csv") == 0
    rows = as_rows(tmp_path / "out.csv")
    assert {int(r["cargo"]) for r in rows} == live and {(r["class"], r["sent"], r["owner_sent"]) for r in rows} == {(O.UNKNOWN, "-1", "-1")}


@pytest.mark.parametrize("seen", [True, False])
def test_a_buyer_that_is_no_country_keeps_its_name(watched, tmp_path, monkeypatch, seen):
    core, probe = watched
    st, mars = core.state, core.state.region_code_to_idx["mars_arcadia"]
    step(core, probe, SENT_AT)
    edge = next(e for e in range(st.edge_id.shape[0]) if int(st.edge_to_region[e]) == mars)
    pop, origin = encode_owner_entity_id(OWNER_POP, 3), int(st.edge_from_region[edge])
    cargo = int(st.escrow_next_cargo_id)
    assert dispatch_escrow_cargo(st, edge, origin, mars, pop, pop, 0.0, GRAIN, 0.5, int(st.current_week) + 2) >= 0
    if seen:
        probe.sent[cargo] = (int(st.current_week), int(st.region_owner_country_id[mars]), -1)
    step(core, probe, 4)
    run = as_file(tmp_path / "run.npz", probe.ownership, odd=probe.odd, regions=[st.region_idx_to_code[r] for r in range(st.region_id.shape[0])])
    assert read(monkeypatch, run, "--csv", tmp_path / "out.csv") == 0
    [row] = as_rows(tmp_path / "out.csv")
    assert (int(row["cargo"]), row["class"], row["buyer"]) == (cargo, "buyer is no country", "-1")


def test_the_two_numberings_of_goods_are_named_and_compared(tmp_path, monkeypatch, capsys):
    assert (O.IDS["ownership"]["good"].split(" (")[0], O.IDS["slips"]["good"].split(" (")[0]) == ("game good id", "store index")
    assert set(O.IDS["ownership"]) < set(R.OWNERSHIP) and set(O.IDS["slips"]) < set(R.SLIPS) and set(O.IDS["dep"]) < set(R.P.DEP)
    own = [(1, 5, 9, 0, ICE, 2.0, 1.0, 2, 2, 6, 2.0, 0.0), (2, 5, 9, 0, 36, 2.0, 1.0, 2, 2, 6, 0.0, 0.0),
           (3, -1, 9, 0, ICE, 2.0, 1.0, 2, -1, 6, 2.0, 0.0), (4, 5, 9, 0, 56, 2.0, 1.0, 2, 2, 6, 2.0, 0.0)]
    ice = (1, 5, 0, ICE - R.G0, 2.0, 8, 9)
    run = as_file(tmp_path / "run.npz", own, slips=[ice])
    assert read(monkeypatch, run, "--ids-csv", tmp_path / "ids.csv") == 0
    rows = as_rows(tmp_path / "ids.csv")
    assert (rows[0]["good_name"], rows[0]["ownership_game_good_id"], rows[0]["slips_store_index"], rows[0]["slips_as_game_good_id"]) == ("goods.water_ice", "49", "2", "49")
    assert [r["compared"] for r in rows] == ["same load, same good", "not in slips: civil good, no store", "not in slips: left before it was watched",
                                             "not in slips: landing not asked"]
    assert rows[1]["slips_store_index"] == rows[2]["slips_store_index"] == ""
    wrong = as_file(tmp_path / "wrong.npz", own, slips=[(1, 5, 0, ICE, 2.0, 8, 9)])  # the good id where the store's row belongs
    assert read(monkeypatch, wrong) == 1 and "DIFFERENT" in capsys.readouterr().out


def test_a_file_written_after_a_save_says_what_was_not_seen(tmp_path, monkeypatch):
    """--resume-at of the probe, from the command line to the csv, with the experiment on."""
    out = tmp_path / "run.npz"
    stages = R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade
    monkeypatch.setattr(supply_guard, "refusal", supply_guard.refusal)  # main wraps it; put back after the test
    game = ["probe", "--mode", "I+G", "--seed", "777", "--player", "0", "--weeks", "8", "--slips", "--out"]
    for args in ([*game, str(out), "--resume-at", "4"], [*game, str(tmp_path / "whole.npz")]):
        monkeypatch.setattr(sys, "argv", args)
        try:
            assert R.main() == 0
        finally:
            R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade = stages
    z = np.load(out)
    assert int(z["begin"]) == 4 and len(z["table"]) == 4 and json.loads(str(z["ids"])) == O.IDS
    whole = np.load(tmp_path / "whole.npz")  # the same game watched from the first week: every weekly column goes on as if never saved
    weekly = [k for k in whole.files if k != "spent" and whole[k].ndim and len(whole[k]) == 8]
    assert len(weekly) >= 25 and str(z["hash"]) == str(whole["hash"])
    assert [k for k in weekly if not np.array_equal(z[k], whole[k][4:], equal_nan=z[k].dtype.kind == "f")] == []
    assert read(monkeypatch, out, "--csv", tmp_path / "out.csv") == 0
    assert {r["class"] for r in as_rows(tmp_path / "out.csv")} == {O.UNKNOWN}
