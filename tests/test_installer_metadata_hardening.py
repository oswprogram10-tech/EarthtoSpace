"""Celestial metadata hardening R1: two validation defects found by the independent review.

1. An APPROVED GLB release record passed with ``source`` null, ``evidence`` made of white space only or a number, or a SHA-256
   with a trailing new line (``re.match(r"^...$")`` lets "$" match before a final new line). Approval now needs ``evidence`` and
   ``source`` to be real texts and the SHA-256 to be exactly 64 lower-case hex digits (fullmatch).
2. The standalone payload audit refused fewer kernel extensions than the stage contract (no ``.tf``/``.tm``/``.tsc``/``.bc``/
   ``.ti``/``.cmt``, no ``*/kernels/*`` folder, no ``.fbx``). It now reads the contract's ``never`` rules; the packaged self-test
   carries a copy that this file keeps equal.
Nothing here approves any right, bundles a model or a kernel, or changes the committed 126 PENDING entries."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from build import installer_selftest as st
from tools import audit_release_payload as au
from tools import body_glb_release_allowlist as gl
from tools import stage_release_assets as sa

ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT / "build" / "release_assets_policy.json").read_text(encoding="utf-8"))


def _ids():
    return json.loads((ROOT / "assets/bodies/body_asset_ids.json").read_text(encoding="utf-8"))


# P0 (schema /2): an approved record must also link its required notice(s); one synthetic notice, made here, never shipped
NOTICE_BYTES = b"Synthetic test notice (P0): not a real licence; approves nothing.\n"
NOTICE = {"notice_id": "pack-t/license", "role": "license", "file_name": "LICENSE.txt",
          "path": "assets/bodies/glb/notices/pack-t/LICENSE.txt", "bytes": len(NOTICE_BYTES),
          "sha256": hashlib.sha256(NOTICE_BYTES).hexdigest()}


def _with_notice(base):
    f = base / NOTICE["path"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(NOTICE_BYTES)


def _approved(e, **kw):
    return {**e, "rights_status": "APPROVED", "evidence": "decision record X", "bytes": 10, "sha256": "a" * 64, "reuse_confirmed": True,
            "source": "private pack v1", "notices": [dict(NOTICE)], **kw}


# ---------------------------------------------------------------- 1. GLB release records

BAD_TEXTS = [None, "", " ", "   ", "\t", "\n", " \n\t ", 0, 1, 12345, 1.5, True, False, [], ["record"], {}, {"a": "b"},
             "12345", "2026", "--", "-", "?", "null", "NULL", "None", "n/a", "N/A", "tbd", "TBD", "unknown", "pending", "todo",
             " decision record X", "decision record X ", "decision record X\n"]


@pytest.mark.parametrize("field", ["evidence", "source"])
@pytest.mark.parametrize("value", BAD_TEXTS, ids=repr)
def test_an_approved_record_needs_a_real_text_for_evidence_and_source(field, value):
    doc = gl.generate(_ids())
    e = _approved(doc["entries"][0], **{field: value})
    assert not gl.releasable(e), (field, value)
    assert any(d.startswith(field) for d in gl.approval_defects(e)), (field, value)
    bad = json.loads(json.dumps(doc))
    bad["entries"][0] = e
    assert gl.problems(bad, _ids()), (field, value)  # an APPROVED record that is not complete is a manifest error
    assert gl.allowlist(bad) == []


BAD_SHAS = ["a" * 64 + "\n", "a" * 64 + "\r\n", "a" * 64 + " ", " " + "a" * 64, "\n" + "a" * 64, "a" * 63, "a" * 65, "A" * 64,
            "g" * 64, "a" * 32 + "-" + "a" * 31, "0x" + "a" * 62, "", None, 0, int("1" * 20), ["a" * 64], "a" * 64 + "\x00"]


@pytest.mark.parametrize("sha", BAD_SHAS, ids=repr)
def test_an_approved_record_needs_exactly_64_lower_case_hex_digits(sha):
    doc = gl.generate(_ids())
    e = _approved(doc["entries"][0], sha256=sha)
    assert not gl.is_sha256(sha) and not gl.releasable(e), repr(sha)
    bad = json.loads(json.dumps(doc))
    bad["entries"][0] = e
    assert gl.problems(bad, _ids()), repr(sha)


@pytest.mark.parametrize("sha", ["a" * 64 + "\n", "A" * 64, "a" * 63])
def test_a_pending_record_with_a_malformed_sha_is_a_manifest_error_too(sha):
    doc = gl.generate(_ids())
    doc["entries"][5].update(sha256=sha, bytes=10)
    assert any("sha256" in p for p in gl.problems(doc, _ids()))


@pytest.mark.parametrize("field,value", [("evidence", 7), ("source", 3.0), ("evidence", ["x"]), ("source", {"a": 1})])
def test_a_non_text_evidence_or_source_is_a_manifest_error_even_while_pending(field, value):
    doc = gl.generate(_ids())
    doc["entries"][2][field] = value
    assert any(field in p for p in gl.problems(doc, _ids()))


def test_a_fully_recorded_real_record_is_still_releasable_and_nothing_is_approved_today():
    doc = gl.generate(_ids())
    e = _approved(doc["entries"][0])
    assert gl.releasable(e) and gl.approval_defects(e) == []
    assert gl.is_sha256("0123456789abcdef" * 4)
    committed = json.loads(gl.MANIFEST_PATH.read_text(encoding="utf-8"))
    assert gl.MANIFEST_PATH.read_bytes() == gl.dumps(gl.generate(_ids()))  # the committed manifest bytes did not change
    assert gl.problems(committed, _ids()) == []
    assert [x["rights_status"] for x in committed["entries"]] == ["PENDING"] * 126
    assert gl.allowlist(committed) == []


def test_the_validator_uses_fullmatch_for_every_hash():
    src = (ROOT / "tools" / "body_glb_release_allowlist.py").read_text(encoding="utf-8")
    assert "HEX64.match(" not in src and "HEX64.search(" not in src and "HEX64.fullmatch(" in src


# ---------------------------------------------------------------- 2. payload audit = stage contract

def _contract_patterns():
    return tuple(p.lower() for rule in POLICY["never"] for p in rule["patterns"])


def test_the_audit_and_the_packaged_self_test_refuse_exactly_the_stage_contract_never_rules():
    assert au.NEVER_PATTERNS == _contract_patterns()
    assert st.NEVER_PATTERNS == _contract_patterns()  # build/ is not packaged: the self-test's copy must not drift
    want = {p[1:] for p in _contract_patterns() if p.startswith("*.") and "/" not in p}
    assert set(au.FORBIDDEN_SUFFIXES) == want | {".nbc", ".nbi"} == set(st.FORBIDDEN_SUFFIXES)
    assert {".tf", ".tm", ".tsc", ".bc", ".ti", ".cmt", ".fbx"} <= want  # the previously missing ones


CONTRACT_NAMES = ["k/moon_de440_250416.tf", "k/meta.tm", "x/A.TM", "x/clock.tsc", "x/att.bc", "x/inst.ti", "x/notes.cmt",
                  "m/ship.fbx", "_internal/kernels/readme.txt", "a/kernels/b/c.json", "x/de440.bsp", "x/pck00011.tpc",
                  "x/naif0012.tls", "x/m.bpc", "x/m.bds", "x/m.dsk", "x/m.glb", "x/m.gltf", "x/m.blend"]


@pytest.mark.parametrize("rel", CONTRACT_NAMES)
def test_every_name_the_stager_refuses_is_refused_by_the_audit_and_the_self_test(rel, tmp_path):
    assert sa.classify(rel, POLICY)[0] == "exclude", rel  # the stager's own verdict
    payload = tmp_path / "payload"
    f = payload / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x")
    (payload / "EarthtoSpace.exe").write_bytes(b"MZ clean program")
    rep = au.audit(payload, tmp_path / "checkout", inspect=False)
    assert not rep["ok"] and [x["path"] for x in rep["forbidden"]] == [rel], rel
    assert au.never_match(rel) and st.never_match(rel), rel


# (the S32 pair itself is not written here: a fake '{}' manifest is refused by the audit's own pair check, by design)
@pytest.mark.parametrize("rel", ["_internal/assets/sky/kernel_manifest.json", "_internal/data/scenario_2035.json",
                                 "_internal/kernelsx/a.json", "_internal/numpy/core/tf.py", "x/a.tff", "x/a.tmp", "x/a.bcd"])
def test_names_outside_the_contract_still_pass(rel, tmp_path):
    assert au.never_match(rel) is None and st.never_match(rel) is None, rel
    payload = tmp_path / "payload"
    f = payload / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"{}")
    (payload / "EarthtoSpace.exe").write_bytes(b"MZ clean program")
    assert au.audit(payload, tmp_path / "checkout", inspect=False)["forbidden"] == [], rel


def test_the_self_test_bundle_check_refuses_a_tf_and_a_kernels_folder(tmp_path):
    app = tmp_path / "app"
    (app / "k").mkdir(parents=True)
    (app / "k" / "moon.tf").write_bytes(b"frame kernel")
    (app / "x" / "kernels").mkdir(parents=True)
    (app / "x" / "kernels" / "a.txt").write_bytes(b"kernel")
    manifest = tmp_path / "STAGE_MANIFEST.json"
    manifest.write_text(json.dumps({"files": []}), encoding="utf-8")
    problems = st.verify_bundle(app, manifest)
    assert "NOT_APPROVED file in the package: k/moon.tf" in problems
    assert "NOT_APPROVED file in the package: x/kernels/a.txt" in problems


def test_both_installer_ci_jobs_run_these_tests():
    ci = (ROOT / ".github" / "workflows" / "installer-foundation.yml").read_text(encoding="utf-8")
    assert ci.count("tests/test_installer_metadata_hardening.py") == 2  # Linux and Windows test lists
