"""M4-2.1A: the official 2E static canon E2S-R2E-STATIC-01 (ABCD 5,652 cells) - registration, compile, store,
re-read in a separate process, full fidelity, determinism, A r6 compatibility and isolation from game saves.

The approved ZIP is an input outside version control (.m421a-inputs/). Tests that need it are skipped with that
reason when it is absent (CI); the representation and isolation tests run everywhere.
"""

from __future__ import annotations

import io
import subprocess
import sys
import zipfile
from pathlib import Path

import msgpack
import numpy as np
import pytest

import game.core  # noqa: F401
from game.politics import r2e_static as R
from game.politics.ideology_registry import ideology_registry
from game.politics.static_bundle import StaticBundleError, build_static_bundle, encode_bundle, decode_bundle

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "politics_r2e_static.py"
HAVE_ZIP = R.DEFAULT_ZIP_PATH.is_file()
needs_zip = pytest.mark.skipif(not HAVE_ZIP, reason="approved 2E ZIP not present (.m421a-inputs/, not versioned)")


def _run(*args, timeout=300):
    return subprocess.run([sys.executable, *map(str, args)], cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout)


@pytest.fixture(scope="module")
def members():
    if not HAVE_ZIP:
        pytest.skip("approved 2E ZIP not present")
    return R.read_r2e_zip()


@pytest.fixture(scope="module")
def content(members):
    return R.compile_r2e_members(members)


@pytest.fixture(scope="module")
def bundle(content):
    return R.decode_r2e_bundle(R.encode_r2e_bundle(content))


def _reencode(content: dict, **changes) -> bytes:
    """Re-encode a content dict with some keys replaced; the content hash is recomputed (a 'valid hash' forgery)."""
    c = dict(content)
    c.update(changes)
    return R.encode_r2e_bundle(c)


def _with_array(content: dict, name: str, fn) -> dict:
    rec = content["arrays"][name]
    a = np.frombuffer(rec["data"], dtype=np.dtype(rec["dtype"])).reshape(rec["shape"]).copy()
    fn(a)
    arrays = dict(content["arrays"])
    arrays[name] = {**rec, "data": a.tobytes()}
    return arrays


# --- representation (A-N01, half scores) and isolation: no ZIP needed ------------------------------------------

@pytest.mark.parametrize("s,x2", [("-2.00", -4), ("-1.50", -3), ("-1.00", -2), ("-0.50", -1), ("0.00", 0),
                                  ("0.50", 1), ("1.00", 2), ("1.50", 3), ("2.00", 4)])
def test_scores_are_exact_int_x2_both_ways(s, x2):
    assert R.parse_score_x2(s) == x2
    assert R.format_score(x2) == s


@pytest.mark.parametrize("s", ["-0.00", "2.50", "0.25", "1.5", "1", "+1.00", "3.00", "NS", "", " 1.00", "0.05"])
def test_scores_outside_the_canon_form_are_refused(s):
    with pytest.raises(StaticBundleError):
        R.parse_score_x2(s)


def test_not_wired_into_engine_ai_saves_snapshot_or_state_hash():
    files = ["game/core/engine.py", "game/core/persistence.py", "game/core/state.py", "game/core/snapshot.py",
             *[str(p.relative_to(ROOT)) for d in ("ai", "content") for p in (ROOT / "game" / d).rglob("*.py")]]
    for f in files:
        assert "r2e_static" not in (ROOT / f).read_text(encoding="utf-8"), f


def test_pinned_member_list_is_the_manifest_five_plus_manifest():
    assert sorted(R.R2E_FILES) == ["ABCD_MATRIX_LONG.csv", "ABCD_MATRIX_WIDE.csv", "ABCD_R4_PAIRS.csv",
                                   "LAW_OPTION_REGISTRY.csv", "README.txt"]
    assert set(R.RENDERED_MEMBERS) <= set(R.R2E_FILES)


# --- read: the approved ZIP --------------------------------------------------------------------------------------

@needs_zip
def test_approved_zip_manifest_and_five_files_match_pinned_sha_and_length(members):
    import hashlib
    assert sorted(members) == sorted([R.MANIFEST_NAME, *R.R2E_FILES])
    for n, (sha, size) in R.R2E_FILES.items():
        assert (hashlib.sha256(members[n]).hexdigest(), len(members[n])) == (sha, size)


@needs_zip
def test_changed_or_missing_zip_is_refused(tmp_path):
    data = bytearray(R.DEFAULT_ZIP_PATH.read_bytes())
    data[100] ^= 1
    bad = tmp_path / "bad.zip"
    bad.write_bytes(bytes(data))
    with pytest.raises(StaticBundleError, match="승인 2E ZIP이 아닙니다"):
        R.read_r2e_zip(bad)
    with pytest.raises(StaticBundleError, match="없습니다"):
        R.read_r2e_zip(tmp_path / "missing.zip")
    # re-zipped with an extra member: also not the approved bytes
    buf = io.BytesIO()
    with zipfile.ZipFile(R.DEFAULT_ZIP_PATH) as src, zipfile.ZipFile(buf, "w") as dst:
        for i in src.infolist():
            dst.writestr(i, src.read(i.filename))
        dst.writestr("extra.txt", b"x")
    (tmp_path / "extra.zip").write_bytes(buf.getvalue())
    with pytest.raises(StaticBundleError):
        R.read_r2e_zip(tmp_path / "extra.zip")
    assert R.DEFAULT_ZIP_PATH.read_bytes()  # the original is only read


# --- compile: exact counts, unique keys, registry ----------------------------------------------------------------

@needs_zip
def test_counts_keep_no_stance_valid_zero_and_halves_apart(content, bundle):
    c = content["counts"]
    assert (c["categories"], c["options"], c["ideologies"], c["cells"]) == (40, 157, 36, 5652)
    assert (c["no_stance"], c["valid_zero"], c["valid_half"], c["valid"]) == (2899, 414, 143, 2753)
    assert {g: (v["cells"], v["ns"], v["valid_zero"]) for g, v in c["by_group"].items()} == {
        "A": (1656, 579, 190), "B": (1224, 640, 96), "C": (1548, 812, 80), "D": (1224, 868, 48)}
    s, v, t = bundle.score_x2, bundle.valid, bundle.tier
    assert s.dtype == np.int8 and v.dtype == np.bool_ and s.shape == (36, 157)
    assert ((~v) == (t == 0)).all() and (s[~v] == 0).all()  # NO_STANCE: score 0, tier none, mask False
    assert int((v & (s == 0)).sum()) == 414  # valid 0 is not NO_STANCE
    assert int((v & (s % 2 != 0)).sum()) == 143  # halves kept exactly as int x2


@needs_zip
def test_keys_ids_slots_values_are_the_registry_and_unique(bundle):
    import json
    laws = json.loads((ROOT / "data" / "politics" / "laws.json").read_text(encoding="utf-8"))
    live = [(c["group"], c["id"], o["id"], c["slot"], o["value"]) for c in laws["categories"] for o in c["options"]]
    have = [(bundle.category_group[x], bundle.category_ids[x], l, bundle.category_slot[x], bundle.law_value[j])
            for j, (l, x) in enumerate(zip(bundle.law_ids, bundle.law_category_index))]
    assert have == live and len(set(bundle.law_ids)) == 157 and len(set(bundle.category_ids)) == 40
    reg = ideology_registry()
    assert len(set(bundle.ideology_keys)) == 36
    assert ["ideo." + k for k in bundle.ideology_keys] == [reg.ideologies[o].id for o in bundle.ideology_ordinal]
    assert "licensed" in bundle.law_ids  # a registered id without the 'law.' prefix is kept as it is


def _edit_long(members: dict, old: str, new: str) -> dict:
    m = dict(members)
    text = m["ABCD_MATRIX_LONG.csv"].decode("ascii")
    assert text.count(old) == 1, old
    m["ABCD_MATRIX_LONG.csv"] = text.replace(old, new).encode("ascii")
    return m


@needs_zip
@pytest.mark.parametrize("old,new,msg", [
    ("anarchism,A,A01,law.a01_hereditary_monarchy,6,0,-2.00,vector,1",
     "anarchism,A,A01,law.a01_hereditary_monarchy,6,0,-2.00,none,1", "근거 등급이 none"),
    ("anarchism,A,A01,law.a01_hereditary_monarchy,6,0,-2.00,vector,1",
     "anarchism,A,A01,law.a01_hereditary_monarchy,6,0,-2.00,vector,0", "입장 없음"),
    ("anarchism,A,A01,law.a01_hereditary_monarchy,6,0,-2.00,vector,1",
     "anarchism,A,A01,law.a01_hereditary_monarchy,6,0,-2.25,vector,1", "0.50 단위"),
    ("anarchism,A,A01,law.a01_hereditary_monarchy,6,0,-2.00,vector,1",
     "anarchism,A,A01,law.a01_hereditary_monarchy,7,0,-2.00,vector,1", "등록부와 다릅니다"),
    ("anarchism,A,A01,law.a01_elective_monarchy,6,1,-2.00,vector,1",
     "anarchism,A,A01,law.a01_hereditary_monarchy,6,0,-2.00,vector,1", "키 중복"),
])
def test_compile_refuses_broken_rows(members, old, new, msg):
    with pytest.raises(StaticBundleError, match=msg):
        R.compile_r2e_members(_edit_long(members, old, new))


@needs_zip
def test_a_valid_zero_turned_into_no_stance_is_refused_by_the_counts(members):
    text = members["ABCD_MATRIX_LONG.csv"].decode("ascii")
    line = next(x for x in text.split("\n") if x.endswith(",0.00,vector,1"))
    with pytest.raises(StaticBundleError, match="valid_zero|no_stance"):
        R.compile_r2e_members(_edit_long(members, line + "\n", line.rsplit(",", 3)[0] + ",0.00,none,0\n"))


@needs_zip
def test_registry_that_differs_from_laws_json_is_refused(members):
    m = dict(members)
    m["LAW_OPTION_REGISTRY.csv"] = members["LAW_OPTION_REGISTRY.csv"].replace(b"A,A01,law.a01_republic,6,2",
                                                                              b"A,A01,law.a01_republic,6,9")
    with pytest.raises(StaticBundleError, match="laws.json"):
        R.compile_r2e_members(m)


@needs_zip
def test_a_group_equals_the_approved_r6_compile(content):
    assert content["a_r6"]["differences"] == 0 and content["a_r6"]["cells"] == 1656


@needs_zip
def test_a_r6_bundle_is_unchanged():
    """The default A r6 bundle (reused, not rebuilt) keeps its content and readback after the shared publisher.

    6792476... is the content SHA observed at bf3b9ac and at fe44647 before this change (Windows, Python 3.12.9);
    docs/pol_2_1a_static_start_report.md names 660df23..., which did not reproduce at bf3b9ac in this environment
    (see docs/m4_2_1a_2e_static_report.md)."""
    import hashlib
    import msgpack as mp
    c = build_static_bundle()
    assert c["registry_sha256"]["ideologies.json"] == "b10e3e461e4b4bcf3d53d9337aecfbd494deb5668ed474f4f05b7a4ba0934568"
    # Suppress only the provenance-bearing registry byte hash to prove all prior A payload bytes still match.
    c["registry_sha256"]["ideologies.json"] = "41de5b7e5d24aabc56494f4d97e66b9b7057d20ad93e6abf11268c337234cd01"
    assert hashlib.sha256(mp.packb(c, use_bin_type=True)).hexdigest() == \
        "6792476331d1f230d54d12812210b8a729f2bec03f6d0fd741bfb606d721ada4"
    assert decode_bundle(encode_bundle(c)).dplus_score.shape == (36, 46)


# --- axis_basis (A-N01): status recorded, never supplied ---------------------------------------------------------

@needs_zip
def test_axis_basis_360_is_reported_complete_from_registry(content):
    missing = len(ideology_registry().axis_basis_missing())
    assert missing == 0
    assert content["axis_basis"]["required"] == 360
    assert (content["axis_basis"]["recorded"], content["axis_basis"]["missing"]) == (360 - missing, missing)
    assert content["axis_basis"]["complete"] is (missing == 0)
    forged = {**content["axis_basis"], "complete": True}
    if missing:
        with pytest.raises(StaticBundleError, match="axis_basis"):
            R.decode_r2e_bundle(_reencode(content, axis_basis=forged))


# --- store / re-read / fidelity / determinism ---------------------------------------------------------------------

@needs_zip
def test_bundle_is_faithful_to_every_row_and_rebuilds_the_csv_bytes(bundle, members):
    assert R.fidelity_differences(bundle) == []
    for name in R.RENDERED_MEMBERS:
        assert R.render_member(bundle, name) == members[name]


@needs_zip
def test_two_builds_give_identical_bytes(content, members):
    again = R.compile_r2e_members(R.read_r2e_zip())
    assert msgpack.packb(again, use_bin_type=True) == msgpack.packb(content, use_bin_type=True)
    assert R.encode_r2e_bundle(again) == R.encode_r2e_bundle(content)


@needs_zip
def test_write_then_separate_processes_reread_and_regenerate_identically(tmp_path, content):
    a, b = tmp_path / "one" / "r2e.etspol", tmp_path / "two" / "r2e.etspol"
    for out in (a, b):  # two independent processes, the real entry point
        r = _run(TOOL, "--write", out)
        assert r.returncode == 0, r.stdout + r.stderr
    assert a.read_bytes() == b.read_bytes() == R.encode_r2e_bundle(content)
    r = _run(TOOL, "--check", a)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no_stance=2899 valid_zero=414 valid_half=143 a_r6_differences=0" in r.stdout
    assert "axis_basis recorded=" in r.stdout and "OK every row" in r.stdout
    code = ("import sys, hashlib; import game.politics.r2e_static as R; b = R.read_r2e_bundle(sys.argv[1]); "
            "print(b.content_sha256, hashlib.sha256(b.score_x2.tobytes()+b.tier.tobytes()+b.valid.tobytes()).hexdigest())")
    r = _run("-c", code, a)
    assert r.returncode == 0, r.stderr
    import hashlib
    mine = R.decode_r2e_bundle(a.read_bytes())
    assert r.stdout.split() == [mine.content_sha256, hashlib.sha256(
        mine.score_x2.tobytes() + mine.tier.tobytes() + mine.valid.tobytes()).hexdigest()]


@needs_zip
def test_a_changed_cell_with_a_valid_hash_is_a_reported_difference(content):
    def bump(a):  # a valid -2 becomes -1: same zero/half/NS counts, so only fidelity can see it
        i, j = np.argwhere(a == -4)[0]
        a[i, j] = -2
    b = R.decode_r2e_bundle(_reencode(content, arrays=_with_array(content, "score_x2", bump)))
    diff = R.fidelity_differences(b)
    assert any(d.startswith("행 다름") for d in diff) and any("재구성" in d for d in diff)


@needs_zip
def test_reader_refuses_corruption_and_mixed_stance(tmp_path, content):
    data = R.encode_r2e_bundle(content)
    with pytest.raises(StaticBundleError):
        R.decode_r2e_bundle(data[:-5] + b"xxxxx")
    tier =np.frombuffer(content["arrays"]["tier"]["data"], np.int8).reshape(36, 157)
    i, j = np.argwhere(tier == 0)[0]
    def put(a):
        a[i, j] = 2
    with pytest.raises(StaticBundleError, match="입장 없음"):
        R.decode_r2e_bundle(_reencode(content, arrays=_with_array(content, "score_x2", put)))
    with pytest.raises(StaticBundleError, match="원본 해시"):
        R.decode_r2e_bundle(_reencode(content, source={**content["source"], "zip_sha256": "0" * 64}))
    for forged in ({"axis_basis": {**content["axis_basis"], "missing": "360"}},
                   {"law_value": [str(v) for v in content["law_value"]]},
                   {"ideology_keys": [1] + content["ideology_keys"][1:]}):
        with pytest.raises(StaticBundleError):  # wrong types are a contract error, never a TypeError
            R.decode_r2e_bundle(_reencode(content, **forged))
    # the A r6 bundle and the 2E bundle are not interchangeable
    with pytest.raises(StaticBundleError, match="2E 정적 묶음이 아닙니다"):
        R.decode_r2e_bundle(encode_bundle(build_static_bundle()))
    with pytest.raises(StaticBundleError):
        decode_bundle(data)


@needs_zip
def test_write_contract_saves_folder_suffix_and_no_overwrite(tmp_path, content):
    with pytest.raises(StaticBundleError, match="saves"):
        R.write_r2e_bundle(tmp_path / "saves" / "x.etspol", content)
    with pytest.raises(StaticBundleError, match="saves"):
        R.write_r2e_bundle(tmp_path / "x.sgs", content)
    out = tmp_path / "x.etspol"
    out.write_bytes(b"someone else's file")
    with pytest.raises(StaticBundleError, match="덮어쓸 수 없습니다"):
        R.write_r2e_bundle(out, content)
    assert out.read_bytes() == b"someone else's file"
    ok = tmp_path / "ok.etspol"
    sha = R.write_r2e_bundle(ok, content)
    assert R.write_r2e_bundle(ok, content) == sha  # identical: no-op
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ok.etspol", "x.etspol"]  # no temp left


# --- A-N02: fresh-process import and the existing bootstrap ------------------------------------------------------

@pytest.mark.parametrize("code", [
    "import game.politics.r2e_static",
    "import game.politics.r2e_static; from game.core.engine import SimulationCore",
    "from game.core.engine import SimulationCore; import game.politics.r2e_static",
    "import game.politics.static_bundle, game.politics.r2e_static, game.ai",
])
def test_fresh_process_import_and_bootstrap(code):
    r = _run("-c", code + "; import game; assert game.__file__.startswith(%r)" % str(ROOT))
    assert r.returncode == 0, r.stderr[-2000:]


# --- normal 1957 / 2035 saves are unaffected and kept apart -------------------------------------------------------

@pytest.mark.parametrize("scenario", ["data/scenario_1957.json", "data/scenario_2035.json"])
def test_game_saves_round_trip_and_stay_apart_from_the_static_bundle(tmp_path, scenario):
    from game.core.engine import SimulationCore
    from game.core.persistence import SaveLoadError, load_simulation, save_simulation
    core = SimulationCore.load_scenario(str(ROOT / scenario), seed=1000)
    for _ in range(2):
        core.step_week()
    before = core.state.compute_state_hash()
    path = save_simulation(core, tmp_path / "test.sgs")
    if HAVE_ZIP:
        etspol = tmp_path / "r2e.etspol"
        R.write_r2e_bundle(etspol)
        with pytest.raises(SaveLoadError):
            load_simulation(etspol)  # a static bundle is not a game save
        with pytest.raises(StaticBundleError):
            R.read_r2e_bundle(path)  # a game save is not a static bundle
    loaded = load_simulation(path)
    assert loaded.state.compute_state_hash() == before
    loaded.step_week()
    core.step_week()
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()
