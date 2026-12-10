"""M42-011: long country names no longer push the window past a 1364 px screen. Offscreen.

Codex audit: with GBR (full name 그레이트브리튼 아일랜드 연합왕국) the window needed about 1601 px on a
1364 px Linux desktop, so the right-hand controls were off screen. Countries now have a short display
name (full name in the tooltip), and the top-bar texts shrink with "…" instead of widening the window.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
SMALL_SCREEN = 1364


def _app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _codes(name):
    return [c["code"] for c in json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))["countries"]]


@pytest.mark.parametrize("scenario,code", [(("scenario_1836.json"), c) for c in _codes("scenario_1836.json")]
                         + [("scenario_1957.json", "SOV"), ("scenario_2035.json", "INI")])
def test_window_fits_a_1364_px_screen_for_every_country(scenario, code):
    app = _app()
    from game.ui.main_window import MainWindow

    w = MainWindow(f"data/{scenario}", player_country_id=_codes(scenario).index(code), start_worker=False)
    try:
        w._on_state_diff(w.worker.request_initial_snapshot())
        w._on_status_message("불러오기 완료: 아주_긴_이름의_세이브_파일_" + "가" * 80 + ".sgs (경고 3건)")
        app.processEvents()
        assert w.minimumSizeHint().width() <= SMALL_SCREEN, (code, w.minimumSizeHint().width())
        w.resize(SMALL_SCREEN, 768)
        w.show()
        app.processEvents()
        assert w.width() <= SMALL_SCREEN
        # every top-bar control is inside the window
        bar = w._top_bar
        lay = bar.layout()
        for i in range(lay.count()):
            wd = lay.itemAt(i).widget()
            if wd is not None:
                assert wd.geometry().right() <= bar.width(), (type(wd).__name__, wd.geometry().right(), bar.width())
        full = w.worker._core.state.country_display_names[_codes(scenario).index(code)]
        assert full in w._lbl_country.toolTip()
    finally:
        w.close()


def test_1836_short_names_and_full_names():
    from game.core.engine import SimulationCore
    from game.ui.scenario_meta import read_scenario_meta, scenario_meta_from_snapshot

    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1836.json"), seed=1)
    st = core.state
    gbr = st.country_code_to_idx["GBR"]
    assert st.country_display_names[gbr] == "그레이트브리튼 아일랜드 연합왕국"
    assert st.country_short_names[gbr] == "영국"
    meta = read_scenario_meta(ROOT / "data" / "scenario_1836.json")
    assert meta.short_names[gbr] == "영국" and meta.country_names[gbr] == "그레이트브리튼 아일랜드 연합왕국"
    assert scenario_meta_from_snapshot(core.create_snapshot()).short_names == meta.short_names
    # scenarios without short names use the full name
    st35 = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=1).state
    assert st35.country_short_names == st35.country_display_names


def test_elided_label_cuts_and_grows_back():
    _app()
    from game.ui.elided_label import ElidedLabel

    lab = ElidedLabel("짧음", min_width=40)
    long_text = "국고 $13,537,549 (+0) | GDP $0 | SoL 10.00 | 위신 150 " * 3
    lab.setText(long_text)
    assert lab.minimumSizeHint().width() == 40 and lab.sizeHint().width() > 300
    lab.resize(120, 30)
    assert lab.is_elided() and lab.text() == long_text and lab.toolTip() == long_text
    lab.setText("짧음", tooltip="전체 이름")
    lab.resize(lab.sizeHint())
    assert not lab.is_elided() and lab.toolTip() == "전체 이름"
