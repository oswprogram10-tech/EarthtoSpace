"""ETS-M46-RESOURCE-DISCOVERY-R2-DATA: the 12 sourced 1836 rows on the authoritative 1836 state bindings.

Seven rows lie in play states of the running game, five in read-only historical states of the approved bindings
(Baden x2, Sichuan, New Zealand, Namaqualand). Read-only states are shown only (detail panel), never simulated.
Every save below is written by these tests into pytest's tmp_path.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"
OFFICIAL = ROOT / "data" / "history" / "1836" / "resource_deposits.json"
FIXTURE = ROOT / "tests" / "fixtures" / "m46_resource_discovery" / "synthetic_1836.json"
OIGNIES = "ets36_oignies"

# deposit_id -> (state UID, state code, resource, status, binding link); the user's R2 table, exact
TABLE = {
    "ets36_coalcliff": (389492401, "hist1836.GBR_NEW_SOUTH_WALES", "coal", "known_undeveloped", "game"),
    "ets36_oignies": (1182737656, "hist1836.FRA_FLANDERS", "coal", "hidden_post_start", "game"),
    "ets36_newcastle_a": (389492401, "hist1836.GBR_NEW_SOUTH_WALES", "coal", "producing", "game"),
    "ets36_plunkett": (421416898, "hist1836.GBR_VAN_DIEMENS_LAND", "coal", "producing", "game"),
    "ets36_rappenau": (1104741332, "hist1836.EUR.ONE_BADEN", "salt", "producing", "readonly"),
    "ets36_duerrheim": (1104741332, "hist1836.EUR.ONE_BADEN", "salt", "producing", "readonly"),
    "ets36_shenhai": (1316175024, "hist1836.ASI.QING_SICHUAN", "salt", "producing", "readonly"),
    "ets36_te_waimate": (327226401, "hist1836.NAO.UK_NEW_ZEALAND", "wheat", "producing", "readonly"),
    "ets36_gersweiler": (2108941743, "hist1836.PRU_RHINELAND", "coal", "producing", "game"),
    "ets36_gerhard": (2108941743, "hist1836.PRU_RHINELAND", "coal", "producing", "game"),
    "ets36_carolusberg": (203945676, "hist1836.AFR.BRITISH_CAPE_NAMAQUALAND", "copper", "known_undeveloped", "readonly"),
    "ets36_betts": (1388439106, "hist1836.USA_MASSACHUSETTS", "manganese", "known_undeveloped", "game"),
}
READONLY = {uid for uid, _c, _r, _s, link in TABLE.values() if link == "readonly"}
_HANGUL = re.compile(r"[\uac00-\ud7a3]")


def _raw() -> dict:
    return json.loads(OFFICIAL.read_text(encoding="utf-8"))


def _on(seed: int | None = None, data=OFFICIAL):
    from game.core.engine import SimulationCore

    return SimulationCore.load_scenario(str(S1836), seed=seed, resource_discovery=True, resource_data=str(data))


def _off(seed: int | None = None):
    from game.core.engine import SimulationCore

    return SimulationCore.load_scenario(str(S1836), seed=seed)


def _row(st, code: str) -> int:
    return st.region_code_to_idx[code]


# ------------------------------------------------------------------ the data rows

def test_official_rows_are_the_twelve_sourced_rows_exactly():
    raw = _raw()
    rows = {r["deposit_id"]: r for r in raw["deposits"]}
    assert raw["synthetic"] is False and len(raw["deposits"]) == 12 and set(rows) == set(TABLE)
    assert not any("margherita" in did for did in rows)  # HOLD: excluded
    for did, (uid, code, res, status, _link) in TABLE.items():
        r = rows[did]
        assert r["parts"] == [{"state_uid": uid, "state_code": code, "share": 1.0}], did
        assert (r["resource"], r["status"], r["amount"], r["amount_unit"]) == (res, status, None, None), did
        assert _HANGUL.search(r["name_ko"]) and _HANGUL.search(r["resource_name_ko"]), did
        ev = r["evidence"]
        refs = [ev["ref"]] if isinstance(ev["ref"], str) else ev["ref"]
        assert ev["status"] == "sourced" and _HANGUL.search(ev["source"]) and all(u.startswith("https://") for u in refs)
        if status == "producing":  # every producing row of the table says "inferred"
            assert r["production_basis"] == "inferred_continuation", did
        else:
            assert "production_basis" not in r, did
    assert [isinstance(rows[d]["evidence"]["ref"], list) for d in ("ets36_carolusberg", "ets36_betts")] == [True, True]


def test_oignies_probability_is_a_marked_balance_assumption_without_gates():
    disc = next(r for r in _raw()["deposits"] if r["deposit_id"] == OIGNIES)["discovery"]
    assert disc["annual_probability"] == 0.10
    assert "밸런스 가정" in disc["probability_basis"] and "역사 자료가 아니" in disc["probability_basis"]
    assert (disc["earliest_year"], disc["earliest_year_basis"], disc["requires_tech"], disc["requires_tech_basis"]) \
        == (None, None, None, None)  # the 1842-06-07 source date is no gate


def test_validator_uses_the_binding_states_not_only_the_play_states():
    """The R1 gap: checked against the 178 play states only, the five read-only rows were refused."""
    st = _off().state  # loads the engine first (game.space.tech imported alone has an import cycle)
    from game.history import resource_discovery as rd
    from game.space.tech import TECH_INDEX_BY_ID

    play = {int(u): str(c) for u, c in zip(st.region_uid.tolist(), st.region_idx_to_code)}
    bad = rd.contract_errors(_raw(), play, set(TECH_INDEX_BY_ID))
    assert len(bad) == 5 and all(str(u) in " ".join(bad) for u in READONLY)
    codes = rd.part_codes(st)
    assert len(codes) == 1295 and rd.contract_errors(_raw(), codes, set(TECH_INDEX_BY_ID)) == []
    links = rd.binding_states()
    assert all(links[uid]["link"] == link and links[uid]["code"] == code for uid, code, _r, _s, link in TABLE.values())


@pytest.mark.parametrize("name", ["wrong_code", "area_uid", "no_url", "no_basis", "basis_on_known", "bad_basis"])
def test_sourced_rows_contract(name):
    from game.history import resource_discovery as rd

    raw = _raw()
    rows = {r["deposit_id"]: r for r in raw["deposits"]}
    if name == "wrong_code":
        rows["ets36_rappenau"]["parts"][0]["state_code"] = "hist1836.EUR.ONE_WURTTEMBERG"
    elif name == "area_uid":  # a status area of the bindings is not a state
        import game.geo.state_bindings as sb

        doc = json.loads((sb.FOLDER / "AFR" / "state_binding_1836.json").read_text(encoding="utf-8"))
        a = doc["areas"][0]
        rows["ets36_carolusberg"]["parts"][0].update(state_uid=int(a["region_uid"]), state_code=a["code"])
    elif name == "no_url":
        rows["ets36_betts"]["evidence"]["ref"] = ["X002 only"]
    elif name == "no_basis":
        rows["ets36_shenhai"].pop("production_basis")
    elif name == "basis_on_known":
        rows["ets36_coalcliff"]["production_basis"] = "inferred_continuation"
    elif name == "bad_basis":
        rows["ets36_plunkett"]["production_basis"] = "assured_output"
    st = _off().state
    from game.space.tech import TECH_INDEX_BY_ID

    assert rd.contract_errors(raw, rd.part_codes(st), set(TECH_INDEX_BY_ID)), name


def test_a_changed_binding_file_is_refused(tmp_path, monkeypatch):
    import game.geo.state_bindings as sb
    from game.history import resource_discovery as rd

    copy_dir = tmp_path / "bindings"
    shutil.copytree(sb.FOLDER, copy_dir)
    p = copy_dir / "EUR" / f"state_binding_1836.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["states"][0]["name_ko"] += "x"
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(sb, "FOLDER", copy_dir)
    with pytest.raises(rd.ResourcePilotError, match="승인본"):
        _on()


def test_a_readonly_state_that_became_a_play_state_is_refused(monkeypatch):
    from game.history import resource_discovery as rd

    st = _off().state
    real = rd.binding_states()
    fake = dict(real)
    u = int(st.region_uid[0])
    fake[u] = dict(real[u], link=rd.LINK_READONLY)
    monkeypatch.setattr(rd, "binding_states", lambda: fake)
    with pytest.raises(rd.ResourcePilotError, match="플레이 주"):
        rd.part_codes(st)


# ------------------------------------------------------------------ start display, read-only geography

def test_start_shows_eleven_rows_play_and_readonly_and_never_oignies():
    from game.history.resource_discovery import view

    core = _on(seed=1000)
    st = core.state
    v = view(st)
    shown = {ln.deposit_id for lines in (*v.by_region.values(), *v.by_state_uid.values()) for ln in lines}
    assert shown == set(TABLE) - {OIGNIES}
    assert OIGNIES not in repr(v) and "우아니" not in repr(v)  # nothing of a hidden row reaches the view
    assert [ln.deposit_id for ln in v.lines(_row(st, "hist1836.FRA_FLANDERS"))] == []
    assert {ln.deposit_id for ln in v.lines(_row(st, "hist1836.GBR_NEW_SOUTH_WALES"))} == {"ets36_coalcliff",
                                                                                         "ets36_newcastle_a"}
    assert {ln.deposit_id for ln in v.state_lines(1104741332)} == {"ets36_rappenau", "ets36_duerrheim"}
    assert set(v.by_state_uid) == READONLY
    ln = v.state_lines(1316175024)[0]
    assert "추정 지속" in ln.status_text and "현재 산출량 보장 없음" in ln.status_text and ln.amount is None
    assert ln.source.startswith("W041") and not v.synthetic and "역사 자료" in v.data_label


def test_readonly_geography_makes_no_market_owner_workforce_or_facility_and_economy_equals_off():
    """ON with the 12 rows, AI for all but Prussia, 2 years + 1 week: everything but the block equals OFF weekly."""
    from game.ai import evaluate_all_ai_countries

    on, off = _on(seed=1000), _off(seed=1000)
    for name in ("region_uid", "country_uid", "bldg_id", "pop_size", "province_region_id"):
        assert np.array_equal(getattr(on.state, name), getattr(off.state, name)), name
    pru = on.state.country_code_to_idx["PRU"]
    n_c = int(on.state.country_id.shape[0])
    for _ in range(105):
        for core in (on, off):
            cmds = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n_c) if c != pru])
            if cmds:
                core.enqueue_commands(cmds)
            core.step_week()
        st = copy.deepcopy(on.state)
        st.m46_resources = {}
        assert st.compute_state_hash() == off.state.compute_state_hash()
    assert on.state.rng_state == off.state.rng_state
    assert not set(READONLY) & {int(u) for u in on.state.region_uid.tolist()}


# ------------------------------------------------------------------ the yearly check of the one hidden row

def test_oignies_is_checked_once_a_year_and_found_only_when_the_draw_says_so():
    from game.history.resource_discovery import draw, view

    assert draw(1000, 1837, OIGNIES) >= 0.10 and draw(1000, 1838, OIGNIES) >= 0.10 and draw(42, 1837, OIGNIES) < 0.10
    a = _on(seed=1000)
    for _ in range(104):
        a.step_week()
    assert a.state.m46_resources["records"][OIGNIES] == {"last_judged_year": 1838, "rolls": 2, "revealed_year": -1,
                                                         "revealed_week": -1}
    assert OIGNIES not in repr(view(a.state))
    b = _on(seed=42)
    events = []
    for _ in range(53):
        b.step_week()
        events += [e for e in b.last_week_events if e["type"] == "M46_RESOURCE_DISCOVERED"]
    assert b.state.m46_resources["records"][OIGNIES] == {"last_judged_year": 1837, "rolls": 1, "revealed_year": 1837,
                                                         "revealed_week": 52}
    assert [(e["deposit_id"], e["week"], e["state_uids"]) for e in events] == [(OIGNIES, 52, [1182737656])]
    fla = b.state.region_code_to_idx["hist1836.FRA_FLANDERS"]
    assert events[0]["region_ids"] == [fla] and events[0]["owner_ids"] == [b.state.country_code_to_idx["FRA"]]
    ln = view(b.state).lines(fla)[0]
    assert ln.deposit_id == OIGNIES and "1837년 발견" in ln.status_text and ln.source.startswith("E034")


# ------------------------------------------------------------------ saves

def _save(core, path: Path):
    from game.core.persistence import save_simulation

    core.set_player_country(core.state.country_code_to_idx["PRU"])
    return save_simulation(core, path)


def _load(path: Path, session):
    from game.core.experiment_save import context_of
    from game.core.persistence import load_simulation

    return load_simulation(str(path), experiment=context_of(session))


def test_save_reload_keeps_readonly_rows_and_the_yearly_result(tmp_path):
    ref = _on(seed=42)
    for _ in range(51):
        ref.step_week()
    p = _save(ref, tmp_path / "w51.sav")
    loaded = [_load(p, ref) for _ in range(2)]
    for _ in range(2):
        ref.step_week()
        for lc in loaded:
            lc.step_week()
    for lc in loaded:
        assert lc.state.compute_state_hash() == ref.state.compute_state_hash()
        assert lc.state.m46_resources["records"][OIGNIES]["revealed_year"] == 1837
    q = _save(ref, tmp_path / "w53.sav")
    back = _load(q, ref)
    from game.history.resource_discovery import view

    assert view(back.state) == view(ref.state) and set(view(back.state).by_state_uid) == READONLY


def _env(path: Path):
    import msgpack
    import zstandard as zstd

    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload) -> Path:
    import msgpack
    import zstandard as zstd

    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


@pytest.mark.parametrize("name", ["readonly_uid_moved", "readonly_code_changed", "oignies_forged", "source_edited"])
def test_tampered_saves_are_refused(tmp_path, name):
    from game.core.persistence import SaveLoadError

    core = _on(seed=1000)
    for _ in range(53):
        core.step_week()
    env = _env(_save(core, tmp_path / "ok.sav"))
    d = env["state"]["m46_resources"]
    if name == "readonly_uid_moved":  # Baden's salt moved to Sichuan (both read-only states)
        d["defs"]["ets36_rappenau"]["parts"][0].update(state_uid=1316175024, state_code="hist1836.ASI.QING_SICHUAN")
    elif name == "readonly_code_changed":
        d["defs"]["ets36_shenhai"]["parts"][0]["state_code"] = "hist1836.ASI.QING_YUNNAN"
    elif name == "oignies_forged":  # seed 1000 does not find it in 1837
        d["records"][OIGNIES].update(revealed_year=1837, revealed_week=52)
    else:
        d["defs"]["ets36_betts"]["source"] = "다른 근거"
    bad = _write(tmp_path / f"{name}.sav", env)
    h = core.state.compute_state_hash()
    with pytest.raises(SaveLoadError):
        _load(bad, core)
    assert core.state.compute_state_hash() == h


def test_r1_synthetic_fixture_still_runs_unchanged():
    from game.history import resource_discovery as rd

    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert rd.data_sha256(raw).startswith("bbaea4034a01")
    core = _on(data=FIXTURE)
    assert all("source" not in df and "production_basis" not in df for df in core.state.m46_resources["defs"].values())
    assert rd.view(core.state).by_state_uid == {}


# ------------------------------------------------------------------ the region detail (play and read-only)

def _window(monkeypatch, player: int = 4):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ETS_M46_RESOURCE_DISCOVERY", "1")
    monkeypatch.setenv("ETS_M46_RESOURCE_DATA", str(OFFICIAL))
    from game.ui.main_window import MainWindow

    return MainWindow(str(S1836), player_country_id=player, start_worker=False)


def test_region_detail_shows_play_and_readonly_rows_and_hides_oignies(monkeypatch):
    from game.ui.main_window import MapDetail

    win = _window(monkeypatch)
    st = win.worker._core.state
    insp = win.region_inspector
    insp.set_selected_region(_row(st, "hist1836.PRU_RHINELAND"))
    t = insp.resources_text()
    assert "게르스바일러 프린츠 빌헬름 탄광" in t and "오버푈클링겐 게르하르트 탄광" in t and "추정 지속" in t
    # ETS-M46-R2-23: the evidence stays in the data (ln.source) and the review documents, never in the player's tab
    assert "현재 산출량 보장 없음" in t and "매장량 미상" in t and "근거" not in t and "E008" not in t
    insp.set_selected_region(_row(st, "hist1836.FRA_FLANDERS"))
    assert "이 주에 표시할 자원이 없습니다" in insp.resources_text() and "우아니" not in insp.resources_text()
    insp.show_map_detail(MapDetail(1104741332, "state", "바덴 [바덴]", ("<b>바덴</b>",)))
    t = insp.resources_text()
    assert insp.resources_tab_visible() and "라펜아우 제염소" in t and "뒤르하임 제염소" in t
    assert "읽기 전용 역사 주" in t and "근거" not in t and "W052" not in t
    insp.show_map_detail(MapDetail(1104741332, "water", "물", ("<b>물</b>",)))  # a water body never shows deposits
    assert "이 주에 표시할 자원이 없습니다" in insp.resources_text()
    win.close()
