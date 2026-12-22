"""At fractional display scaling every OpenGL view draws all pixels of the framebuffer Qt made for it.

Real windows (tools/check_device_pixels.py) under an X display or xvfb-run; skipped, not passed, where neither exists."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("scale", [1.25, 1.5])
def test_no_view_leaves_the_last_row_or_column_undrawn(tmp_path, scale):
    out = tmp_path / "px.json"
    cmd = [sys.executable, str(ROOT / "tools" / "check_device_pixels.py"), "--scale", str(scale), "--json", str(out)]
    if not os.environ.get("DISPLAY"):
        if shutil.which("xvfb-run") is None:
            pytest.skip("no X display and no xvfb-run: display scaling NOT checked here")
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1700x1200x24", *cmd]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=str(ROOT),
                       env=dict(os.environ, QT_QPA_PLATFORM="xcb", PYTHONPATH=str(ROOT)))
    assert out.exists(), r.stdout[-1000:] + r.stderr[-3000:]
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert set(rep) == {"viewport", "globe", "detail_map", "giants", "engine1"}
    for name, v in rep.items():
        assert v["dpr"] == scale and v["drew"] and v["short"] == [], (name, v)
        # the end of each view: a window that outlives QApplication aborts the process on Windows (0xC0000409)
        assert v["gpu_objects"] == ("with the context" if name in ("viewport", "globe") else "released")
        assert v["widget_deleted"] and v["context_destroyed"], (name, v)
    assert "OK   application end: windows left []" in r.stdout, r.stdout + r.stderr[-3000:]
    assert r.returncode == 0, (r.returncode, r.stderr[-3000:])
    assert "Traceback" not in r.stderr and "already deleted" not in r.stderr, r.stderr[-3000:]
