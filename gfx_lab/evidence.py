"""Measure scene, synchronized GL completion, readback and HUD. No simulation ticks."""

import argparse
import csv
from pathlib import Path

from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from .hud import Overlay as Overlay
from .orbits import OVERVIEW

SCENES = {
    "globe": {},
    "continent": dict(distance=0.85, labels=False),
    "markers": dict(distance=0.67, pitch=46, yaw=14),
    "province": dict(distance=0.17, pitch=37.56, yaw=126.98, light=102),
    "dem": dict(distance=0.068, pitch=27.6, yaw=85.6, light=64, clouds=False),
    "lunar": dict(distance=45.0),
    "solar": dict(distance=OVERVIEW),
    "stress": dict(distance=OVERVIEW, stress=True),
    "themes": {},
    "zoom": {},
}


def frame(scene, hud, v, size):
    target = scene.render(v, size)
    scene.ctx.finish()
    pixels = target.read(components=4)
    im = QImage(pixels, *size, QImage.Format.Format_RGBA8888).mirrored(False, True)
    with QPainter(im) as p:
        hud.draw(p, v)
    return im


def write(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as stream:
        csvout = csv.DictWriter(stream, fieldnames=list(rows[0]))
        csvout.writeheader()
        csvout.writerows(rows)


if __name__ == "__main__":
    from .gallery import run as gallery
    from .experiment import run as measure

    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--frames", type=int, default=48)
    parser.add_argument("--screens", action="store_true")
    parser.add_argument("--video", action="store_true")
    args = parser.parse_args()
    app = QApplication([])
    if args.screens or args.video:
        gallery(args.out, args.video)
    else:
        measure(args.out, False, args.frames, 2000)
