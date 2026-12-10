"""M4-2.1A: tools/compile_dplus.py recompiles the D+ matrix and fails on any difference from the approved CSV."""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DPLUS = ROOT / "data" / "politics" / "r2a_dplus"


def _tool():
    spec = importlib.util.spec_from_file_location("compile_dplus_tool", ROOT / "tools" / "compile_dplus.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_tool_passes_and_rewrites_the_approved_csv_byte_for_byte(tmp_path, capsys):
    out = tmp_path / "long.csv"
    assert _tool().main(["--write", str(out)]) == 0
    assert out.read_bytes() == (DPLUS / "alaw_dplus_matrix_long.csv").read_bytes()
    text = capsys.readouterr().out
    assert "core=31 explicit=39 tag=22 vector=985 none=579" in text
    assert "ranking constraints 16/16" in text and "differences 0" in text


def test_tool_fails_on_a_changed_cell(tmp_path):
    d = tmp_path / "dplus"
    shutil.copytree(DPLUS, d)
    p = d / "alaw_dplus_matrix_long.csv"
    raw = p.read_bytes()
    bad = raw.replace(b"monarchism,law.a01_theocracy,-1.00,explicit,1", b"monarchism,law.a01_theocracy,-1.00,core,1")
    assert bad != raw
    p.write_bytes(bad)
    assert _tool().main(["--dir", str(d)]) == 1


def test_tool_fails_on_a_compile_error(tmp_path):
    d = tmp_path / "dplus"
    shutil.copytree(DPLUS, d)
    p = d / "release_changes.json"
    p.write_bytes(p.read_bytes().replace(b'"explicit": 39', b'"explicit": 38'))
    assert _tool().main(["--dir", str(d)]) == 1
