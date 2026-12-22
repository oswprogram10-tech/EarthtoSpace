"""WINDOWS-CLOSEOUT-R2: the program ends cleanly with an optional GL page open, and marker names are never cut.

The endings run the real build/m2_app.py (tools/check_app_exit.py) under an X display or xvfb-run; skipped, not
passed, where neither exists. The size and the exit of tools/check_device_pixels.py are in test_device_pixels.py."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import check_app_exit as X  # noqa: E402
from game.engine1.widget import LABEL_GAP, MARK_R, place_labels  # noqa: E402

ASC, DESC = 11.0, 3.0


# ------------------------------------------------------------------ endings
def test_repeated_endings_with_the_page_open_are_clean(tmp_path):
    out = tmp_path / "exit.json"
    cmd = [sys.executable, str(ROOT / "tools" / "check_app_exit.py"), "--runs", "3", "--jobs", "2", "--json", str(out)]
    if not os.environ.get("DISPLAY"):
        if shutil.which("xvfb-run") is None:
            pytest.skip("no X display and no xvfb-run: endings NOT checked here")
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1700x1100x24", *cmd]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, cwd=str(ROOT),
                       env=dict(os.environ, QT_QPA_PLATFORM="xcb", PYTHONPATH=str(ROOT)))
    assert out.exists(), r.stdout[-2000:] + r.stderr[-3000:]
    rows = json.loads(out.read_text(encoding="utf-8"))
    assert [(x["page"], x["end"]) for x in rows] == [(p, e) for p in ("engine1", "giants") for e in ("close", "bare") for _ in range(3)]
    assert all(not x["problems"] for x in rows), [x for x in rows if x["problems"]][:2]
    assert all(x["report"]["country"] == "EUR" for x in rows if x["end"] == "close")
    assert r.returncode == 0


GOOD = {"opened": True, "releases": 1, "note": "", "left": False, "surface_owned_by_python": False, "released_before_teardown": 1}


@pytest.mark.parametrize("rc,change,err", [
    (0, {}, "RuntimeError: libshiboken: Internal C++ object (PySide6.QtGui.QOffscreenSurface) already deleted."),  # as reported
    (0xC0000409, {}, ""),
    (0, {"releases": 0}, ""),
    (0, {"note": "컨텍스트 없음: GL 호출 생략"}, ""),  # an exception hidden by skipping the GL calls is no pass either
    (0, {"surface_owned_by_python": True}, ""),
    (0, {"released_before_teardown": 0}, ""),
    (0, {"opened": False}, ""),
])
def test_the_check_itself_reports_every_bad_ending(rc, change, err):
    assert X.judge(0, "EXIT " + json.dumps(GOOD), "", "close")[1] == []
    assert X.judge(rc, "EXIT " + json.dumps({**GOOD, **change}), err, "close")[1]
    assert X.judge(0, "", "", "close")[1]  # died before its last word


# ------------------------------------------------------------------ names
def _box(at, tw):
    return at[0], at[1] - ASC, at[0] + tw, at[1] + DESC


def _cover(a, b):
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def test_names_that_fit_stay_right_of_their_marker():
    marks = [(100.0, 80.0, 30.0), (300.0, 200.0, 47.0), (512.0, 90.0, 37.0)]
    assert place_labels(marks, ASC, DESC, 560, 480) == [(x + LABEL_GAP, y + 5) for x, y, _ in marks]


def test_uranus_and_neptune_at_the_right_edge_of_a_narrow_page():
    """2035-01-01, 560 px wide: Uranus ran to 570 and Neptune's edge arrow to 595; Jupiter stands beside Neptune."""
    marks = [(515.0, 391.0, 24.0), (523.0, 129.0, 36.0), (538.0, 385.0, 46.0)]  # Jupiter, Uranus, Neptune
    at = place_labels(marks, ASC, DESC, 560, 480)
    boxes = [_box(a, m[2]) for a, m in zip(at, marks)]
    assert all(0 <= b[0] and b[2] <= 560 and 0 <= b[1] and b[3] <= 480 for b in boxes)
    assert at[0] == (526.0, 396.0)  # Jupiter fits: not moved
    assert at[1] == (523.0 - LABEL_GAP - 36.0, 134.0)  # left of its marker
    jupiter = (515 - MARK_R, 391 - MARK_R, 515 + MARK_R, 391 + MARK_R)
    assert _cover(boxes[2], boxes[0]) == 0 and _cover(boxes[2], jupiter) == 0


def test_every_position_and_width_stays_inside():
    for w in (320, 434, 560, 860):
        for x in range(0, w + 1, 7):
            for y in (0, 3, 240, 477, 480):
                (tx, base), = place_labels([(x, y, 57.0)], ASC, DESC, w, 480)
                assert 0 <= tx and tx + 57 <= w and base >= ASC and base + DESC <= 480


def test_the_surface_paints_them_there():
    from PySide6.QtWidgets import QApplication

    from game.engine1.session import ExploreSession
    from game.engine1.widget import Engine1GL

    app = QApplication.instance() or QApplication([])
    gl = Engine1GL(ExploreSession())
    gl.labels.resize(560, 480)
    gl.last_frame = SimpleNamespace(markers=[SimpleNamespace(x=x, y=y, label=t) for x, y, t in
                                             ((523, 129, "천왕성"), (538, 385, "해왕성 ▸"), (100, 100, "지구"))])
    assert not gl.labels.grab().isNull()
    assert [p[0] for p in gl.labels.placed] == ["천왕성", "해왕성 ▸", "지구"]
    assert all(0 <= a and b <= 560 for _, a, b in gl.labels.placed), gl.labels.placed
    app.processEvents()
