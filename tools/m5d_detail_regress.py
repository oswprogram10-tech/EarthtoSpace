"""M5-D detail map R3: what the detail-map work must leave alone, recorded so two heads can be compared.

Runs the real MainWindow (GL window under xvfb or Windows) and writes regress.json:
  - 2035 space: the 지구 궤도 / 태양계 / 지구 tabs (page shown, tab checked, detail button, a hash of the frame);
  - 1836 Tongyeong with the switch OFF: the globe at max zoom (frame hash, no detail module, no button);
  - 1836 save: the game saved before and after a detail round trip and the R3 tab presses (bytes and sim hash).
Run it on two checkouts (e.g. R2 and R3) and compare the JSON: equal hashes mean an unchanged picture / save.

    QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5d_detail_regress.py --out OUT
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def pump(app, n=4):
    for _ in range(n):
        app.processEvents()


def img_sha(img) -> str:
    from PySide6.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return hashlib.sha256(bytes(buf.data())).hexdigest()


def frame(w, widget):
    return widget.grabFramebuffer() if hasattr(widget, "grabFramebuffer") else widget.grab().toImage()


def page(w) -> dict:
    cw = w._view_stack.currentWidget()
    name = ("globe" if w.globe is not None and cw is w.globe else "viewport" if cw is w.viewport else
            "detail" if getattr(w, "_detail_view", None) is not None and cw is w._detail_view else "?")
    b = w._layer_group.checkedButton()
    return {"page": name, "tab": b.text() if b is not None else "", "detail_button": not w._btn_detail_map.isHidden()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    os.environ.pop("EARTHTOSPACE_DETAIL_MAP", None)
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.core.persistence import save_simulation
    from game.ui.main_window import VIEW_LAYER_EARTH, VIEW_LAYER_GLOBE, VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR, MainWindow

    rep: dict = {}

    def window(scn: str, code: str):
        p = ROOT / "data" / scn
        codes = [c["code"] for c in json.loads(p.read_text(encoding="utf-8"))["countries"]]
        w = MainWindow(str(p), player_country_id=codes.index(code), start_worker=False)
        w.resize(1460, 900)
        w.show()
        pump(app, 6)
        return w

    # (1) 2035 space tabs
    w = window("scenario_2035.json", "USA")
    sp = {"start": page(w)}
    for name, lv in (("orbit", VIEW_LAYER_ORBIT), ("solar", VIEW_LAYER_SOLAR), ("earth", VIEW_LAYER_EARTH),
                     ("orbit_again", VIEW_LAYER_ORBIT)):
        w.switch_layer(lv)
        pump(app, 6)
        r = page(w)
        r["unlocked"] = bool(w.layer_unlocked(lv))
        r["frame_sha256"] = img_sha(frame(w, w._view_stack.currentWidget()))
        sp[name] = r
    sp["detail_modules"] = sorted(m for m in sys.modules if m.startswith("game.renderer.detail_map"))
    sp["sim_hash"] = str(w.worker._core.state.compute_state_hash())
    rep["space_2035"] = sp
    w.close()
    pump(app)

    # (2) 1836 Tongyeong, switch OFF, globe max zoom
    w = window("scenario_1836.json", "GBR")
    g = w.globe
    g.look_at(34.838, 128.433, 0.6)
    for _ in range(40):
        g.camera.zoom_at(1.0, 0.0, 0.0, 1.3)
    pump(app)
    for _ in range(3):
        img = g.grabFramebuffer()
    rep["tongyeong_switch_off"] = {"distance": g.camera.distance, "frame_sha256": img_sha(img), **page(w),
                                   "detail_modules": sorted(m for m in sys.modules if m.startswith("game.renderer.detail_map"))}
    img.save(str(a.out / "regress_tongyeong_switch_off.png"))

    # (3) 1836 save before / after a detail round trip and the tab presses
    tmp = Path(tempfile.mkdtemp())
    core = w.worker._core
    s0 = save_simulation(core, tmp / "before.sav").read_bytes()
    h0 = core.state.compute_state_hash()
    os.environ["EARTHTOSPACE_DETAIL_MAP"] = "1"
    g.select_readonly(1019078490)
    w._on_readonly_state_selected(1019078490)
    pump(app)
    steps = {"jeolla": page(w)}
    steps["entered"] = bool(w.enter_detail_map())
    pump(app)
    if w._detail_view is not None and w._detail_view.gl is not None:
        w._detail_view.gl.grabFramebuffer()
    w.exit_detail_map()
    steps["back"] = page(w)
    w.switch_layer(VIEW_LAYER_EARTH)
    steps["earth"] = page(w)
    steps["direct_call_from_earth"] = bool(w.enter_detail_map("hist1836.JOS_JEOLLA"))
    if w._detail_view is not None:
        w.exit_detail_map()
    steps["after_direct_call"] = page(w)
    w.switch_layer(VIEW_LAYER_GLOBE)
    steps["globe"] = page(w)
    s1 = save_simulation(core, tmp / "after.sav").read_bytes()
    rep["save_1836"] = {"before_sha256": hashlib.sha256(s0).hexdigest(), "after_sha256": hashlib.sha256(s1).hexdigest(),
                        "bytes_equal": s0 == s1, "sim_hash_equal": h0 == core.state.compute_state_hash(),
                        "sim_hash": str(h0), "steps": steps}
    w.close()
    (a.out / "regress.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(rep, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
