"""M5-D giants view R3: GL resource lifecycle in the real game entry point (build/m2_app.py). Display only.

The country dialog is accepted automatically; the Qt event loop runs this script instead of a player. With
EARTHTOSPACE_GIANTS_VIEW=1 (GPU) it clicks Jupiter's mark and walks, in order:
  1 normal open -> "태양계로 돌아가기"         (normal release)
  2 open -> a draw failure after the first frame (failure release)
  3 open with a shader that does not compile      (start failure: nothing made, nothing left)
  4 open again -> back                             (re-entry after failures)
  5 open -> switch through all 4 bodies -> back    (one renderer, one release)
  6 open -> quality "낮음 · CPU"                  (fallback: GL released, CPU draws) -> back
  7 open -> close twice and release twice          (idempotent cleanup)
After every step it asks GL itself whether the step's objects still exist: the program and buffer from the
main map's context (same share group as the observation widget's: glIsProgram / glIsBuffer), right after the
release and again after Qt deleted the widget; the vertex array, which GL never shares between contexts,
inside the owning context at the moment of the release (glIsVertexArray, plus program and buffer there too).
It also checks the widget's release count (exactly 1 when something was made). Also checks
that the game state hash and the solar view's GL picture are unchanged. Writes gl_lifecycle_<scenario>.json.

Linux:  QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5d_giants_gl_lifecycle.py --out OUT
Windows: .venv\\Scripts\\python tools/m5d_giants_gl_lifecycle.py --out OUT
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def pump(app, seconds: float = 0.3) -> None:
    """Run events for a while, including deleteLater (this script stands in for the event loop, and
    processEvents alone leaves deferred deletes to it): "after delete" checks see a really deleted widget."""
    from PySide6.QtCore import QCoreApplication, QEvent

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.01)


def img_sha(img) -> str:
    img = img.convertToFormat(img.Format.Format_RGBA8888)
    return hashlib.sha256(bytes(img.constBits())[: img.sizeInBytes()]).hexdigest()


def run(args) -> dict:
    os.environ["EARTHTOSPACE_GIANTS_VIEW"] = "1"
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QOpenGLContext
    from PySide6.QtTest import QTest
    import shiboken6
    from PySide6.QtWidgets import QApplication

    import build.m2_app as m2
    from game.renderer.picking import VIEW_LAYER_SOLAR
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    scenario = ROOT / "data" / f"scenario_{args.scenario}.json"
    codes = [c["code"] for c in json.loads(scenario.read_text(encoding="utf-8"))["countries"]]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rep: dict = {"scenario": args.scenario, "steps": {}}

    def fake_exec(dlg):
        combo = dlg._scen_combo
        combo.setCurrentIndex(next(i for i in range(combo.count()) if Path(combo.itemData(i)).name == scenario.name))
        dlg._list.setCurrentRow(codes.index(args.country))
        dlg._accept_selected()
        return CountrySelectDialog.DialogCode.Accepted

    def scripted_exec(app):
        win = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
        win.resize(1460, 900)
        t0 = time.monotonic()
        while win.current_diff is None and time.monotonic() - t0 < 60:
            pump(app, 0.1)
        win.worker.set_paused(True)
        pump(app, 1.0)
        core = win.worker._core
        with win.worker._core_lock:
            h0 = core.state.compute_state_hash()
        ctl = win.giants_view
        win.switch_layer(VIEW_LAYER_SOLAR)
        pump(app, 0.8)
        vp = win.viewport
        fb0 = img_sha(vp.grabFramebuffer())
        jx, jy = next((x, y) for k, x, y in ctl.marks() if k == "jupiter")

        def alive(ids: dict) -> dict:
            """Ask GL (in the main map's context, which shares objects with the observation widget's)."""
            vp.makeCurrent()
            try:
                f = QOpenGLContext.currentContext().extraFunctions()
                test = {"program": f.glIsProgram, "buffer": f.glIsBuffer}  # VAOs are not shared: see watch()
                return {k: bool(test[k](v)) for k, v in ids.items() if k in test}
            finally:
                vp.doneCurrent()

        def open_jupiter(wait: float = 1.2):
            QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             QPoint(int(round(jx)), int(round(jy))))
            pump(app, wait)
            return ctl.page

        def surface_facts(surf) -> dict:
            d = {"path": type(surf).__name__, "frames_drawn": int(surf.frames_drawn), "error": surf.error}
            if hasattr(surf, "context") and surf.context() is not None:
                d["shares_with_map"] = bool(QOpenGLContext.areSharing(surf.context(), vp.context()))
            return d

        def gl_ids(surf) -> dict:
            if hasattr(surf, "gl_object_ids"):
                return surf.gl_object_ids()
            r = getattr(surf, "renderer", None)  # R2 widget (no helper): same objects
            return {} if r is None else {"program": r.prog.glo, "buffer": r.vbo.glo, "vertex_array": r.vao.glo}

        def watch(surf, ids: dict) -> dict:
            """Record, inside the release itself (owning context current), whether the objects are gone."""
            seen: dict = {"calls": 0}
            r = getattr(surf, "renderer", None)
            if r is None:
                return seen
            orig = r.release

            def release_and_look():
                orig()
                seen["calls"] += 1
                cur = QOpenGLContext.currentContext()
                seen["owning_context_current"] = cur is not None and QOpenGLContext.areSharing(cur, vp.context()) \
                    and cur is not vp.context()
                f = cur.extraFunctions()
                test = {"program": f.glIsProgram, "buffer": f.glIsBuffer, "vertex_array": f.glIsVertexArray}
                seen["alive_in_owner"] = {k: bool(test[k](v)) for k, v in ids.items()}

            r.release = release_and_look
            return seen

        def back(page) -> None:
            QTest.mouseClick(page.btn_back, Qt.MouseButton.LeftButton)

        # 1 normal open -> back
        page = open_jupiter()
        surf = page.surface
        s = surface_facts(surf)
        ids = gl_ids(surf)
        s.update(ids=ids, alive_open=alive(ids))
        w = watch(surf, ids)
        back(page)  # synchronous: the release runs inside this click
        s.update(alive_after=alive(ids), releases=getattr(surf, "gpu_releases", None),
                 note=getattr(surf, "release_note", None))
        pump(app, 0.5)
        s.update(in_release=w, alive_after_delete=alive(ids), widget_deleted=not shiboken6.isValid(surf))
        s["back_on_solar"] = ctl.page is None and win._view_stack.currentWidget() is vp
        rep["steps"]["1_normal_back"] = s

        # 2 draw failure after the first frame
        page = open_jupiter()
        surf = page.surface
        s = surface_facts(surf)
        ids = gl_ids(surf)
        s.update(ids=ids, alive_open=alive(ids))
        holder = {"surf": surf}
        w = watch(surf, ids)

        def broken_draw(*_a, **_k):
            raise RuntimeError("injected draw failure (R3 check)")

        surf.renderer.draw = broken_draw
        surf.update()
        pump(app, 1.0)
        s.update(alive_after=alive(ids), releases=getattr(holder["surf"], "gpu_releases", None),
                 note=getattr(holder["surf"], "release_note", None),
                 error=holder["surf"].error, page_closed=ctl.page is None,
                 back_on_solar=win._view_stack.currentWidget() is vp, notice=ctl.notice.isVisible(),
                 counters=dict(ctl.counters), in_release=w)
        pump(app, 0.5)
        s["alive_after_delete"] = alive(ids)
        rep["steps"]["2_draw_failure"] = s

        # 3 start failure (shader does not compile): nothing made, nothing left
        import game.giants_view.shading as shading

        good = shading.FRAG
        shading.FRAG = good.replace("void main(){", "void main(){ injected_r3_check_error;", 1)
        try:
            page = open_jupiter(1.5)
        finally:
            shading.FRAG = good
        rep["steps"]["3_start_failure"] = {"page_closed": ctl.page is None, "back_on_solar":
                                           win._view_stack.currentWidget() is vp, "notice": ctl.notice.isVisible(),
                                           "last_error": (ctl.last_error or "")[:160], "counters": dict(ctl.counters)}

        # 4 re-entry -> back
        page = open_jupiter()
        surf = page.surface
        s = surface_facts(surf)
        ids = gl_ids(surf)
        s.update(ids=ids, alive_open=alive(ids), notice_hidden=not ctl.notice.isVisible())
        w = watch(surf, ids)
        back(page)
        s.update(alive_after=alive(ids), releases=getattr(surf, "gpu_releases", None))
        pump(app, 0.5)
        s.update(in_release=w, alive_after_delete=alive(ids), widget_deleted=not shiboken6.isValid(surf))
        s["back_on_solar"] = ctl.page is None and win._view_stack.currentWidget() is vp
        rep["steps"]["4_reentry_back"] = s

        # 5 all 4 bodies in one page -> back
        page = open_jupiter()
        surf = page.surface
        ids = gl_ids(surf)
        seen = []
        for key in ("saturn", "uranus", "neptune", "jupiter"):
            page.combo_body.setCurrentIndex(page.combo_body.findData(key))
            pump(app, 0.6)
            seen.append((key, page.surface is surf, int(surf.frames_drawn), gl_ids(surf) == ids))
        s = {"switches": seen, "ids": ids, "alive_open": alive(ids)}
        w = watch(surf, ids)
        back(page)
        s.update(alive_after=alive(ids), releases=getattr(surf, "gpu_releases", None))
        pump(app, 0.5)
        s.update(in_release=w, alive_after_delete=alive(ids), widget_deleted=not shiboken6.isValid(surf))
        rep["steps"]["5_four_bodies_back"] = s

        # 6 fallback to the CPU path inside the page
        page = open_jupiter()
        gl_surf = page.surface
        ids = gl_ids(gl_surf)
        s = {"ids": ids, "alive_open": alive(ids)}
        w = watch(gl_surf, ids)
        page.combo_quality.setCurrentIndex(page.combo_quality.findData("low"))
        s.update(alive_after_switch=alive(ids), gl_releases=getattr(gl_surf, "gpu_releases", None))
        pump(app, 1.0)
        s.update(cpu=surface_facts(page.surface), in_release=w, alive_after_delete=alive(ids))
        win.grab().save(str(out / f"{args.scenario}_cpu_fallback.jpg"), "JPG", 88)
        back(page)
        pump(app, 0.5)
        s["back_on_solar"] = ctl.page is None and win._view_stack.currentWidget() is vp
        rep["steps"]["6_cpu_fallback"] = s

        # 7 cleanup twice (controller close, widget release, page release), before Qt deletes anything
        page = open_jupiter()
        surf = page.surface
        ids = gl_ids(surf)
        s = {"ids": ids, "alive_open": alive(ids)}
        w = watch(surf, ids)
        errors = []
        for call in (ctl.close, ctl.close, surf.release_gpu, surf.release_gpu, page.release, page.release):
            try:
                call()
            except Exception as exc:  # noqa: BLE001 - recorded, the check fails on it
                errors.append(f"{type(exc).__name__}: {exc}")
        s.update(alive_after=alive(ids), releases=getattr(surf, "gpu_releases", None), errors=errors,
                 counters=dict(ctl.counters))
        pump(app, 0.8)  # Qt deletes the page and its context now: the destroy hook must not release again
        s.update(releases_after_delete=getattr(surf, "gpu_releases", None), in_release=w,
                 alive_after_delete=alive(ids))
        s["back_on_solar"] = ctl.page is None and win._view_stack.currentWidget() is vp
        rep["steps"]["7_double_cleanup"] = s

        pump(app, 0.5)
        rep["solar_fb_unchanged"] = img_sha(vp.grabFramebuffer()) == fb0
        rep["solar_fb_sha"] = fb0[:12]
        with win.worker._core_lock:
            rep["state_hash_unchanged"] = core.state.compute_state_hash() == h0
        rep["gl"] = vp.renderer_status()
        win.close()
        return 0

    CountrySelectDialog.exec = fake_exec
    QApplication.exec = scripted_exec
    m2.QApplication.exec = scripted_exec
    rep["exit_code"] = m2.launch_m2_app()
    (out / f"gl_lifecycle_{args.scenario}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1),
                                                             encoding="utf-8")
    return rep


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenario", default="2035", choices=("2035", "1957"))
    ap.add_argument("--country", default="USA")
    print(json.dumps(run(ap.parse_args()), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
