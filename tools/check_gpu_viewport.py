"""Open the strategic viewport in a real window and report whether it drew with the GPU (D04).

Run from the repository root:  .venv/Scripts/python tools/check_gpu_viewport.py [screenshot.png]

Exit codes: 0 = ModernGL path active and nodes visible in the grabbed frame,
            2 = no OpenGL 3.3 context on this machine (software view drawn instead; reason printed),
            1 = anything else (GPU path failed while drawing, nothing drawn, ...).
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from game.core.engine import SimulationCore  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.renderer.viewport import SpaceViewportWidget  # noqa: E402


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    frame = build_state_diff(core, player_country_id=0).render_frame

    w = SpaceViewportWidget()
    w.resize(900, 640)
    w.set_frame_data(frame)
    w.show()
    deadline = time.time() + 10.0
    while time.time() < deadline:
        app.processEvents()
        if w.isVisible() and (w.using_moderngl and w.renderer_status()["frames_drawn"] > 0 or w.gpu_error):
            break
        time.sleep(0.05)
    # I03: image and node positions must come from the same paint. The old version read w._screen_nodes
    # and w.width() after processEvents(), so a later paint (window resized by the window manager, a
    # display-scale change) could move the nodes away from where the grabbed image drew them.
    img, record = w.capture_frame()
    status = w.renderer_status()
    print(f"platform={app.platformName()} status={status}")
    if len(sys.argv) > 1:
        img.save(sys.argv[1])
        print(f"screenshot={sys.argv[1]}")

    bg = (8, 14, 26)
    serial, (pw, ph), screen_nodes = record if record is not None else (0, (1, 1), ())
    nodes = [sn for sn in screen_nodes if sn.explored]
    lit = 0
    sx, sy = img.width() / max(1, pw), img.height() / max(1, ph)  # device pixels per logical pixel of that paint
    for sn in nodes:
        c = img.pixelColor(min(img.width() - 1, int(sn.px * sx)), min(img.height() - 1, int(sn.py * sy)))
        if max(abs(c.red() - bg[0]), abs(c.green() - bg[1]), abs(c.blue() - bg[2])) > 20:
            lit += 1
    print(f"paint_serial={serial} paint_size={pw}x{ph} image={img.width()}x{img.height()} explored_nodes={len(nodes)} visible_in_frame={lit}")
    w.close()

    if status["gpu"] and status["frames_drawn"] > 0 and nodes and lit == len(nodes):
        print("RESULT: GPU path active and drawing")
        return 0
    if not status["gpu"] and str(status["error"]).startswith("초기화"):
        print(f"RESULT: no GPU context, software view used ({status['error']})")
        return 2
    print("RESULT: FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
