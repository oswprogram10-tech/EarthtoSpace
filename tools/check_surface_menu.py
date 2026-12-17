"""Exercise installed build.m2_app via QTest. No user saves. Run from the host checkout."""

import hashlib
import os
import shutil
import sys
import tempfile
import traceback
from time import perf_counter
from pathlib import Path

from build import m2_app
from game.core.persistence import load_simulation, save_simulation
from game.renderer.picking import VIEW_LAYER_SOLAR
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

fmt = QSurfaceFormat()
fmt.setVersion(3, 3)
fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
QSurfaceFormat.setDefaultFormat(fmt)
year = sys.argv[1]
absent = "--absent" in sys.argv
app = QApplication.instance() or QApplication([sys.argv[0]])
fail = []
done = []
captures = os.environ.get("SURFACE_CAPTURE")


def report(*a):
    print(*a, flush=True)


def err(t, e, tb):
    fail.append("".join(traceback.format_exception(t, e, tb)))
    report(fail[-1])
    for window in app.topLevelWidgets():
        if isinstance(window, m2_app.MainWindow):
            window.close()
    app.exit(1)


sys.excepthook = err


def rss():
    return (
        round(int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20, 2)
        if sys.platform == "linux"
        else None
    )


def settle():
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    QTest.qWait(20)
    assert not fail


def click(obj):
    assert obj and obj.isVisible() and obj.isEnabled()
    QTest.mouseClick(obj, Qt.MouseButton.LeftButton)
    settle()


def key(obj, k, mod=Qt.KeyboardModifier.NoModifier):
    QTest.keyClick(obj, k, mod)
    settle()


def visible(cls):
    return next((w for w in app.topLevelWidgets() if isinstance(w, cls) and w.isVisible()), None)


def atlas(w):
    return next(
        (v for v in w.findChildren(QDialog) if v.objectName() == "surfaceAtlas" and v.isVisible()), None
    )


def operate(w):
    assert w.worker.isRunning() and w.worker._paused
    state = w.worker._core.state
    before = state.compute_state_hash()
    prior = w._view_stack.currentWidget()
    assert not any(
        k in sys.modules
        for k in [
            "game.moon_runtime",
            "game.surface_venus",
            "game.renderer.mars",
            "game.surface_mercury",
            "game.renderer.asteroids",
            "game.surface_hub.dialog",
        ]
    )
    report(
        "campaign", year, "paused hash", before, "RSS MiB", rss(), "solar", w.layer_unlocked(VIEW_LAYER_SOLAR)
    )
    w.activateWindow()
    w.raise_()
    QTest.qWait(100)
    if absent:
        assert not hasattr(w, "surface_action")
        key(w, Qt.Key.Key_F8)
        assert not atlas(w)
        report("PASS stock launch with no pack")
        return
    actions = [a for a in w.menuBar().actions() if a.shortcut().toString() == "F8"]
    assert len(actions) == 1 and actions[0].text() == "천체 지표"
    assert not atlas(w)
    if year == "2035":
        click(w._btn_layer_solar)
        assert w.viewport._view_layer == VIEW_LAYER_SOLAR
        prior = w._view_stack.currentWidget()
    rect = w.menuBar().actionGeometry(actions[0])
    assert rect.width() > 0
    started = perf_counter()
    QTest.mouseClick(w.menuBar(), Qt.MouseButton.LeftButton, pos=rect.center())
    settle()
    if year == "1836":
        assert not atlas(w) and w._view_stack.currentWidget() is w.globe
        assert not w.layer_unlocked(VIEW_LAYER_SOLAR)
        report("PASS 1836 Earth globe retained, solar lock enforced")
    else:
        d = atlas(w)
        assert d and d.view, w._lbl_status.text()
        assert d.combo.count() == 9
        assert d.combo.model().item(d.combo.findData("mars")).isEnabled() == (year == "2035")
        assert "game.surface_venus" not in sys.modules and "game.renderer.asteroids" not in sys.modules

        def press(name):
            click(d.findChild(QPushButton, name))

        def select():
            hit = []
            d.province_selected.connect(hit.append)
            click(d.view)
            d.province_selected.disconnect(hit.append)
            assert hit and hit[-1] == d.selected_id and d.selected_id in d.details.text(), (
                d.key,
                hit,
                d.details.text(),
            )
            assert (
                d.selected_id.startswith(d.key + ":")
                and 1 <= int(d.selected_id.split(":")[1]) <= d.rows[d.key]["count"]
            )
            return d.selected_id

        def check_body():
            v = d.view
            k = d.key
            assert v, d.notice.text()
            if k == "moon":
                assert v.using_gpu, v.renderer_status()
            elif k == "venus":
                d.quality.setCurrentIndex(0)
                settle()
                assert max(v.frame.hits.shape) <= 480
            else:
                assert v.renderer and not getattr(v, "error", None), d.details.text()
            if captures and year == "2035":
                assert d.grab().save(str(Path(captures) / (k + ".png")))
            a = v.grab().toImage()
            colors = {
                a.pixelColor(x, y).rgb() for x in range(0, a.width(), 15) for y in range(0, a.height(), 15)
            }
            assert len(colors) > 12, (k, len(colors))
            first = select()
            if k == "moon":
                report("GL", v.gl_renderer_name)
            key(d, Qt.Key.Key_Space)
            assert d.selected_id == first
            press("plus")
            press("minus")
            if d.lines.isEnabled():
                press("lines")
                assert select().startswith(k + ":")
                press("lines")
            if k == "mercury":
                press("shade")
                assert v.relief == 1.0
            readings = []
            for site in ("north", "south", "seam"):
                press(site)
                if k in ("moon", "mars", "venus", "mercury"):
                    if site != "seam":
                        assert d.selected_id == k + (
                            ":" + str(d.rows[k]["count"]) if site == "south" else ":1"
                        ), (k, d.selected_id, site)
                    else:
                        q = d.model
                        at = {"mars": "at", "venus": "province_at", "mercury": "index", "moon": "locate"}[k]
                        f = getattr(q, at)
                        assert f(0, 180) == f(0, -180)
                readings.append(select())
            if d.sites.isVisible():
                for i in range(1, d.sites.count()):
                    d.sites.setCurrentIndex(i)
                    d.sites.activated.emit(i)
                    settle()
                    if i == 1:
                        report("patch", k, d.details.text().replace("\n", " "))
                        if k == "moon":
                            assert d.selected_id == "moon:10023" and "NAC" in d.details.text()
                        if k == "mars":
                            assert d.selected_id == "mars:26428" and "HiRISE" in d.details.text()
                        if k == "venus":
                            assert "8,873" in d.details.text()
                        if k == "mercury":
                            assert "64 px" in d.details.text()
                    select()
            key(d, Qt.Key.Key_Home)
            assert d.selected_id is None
            report(
                "PASS",
                k,
                "initial",
                first,
                "pole ± / 180",
                readings,
                "viewport",
                v.width(),
                v.height(),
                "RSS MiB",
                rss(),
            )

        if year == "2035":
            for i in range(d.combo.count()):
                assert d.combo.currentIndex() == i
                report("transition_ms", d.key, round((perf_counter() - started) * 1000, 1))
                check_body()
                started = perf_counter()
                key(d, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
            assert d.key == "moon"
            key(d, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            assert d.key == "apophis"
        else:
            select()
            d.combo.setCurrentIndex(d.combo.findData("mercury"))
            settle()
            select()
            report("PASS 1957 Mars locked, available maps select")
        key(d, Qt.Key.Key_Escape)
        assert not atlas(w) and prior is w._view_stack.currentWidget()
        if year == "2035":
            for name in ["moon", "venus", "mercury", "mars", "apophis", "ryugu", "bennu", "psyche", "vesta"]:
                w.activateWindow()
                w.raise_()
                QTest.qWait(70)
                key(w, Qt.Key.Key_F8)
                d = atlas(w)
                assert d is not None
                d.combo.setCurrentIndex(d.combo.findData(name))
                settle()
                assert d.key == name
                select()
                press("back")
                assert not atlas(w) and prior is w._view_stack.currentWidget()
                assert w.viewport._view_layer == VIEW_LAYER_SOLAR
                report("reopened", name, "return PASS RSS MiB", rss())
    assert state.compute_state_hash() == before
    assert w.worker._pending_save_path is None and w.worker._pending_load_path is None
    # Temporary fixture only, copy before reading and verify byte preservation.
    with tempfile.TemporaryDirectory() as td:
        p = save_simulation(w.worker._core, Path(td) / "test.sgs")
        original = hashlib.sha256(p.read_bytes()).hexdigest()
        q = Path(td) / "copy.sgs"
        shutil.copyfile(p, q)
        clone = load_simulation(q)
        assert clone.state.compute_state_hash() == before
        assert all(hashlib.sha256(z.read_bytes()).hexdigest() == original for z in (p, q))
    assert state.compute_state_hash() == before
    report("PASS state hash + private ephemeral save-copy roundtrip", year)


def advance():
    dlg = visible(m2_app.CountrySelectDialog)
    if dlg:
        idx = next(i for i in range(dlg._scen_combo.count()) if year in dlg._scen_combo.itemText(i))
        dlg._scen_combo.setCurrentIndex(idx)
        assert year in str(dlg.selected_scenario_path)
        QTest.mouseClick(dlg.findChild(QPushButton, "PrimaryAction"), Qt.MouseButton.LeftButton)
        QTimer.singleShot(300, advance)
        return
    w = visible(m2_app.MainWindow)
    assert w
    operate(w)
    done.append(True)
    w.close()
    app.quit()


QTimer.singleShot(100, advance)
rc = m2_app.main()
assert rc == 0 and done and not fail, (rc, done, fail)
report("PASS build.m2_app.main()", year)
