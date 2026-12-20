"""ETS-M46-RESOURCE-R3-SAVE-AND-SPLIT: two data-integrity fixes of the resource pilot (OFF by default).

1. A deposit of fixed probability and fixed eligibility (no tech gate, e.g. Oignies) is checked once every game
   year until found, so its whole record follows from the seed, the start year and the completed year. A save whose
   record contradicts the completed year (a missing year, a wrong count, a hidden find) is refused and the running
   game stays as it was. A tech-gated deposit depends on play: only what follows from the data is checked.
2. Part quantities are conserved exactly for every share set the contract allows (sum within 1e-9 of 1), the same
   in any part order; an unknown amount stays unknown.

Every save below is written by these tests into pytest's tmp_path.
"""

from __future__ import annotations

import copy
import itertools
import json
import random
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"
PILOT = ROOT / "data" / "scenario_1836_belgium_pilot.json"
OFFICIAL = ROOT / "data" / "history" / "1836" / "resource_deposits.json"
FIXTURE = ROOT / "tests" / "fixtures" / "m46_resource_discovery" / "synthetic_1836.json"
OIG = "ets36_oignies"
RHINE = (2108941743, "hist1836.PRU_RHINELAND")
WEST = (1011863212, "hist1836.PRU_WESTPHALIA")
SILESIA = (1430730338, "hist1836.PRU_SILESIA")
SAXONY = (677020898, "hist1836.PRU_SAXONY")


def _on(seed: int | None = None, data=OFFICIAL):
    from game.core.engine import SimulationCore

    return SimulationCore.load_scenario(str(S1836), seed=seed, resource_discovery=True, resource_data=str(data))


def _run(core, weeks: int):
    for _ in range(weeks):
        core.step_week()
    return core


def _save(core, path: Path) -> Path:
    from game.core.persistence import save_simulation

    core.set_player_country(core.state.country_code_to_idx["PRU"])
    return save_simulation(core, path)


def _load(path: Path, session):
    from game.core.experiment_save import context_of
    from game.core.persistence import load_simulation

    return load_simulation(str(path), experiment=context_of(session))


def _env(path: Path) -> dict:
    import msgpack
    import zstandard as zstd

    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload) -> Path:
    import msgpack
    import zstandard as zstd

    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


# =================================================================== 1. fixed-eligibility yearly records

@pytest.fixture(scope="module")
def games(tmp_path_factory):
    """Official 12 rows, two seeds, 2 game years: seed 1000 never finds Oignies by 1838, seed 42 finds it in 1837."""
    from game.history.resource_discovery import draw

    assert draw(1000, 1837, OIG) >= 0.10 and draw(1000, 1838, OIG) >= 0.10
    assert draw(42, 1837, OIG) < 0.10 <= draw(42, 1838, OIG)  # so the R2 last-year check alone missed a hidden find
    d = tmp_path_factory.mktemp("m46r3")
    out = {}
    for seed in (1000, 42):
        core = _run(_on(seed=seed), 104)
        out[seed] = {"core": core, "path": _save(core, d / f"s{seed}_w104.sav")}
    assert out[1000]["core"].state.m46_resources["records"][OIG] == {
        "last_judged_year": 1838, "rolls": 2, "revealed_year": -1, "revealed_week": -1}
    assert out[42]["core"].state.m46_resources["records"][OIG] == {
        "last_judged_year": 1837, "rolls": 1, "revealed_year": 1837, "revealed_week": 52}
    return out


_BAD_RECORDS = {
    # seed, damaged record of Oignies in a game whose completed year is 1838 (week 104)
    "year_1838_missing": (1000, {"last_judged_year": 1837, "rolls": 1, "revealed_year": -1, "revealed_week": -1}),
    "no_record_at_all": (1000, {"last_judged_year": -1, "rolls": 0, "revealed_year": -1, "revealed_week": -1}),
    "count_one_short": (1000, {"last_judged_year": 1838, "rolls": 1, "revealed_year": -1, "revealed_week": -1}),
    "count_one_over": (1000, {"last_judged_year": 1838, "rolls": 3, "revealed_year": -1, "revealed_week": -1}),
    "find_hidden_again": (42, {"last_judged_year": 1838, "rolls": 2, "revealed_year": -1, "revealed_week": -1}),
    "find_moved_to_1838": (42, {"last_judged_year": 1838, "rolls": 2, "revealed_year": 1838, "revealed_week": 104}),
}


@pytest.mark.parametrize("name", sorted(_BAD_RECORDS))
def test_contradicting_oignies_record_is_refused_by_the_real_load_and_play_is_unchanged(games, tmp_path, name):
    from game.core.persistence import SaveLoadError
    from game.history.resource_discovery import errors

    seed, rec = _BAD_RECORDS[name]
    g = games[seed]
    env = _env(g["path"])
    assert env["state"]["m46_resources"]["judged_through_year"] == 1838
    env["state"]["m46_resources"]["records"][OIG] = rec
    bad = _write(tmp_path / f"{name}.sav", env)
    raw = bad.read_bytes()
    session = g["core"]
    h = session.state.compute_state_hash()
    with pytest.raises(SaveLoadError, match="판정 완료 연도"):
        _load(bad, session)
    assert session.state.compute_state_hash() == h and bad.read_bytes() == raw
    st = copy.deepcopy(session.state)  # the same contradiction in a live block is reported too
    st.m46_resources["records"][OIG] = rec
    assert any("판정 완료 연도" in e for e in errors(st))


def test_the_worker_refuses_a_contradicting_record_and_keeps_the_session(games, tmp_path):
    pytest.importorskip("PySide6")
    from game.ui.worker import SimWorker

    env = _env(games[1000]["path"])
    env["state"]["m46_resources"]["records"][OIG] = _BAD_RECORDS["year_1838_missing"][1]
    bad = _write(tmp_path / "bad.sav", env)
    w = SimWorker(str(S1836), player_country_id=4)
    w._core = _run(_on(seed=1000), 3)
    fails = []
    w.load_failed.connect(fails.append)
    core, h = w._core, w._core.state.compute_state_hash()
    assert w._try_load(str(bad), 4, 1) is None
    assert w._core is core and w._core.state.compute_state_hash() == h and w.player_country_id == 4
    assert fails and "판정 완료 연도" in fails[-1]
    assert w._try_load(str(games[1000]["path"]), 4, 1) == 4  # the sound save of the same game opens


@pytest.mark.parametrize("seed", [1000, 42])
def test_sound_saves_open_write_and_read_back_byte_identically(games, tmp_path, seed):
    g = games[seed]
    a = _load(g["path"], g["core"])
    assert a.state.compute_state_hash() == g["core"].state.compute_state_hash()
    p2 = _save(a, tmp_path / "again.sav")
    assert p2.read_bytes() == g["path"].read_bytes()  # write / read back: the same bytes
    b = _load(p2, a)
    ref = copy.deepcopy(g["core"])
    for core in (b, ref):
        _run(core, 53)
    assert b.state.compute_state_hash() == ref.state.compute_state_hash()
    assert b.state.m46_resources["records"][OIG] == ref.state.m46_resources["records"][OIG]


@pytest.mark.parametrize("weeks", [0, 51, 52, 53, 103, 104, 157, 260])
def test_every_normal_save_point_matches_the_expected_record(weeks, tmp_path):
    """The rule follows the game's own year check: saves at, before and after year boundaries all hold."""
    from game.history.resource_discovery import errors, expected_record

    core = _run(_on(seed=42), weeks)
    d = core.state.m46_resources
    disc = d["defs"][OIG]["discovery"]
    assert d["records"][OIG] == expected_record(42, 1836, d["judged_through_year"], OIG, disc)
    assert errors(core.state) == []
    lc = _load(_save(core, tmp_path / "w.sav"), core)
    assert lc.state.compute_state_hash() == core.state.compute_state_hash()


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    """R1 synthetic rows, 5 game years + 1 week; the tech of deposit h is given to France's Alsace in 1837."""
    from game.space.tech import TECH_INDEX_BY_ID

    core = _run(_on(seed=1000, data=FIXTURE), 60)
    st = core.state
    owner = int(st.region_owner_country_id[st.region_code_to_idx["hist1836.FRA_ALSACE"]])
    st.country_tech_owned[owner, TECH_INDEX_BY_ID["tech.multistage_rockets"]] = 1
    _run(core, 5 * 52 + 1 - 60)
    return {"core": core, "path": _save(core, tmp_path_factory.mktemp("m46r3s") / "syn.sav")}


def test_fixed_and_tech_gated_synthetic_deposits_in_a_real_game(synthetic, tmp_path):
    from game.core.persistence import SaveLoadError

    st = synthetic["core"].state
    recs = st.m46_resources["records"]
    assert recs["fx1836.h_hidden_tech"] == {"last_judged_year": 1838, "rolls": 1, "revealed_year": 1838,
                                            "revealed_week": 104}  # a play-dependent past, opened normally
    lc = _load(synthetic["path"], synthetic["core"])
    assert lc.state.compute_state_hash() == st.compute_state_hash()
    # a year-gated deposit is fixed too: hidden again after its 1840 find is refused
    env = _env(synthetic["path"])
    env["state"]["m46_resources"]["records"]["fx1836.g_hidden_year"] = {
        "last_judged_year": -1, "rolls": 0, "revealed_year": -1, "revealed_week": -1}
    with pytest.raises(SaveLoadError, match="판정 완료 연도"):
        _load(_write(tmp_path / "g.sav", env), synthetic["core"])
    # a probability-0 deposit must have been checked each year
    env = _env(synthetic["path"])
    env["state"]["m46_resources"]["records"]["fx1836.f_hidden_zero"]["rolls"] = 4
    with pytest.raises(SaveLoadError):
        _load(_write(tmp_path / "f.sav", env), synthetic["core"])


def test_a_tech_gated_deposit_is_not_judged_on_an_unknowable_past(synthetic, tmp_path):
    """Never checked so far (nobody had the tech) is as sound as checked once; only impossible counts are refused."""
    from game.core.persistence import SaveLoadError

    core0 = _run(_on(seed=1000, data=FIXTURE), 5 * 52 + 1)  # no one gets the tech: h never checked
    assert core0.state.m46_resources["records"]["fx1836.h_hidden_tech"]["rolls"] == 0
    assert _load(_save(core0, tmp_path / "h0.sav"), core0).state.compute_state_hash() == core0.state.compute_state_hash()
    env = _env(synthetic["path"])
    env["state"]["m46_resources"]["records"]["fx1836.h_hidden_tech"] = {
        "last_judged_year": 1838, "rolls": 3, "revealed_year": 1838, "revealed_week": 104}  # 3 checks in 2 years
    with pytest.raises(SaveLoadError):
        _load(_write(tmp_path / "h3.sav", env), synthetic["core"])


# =================================================================== 2. conserved split quantities

def _parts(shares, uids=None):
    uids = uids or list(range(101, 101 + len(shares)))
    return [{"state_uid": u, "share": s} for u, s in zip(uids, shares)]


@pytest.mark.parametrize("shares", [(0.5, 0.4999999995), (0.5, 0.5000000005), (0.4999999995, 0.5),
                                    (0.5000000005, 0.5), (0.3333333333, 0.3333333333, 0.3333333334)])
@pytest.mark.parametrize("amount", [10_000_000_000, 1, 0, 7, 2 ** 63 - 1])
def test_split_is_exact_for_shares_within_the_tolerance(shares, amount):
    from game.history.resource_discovery import contract_errors, split_amount

    got = split_amount(amount, _parts(shares))
    assert sum(got) == amount and all(isinstance(a, int) and a >= 0 for a in got)
    exact = [Fraction(amount) * Fraction(s) / sum(map(Fraction, shares)) for s in shares]
    assert all(abs(g - e) < 1 for g, e in zip(got, exact))  # each part within one unit of its exact share
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    row = next(r for r in raw["deposits"] if r["deposit_id"] == "fx1836.d_hidden_split")
    row["parts"] = [{"state_uid": u, "state_code": "x", "share": s} for u, s in zip((1, 2, 3), shares)]
    row["amount"] = amount
    assert contract_errors(raw) == []  # these shares and amounts are allowed input


def test_split_of_the_reported_cases():
    from game.history.resource_discovery import split_amount

    assert split_amount(10_000_000_000, _parts((0.5, 0.4999999995))) == [5_000_000_002, 4_999_999_998]
    assert split_amount(10_000_000_000, _parts((0.5, 0.5000000005))) == [4_999_999_997, 5_000_000_003]
    assert split_amount(1001, _parts((0.6, 0.4))) == [601, 400]  # the R1 fixture's split is unchanged
    assert split_amount(None, _parts((0.5, 0.5000000005))) == [None, None]  # unknown stays unknown, never 0


def test_split_is_deterministic_in_any_part_order_random_cases():
    from game.history.resource_discovery import SHARE_TOLERANCE, share_sum, split_amount

    rnd = random.Random(20261220)
    checked = 0
    while checked < 400:
        n = rnd.randint(1, 6)
        w = [rnd.random() + 1e-3 for _ in range(n)]
        shares = [x / sum(w) for x in w]
        shares[0] += rnd.uniform(-9e-10, 9e-10)  # anywhere inside the allowed tolerance
        parts = _parts(shares, rnd.sample(range(1, 10_000), n))
        if not all(0 < s <= 1 for s in shares) or abs(share_sum(parts) - 1) > SHARE_TOLERANCE:
            continue
        amount = rnd.choice([0, 1, 2, 3, 999, 10 ** rnd.randint(1, 18), rnd.randint(0, 2 ** 63 - 1)])
        ref = dict(zip((p["state_uid"] for p in parts), split_amount(amount, parts)))
        assert sum(ref.values()) == amount
        for perm in itertools.islice(itertools.permutations(parts), 6):
            assert dict(zip((p["state_uid"] for p in perm), split_amount(amount, list(perm)))) == ref
        checked += 1


@pytest.mark.parametrize("change,ok", [
    (lambda r: r["parts"][1].__setitem__("share", 0.4999999985), False),  # 1.5e-9 short
    (lambda r: r["parts"][1].__setitem__("share", 0.5000000015), False),
    (lambda r: r.__setitem__("amount", 2 ** 63), False),  # beyond the save format's integer
    (lambda r: r["parts"].reverse(), True),
])
def test_split_input_validation(change, ok):
    from game.history.resource_discovery import contract_errors

    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    row = next(r for r in raw["deposits"] if r["deposit_id"] == "fx1836.d_hidden_split")
    row["parts"] = [{"state_uid": 1, "state_code": "a", "share": 0.5}, {"state_uid": 2, "state_code": "b",
                                                                        "share": 0.4999999995}]
    row["amount"] = 10_000_000_000
    change(row)
    assert (contract_errors(raw) == []) is ok


def _split_data(tmp_path: Path, reverse: bool) -> Path:
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    rows = [
        {"deposit_id": "fx1836.r3_low", "resource": "coal", "resource_name_ko": "석탄(시험)",
         "name_ko": "R3 분할 시험 광상 1", "status": "known_undeveloped",
         "parts": [{"state_uid": RHINE[0], "state_code": RHINE[1], "share": 0.5},
                   {"state_uid": WEST[0], "state_code": WEST[1], "share": 0.4999999995}],
         "amount": 10_000_000_000, "amount_unit": "시험 단위",
         "evidence": {"status": "synthetic", "source": "합성 시험 자료(R3 분할)", "ref": None}},
        {"deposit_id": "fx1836.r3_high", "resource": "iron", "resource_name_ko": "철(시험)",
         "name_ko": "R3 분할 시험 광상 2", "status": "producing",
         "parts": [{"state_uid": SILESIA[0], "state_code": SILESIA[1], "share": 0.5},
                   {"state_uid": SAXONY[0], "state_code": SAXONY[1], "share": 0.5000000005}],
         "amount": 10_000_000_000, "amount_unit": "시험 단위",
         "evidence": {"status": "synthetic", "source": "합성 시험 자료(R3 분할)", "ref": None}},
    ]
    if reverse:
        for r in rows:
            r["parts"].reverse()
    raw["deposits"] = rows
    p = tmp_path / ("rev.json" if reverse else "fwd.json")
    p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return p


def test_split_rows_in_a_real_game_conserve_through_save_and_load(tmp_path):
    from game.history.resource_discovery import errors, view

    got = []
    for reverse in (False, True):
        core = _on(seed=5, data=_split_data(tmp_path, reverse))
        d = core.state.m46_resources["defs"]
        for did in ("fx1836.r3_low", "fx1836.r3_high"):
            assert sum(p["amount"] for p in d[did]["parts"]) == 10_000_000_000
        assert errors(core.state) == []
        _run(core, 53)
        lc = _load(_save(core, tmp_path / f"split_{reverse}.sav"), core)
        assert lc.state.compute_state_hash() == core.state.compute_state_hash()
        v = view(lc.state)
        got.append({(ln.deposit_id, r): ln.amount for r, lines in v.by_region.items() for ln in lines})
    assert got[0] == got[1]  # the same quantities per state in either part order
    assert sum(a for (did, _r), a in got[0].items() if did == "fx1836.r3_low") == 10_000_000_000


def test_a_save_whose_part_amounts_break_conservation_is_refused(tmp_path):
    from game.core.persistence import SaveLoadError

    core = _on(seed=5, data=_split_data(tmp_path, False))
    p = _save(core, tmp_path / "ok.sav")
    env = _env(p)
    parts = env["state"]["m46_resources"]["defs"]["fx1836.r3_low"]["parts"]
    parts[0]["amount"] -= 3  # the R2 total (9,999,999,997)
    with pytest.raises(SaveLoadError):
        _load(_write(tmp_path / "bad.sav", env), core)


# =================================================================== legacy, OFF, Belgium

def test_official_rows_and_r1_fixture_are_unchanged():
    from game.history.resource_discovery import data_sha256

    assert data_sha256(json.loads(OFFICIAL.read_text(encoding="utf-8"))).startswith("2474656a4fb8")
    assert data_sha256(json.loads(FIXTURE.read_text(encoding="utf-8"))).startswith("bbaea4034a01")
    d = _on(data=FIXTURE).state.m46_resources["defs"]["fx1836.d_hidden_split"]
    assert [p["amount"] for p in d["parts"]] == [400, 601]


@pytest.mark.parametrize("name", ["scenario_1836.json", "scenario_1957.json", "scenario_2035.json"])
def test_off_starts_have_no_block_and_plain_saves(name, tmp_path, monkeypatch):
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    monkeypatch.delenv("ETS_M46_RESOURCE_DISCOVERY", raising=False)
    core = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=1000)
    _run(core, 2)
    p = save_simulation(core, tmp_path / "off.sav")
    env = _env(p)
    assert core.state.m46_resources == {} and "__experiment__" not in env and "m46_resources" not in env
    assert load_simulation(str(p)).state.compute_state_hash() == core.state.compute_state_hash()


def test_belgium_and_resource_saves_never_cross(tmp_path, monkeypatch):
    from game.core.engine import SimulationCore
    from game.core.persistence import SaveLoadError, save_simulation

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    bel_core = SimulationCore.load_scenario(str(PILOT))
    bel_core.set_player_country(bel_core.state.country_code_to_idx["BEL"])
    _run(bel_core, 2)
    bel_path = save_simulation(bel_core, tmp_path / "bel.sav")
    res_core = _run(_on(seed=42), 2)
    res_path = _save(res_core, tmp_path / "res.sav")
    for path, session in ((bel_path, res_core), (res_path, bel_core)):
        h, raw = session.state.compute_state_hash(), path.read_bytes()
        with pytest.raises(SaveLoadError):
            _load(path, session)
        assert session.state.compute_state_hash() == h and path.read_bytes() == raw
    assert _load(bel_path, bel_core).state.compute_state_hash() == bel_core.state.compute_state_hash()
    assert _load(res_path, res_core).state.compute_state_hash() == res_core.state.compute_state_hash()
