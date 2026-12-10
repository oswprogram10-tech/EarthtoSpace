"""Open the 3D globe in a real window and check that the image and the picking agree (M4-1, I03).

Run from the repository root:  .venv/Scripts/python tools/check_globe_viewport.py [out_dir]

For several camera positions the globe is drawn with encoded province ids; the image and the camera
snapshot come from the SAME paint (GlobeViewport.capture_frame). Every sampled pixel whose 3x3
neighbourhood is one province must decode to exactly the province that CPU picking finds with that
snapshot. A normal-mode frame is also grabbed (saved when out_dir is given).

Exit codes: 0 = GPU path active and every check passed,
            2 = no OpenGL 3.3 context on this machine (software map drawn instead; reason printed),
            1 = anything else.
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.geo.schema import load_geo  # noqa: E402
from game.renderer.globe.camera import ndc_of_pixel  # noqa: E402
from game.renderer.globe.gpu import decode_id_rgb  # noqa: E402
from game.renderer.globe.picking import pick  # noqa: E402
from game.renderer.globe.widget import GlobeViewport  # noqa: E402
from game.themes.loader import ThemeRegistry  # noqa: E402

VIEWS = (("europe_far", 48.0, 10.0, 2.2), ("pacific_dateline", 0.0, 180.0, 1.2), ("korea_close", 36.5, 127.5, 0.25),
         ("south_pole", -70.0, -40.0, 0.9))


def image_rgb(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format.Format_RGB888)
    w, h = img.width(), img.height()
    buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.bytesPerLine() * h).reshape(h, img.bytesPerLine())
    return buf[:, : w * 3].reshape(h, w, 3).copy()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    app = QApplication.instance() or QApplication(sys.argv[:1])
    geo, uid_map = load_geo(ROOT / "assets" / "maps" / "earth")
    w = GlobeViewport()
    w.set_style(ThemeRegistry().default_style())
    w.set_geo(geo, uid_map)
    w.resize(1100, 700)
    w.show()
    deadline = time.time() + 10.0
    while time.time() < deadline and not (w.frames_drawn > 0 or w.gpu_error):
        app.processEvents()
        time.sleep(0.05)
    status = w.renderer_status()
    print(f"platform={app.platformName()} status={status}")
    if not w.using_gpu:
        w.close()
        if str(w.gpu_error).startswith("초기화"):
            print(f"RESULT: no GPU context, software map used ({w.gpu_error})")
            return 2
        print("RESULT: FAILED (GPU path not active)")
        return 1

    ok = True
    for name, lat, lon, dist in VIEWS:
        w.look_at(lat, lon, dist)
        w.debug_id_mode = True
        img, rec = w.capture_frame()
        ids = decode_id_rgb(image_rgb(img))
        ih, iw = ids.shape
        aspect = rec.size[0] / rec.size[1]
        checked = agree = 0
        bad: list[tuple[int, int, int, int]] = []
        step = max(6, iw // 120)
        for py in range(3, ih - 3, step):
            for px in range(3, iw - 3, step):
                win = ids[py - 1: py + 2, px - 1: px + 2]
                if (win != win[1, 1]).any():
                    continue
                checked += 1
                cpu = pick(rec.snapshot, *ndc_of_pixel(px, py, iw, ih), aspect, w.dense_map)
                if cpu == ids[py, px]:
                    agree += 1
                elif len(bad) < 5:
                    bad.append((px, py, int(ids[py, px]), cpu))
        w.debug_id_mode = False
        img2, rec2 = w.capture_frame()
        rgb = image_rgb(img2)
        distinct = len(np.unique(rgb[ih // 4: 3 * ih // 4, iw // 4: 3 * iw // 4].reshape(-1, 3), axis=0))
        good = checked > 500 and agree == checked and distinct > 30 and rec2.gpu
        ok &= good
        print(f"{name}: serial={rec.serial} image={iw}x{ih} widget={rec.size} lod={rec.lod_level} checked={checked} "
              f"agree={agree} colours={distinct} frame_ms={w.last_frame_ms:.1f} {'OK' if good else 'FAIL'} {bad}")
        if out_dir is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            img2.save(str(out_dir / f"globe_{name}.png"))
    # theme switch in the real window: same camera, the add-on test theme must change the picture
    reg = ThemeRegistry()
    w.look_at(48.0, 10.0, 1.0)
    img_a, rec_a = w.capture_frame()
    style_b, reason = reg.resolve("test.survey")
    w.set_style(style_b)
    img_b, rec_b = w.capture_frame()
    a, b = image_rgb(img_a).astype(int), image_rgb(img_b).astype(int)
    changed = float((np.abs(a - b).sum(axis=2) > 30).mean())
    theme_ok = reason == "" and style_b.theme_id == "test.survey" and rec_b.serial > rec_a.serial and changed > 0.5
    ok &= theme_ok
    print(f"theme_switch: builtin.antique -> {style_b.theme_id} changed_pixels={changed:.2f} {'OK' if theme_ok else 'FAIL'} {reason}")
    if out_dir is not None:
        img_b.save(str(out_dir / "globe_theme_test_survey.png"))
    w.set_style(reg.default_style())
    # click path: a synthetic click at the centre selects the region under it (unbound map -> -1 region)
    d = w.pick_at(w.width() / 2, w.height() / 2)
    print(f"centre_pick_dense={d} province={geo.province_codes[d] if d >= 0 else '-'}")
    w.close()
    print("RESULT: GPU globe drawing and picking agree" if ok else "RESULT: FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
