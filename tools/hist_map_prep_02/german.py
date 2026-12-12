"""Georeference ziegelbrenner, Deutscher Bund.svg (CC BY-SA 3.0).
Review-only adaptation. Points below refer to the 1300 px wide rendering.
"""

import hashlib
import re
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import shapely as sh
from fontTools.pens.basePen import BasePen
from fontTools.svgLib.path import parse_path
from shapely.affinity import translate
from shapely.geometry import Polygon, box

HERE = Path(__file__).resolve().parent
SVG_SHA = "c5edf2918f9b5062365806e021dd27cf53f39619e49eff3d98fe52d9a30643ed"


class Pen(BasePen):
    def __init__(self):
        super().__init__(None)
        self.paths = []

    def _moveTo(self, p):
        self.paths.append([p])

    def _lineTo(self, p):
        self.paths[-1].append(p)

    def _curveToOne(self, a, b, c):
        start = np.array(self.paths[-1][-1])
        for t in [0.25, 0.5, 0.75, 1.0]:
            self._lineTo(
                (1 - t) ** 3 * start
                + 3 * t * (1 - t) ** 2 * np.array(a)
                + 3 * t * t * (1 - t) * np.array(b)
                + t**3 * np.array(c)
            )

    def _closePath(self):
        pass


def paths(svg):
    assert hashlib.sha256(svg.read_bytes()).hexdigest() == SVG_SHA
    root = ElementTree.parse(svg)
    for group in root.iter():
        for p in group:
            if not p.tag.endswith("}path"):
                continue
            pid = int(p.attrib["id"].removeprefix("path"))
            if pid > 2600 or not re.search("fill:#[0-9a-f]+", p.get("style", "")):
                continue
            offset = group.get("transform", "")
            if offset and not offset.startswith("translate"):
                continue
            dx, dy = map(float, offset[10:-1].split(",")) if offset else (0, 0)
            pen = Pen()
            parse_path(p.attrib["d"], pen)
            g = sh.GeometryCollection()
            for a in pen.paths:
                if len(a) < 3:
                    continue
                q = sh.make_valid(Polygon(a))
                g = sh.symmetric_difference(g, q)
            if g.area > 0:
                yield pid, translate(g, xoff=dx, yoff=dy)


def controls():
    return [
        (n, *map(float, nums))
        for n, *nums in [
            l.split() for l in (HERE / "controls.tsv").read_text().splitlines()
        ]
    ]


def design(x, y):
    x = (x - 650) / 650
    y = (y - 500) / 500
    return np.stack(
        [np.ones_like(x), x, y, x**2, x * y, y**2, x**3, x**2 * y, x * y**2, y**3],
        axis=-1,
    )


def fit():
    a = np.array([v[1:] for v in controls() if v[0] not in HOLD])
    return np.linalg.lstsq(design(*a[:, :2].T), a[:, 2:], rcond=None)[0].round(10)


HOLD = {
    "Berlin",
    "Trier",
    "Koblenz",
    "Mainz",
    "Speyer",
    "Bonn",
    "Stettin",
    "Munich",
    "Hannover",
    "Posen",
}


def georef(g):
    co = fit()
    return sh.transform(
        g, lambda a: design(a[:, 0] * 1300 / 720, (726.826 - a[:, 1]) * 1300 / 720) @ co
    )


# Colour fields in the original German-language legend, in source artist's
# order. Leave background frames and unresolved subdivisions unassigned.
SELECT = {
    "H118": [36, 92, 542, 950, 1206, 1330, 2138, 2194, 2202],
    "H137": [76, 84],
    "H027": [96],
    "H042": [104],
    "H046": [128],
    "H039": [300, 308],
    "H053": [314],
    "H061": [68, 318, 342, 1088],
    "HHOM": [326, 334],
    "H055": [350, 358, 366],
    "H044": [374],
    "H060": [378],
    "H092": [386, 1032, 1092, 1198, 2154],
    "H131": [60, 394, 402, 2262],
    "H030": [894],
    "H041": [1100, 1108],
    "H040": [526, 534, 1132, 1226, 2246, 2254],
    "HHAN": [1060, 2130, 2146, 2158, 2162, 2170, 2178, 2286],
    "H049": [1064, 1072, 1116, 1124, 1414],
    "HSLP": [1080],
    "H045": [1398, 1406],
    "H120": [136, 144, 152, 914, 1350, 1358, 1750],
    "H148": [160, 168],
    "H145": [176, 216, 1366],
    "HSME": [184, 192, 200, 208, 1016],
    "H048": [220, 228, 922, 1008, 1374, 1382, 1390],
    "HSSD": [236, 906, 930, 938, 1394],
    "H125": [244, 252, 284, 292],
    "HREG": [260, 272],
}


def clean(g):
    from overlay import parts

    return sh.union_all(list(parts(sh.make_valid(g))))


def layer(svg):
    from overlay import parts

    by_path = {n: k for k, ids in SELECT.items() for n in ids}
    # The rectangles in the background sit behind all coloured paths.
    order = [
        (int(p.get("id")[4:]))
        for p in ElementTree.parse(svg).iter()
        if p.tag.endswith("}path")
    ]
    paths_by_id = dict(paths(svg))
    assert set(by_path) <= paths_by_id.keys()
    frame = box(8.5, 8.5, 711.5, 718.326)
    assigned = {}
    cover = sh.GeometryCollection()
    for n in reversed(order):
        if n not in by_path and n not in [
            1558,
            1342,
            1302,
            1338,
            1140,
            902,
            1214,
            946,
            44,
        ]:
            continue
        q = clean(paths_by_id[n]).intersection(frame)
        if n in by_path:
            k = by_path[n]
            v = clean(q.difference(cover))
            assigned.setdefault(k, []).extend(parts(v))
        cover = cover.union(q)
    return {
        k: clean(georef(sh.segmentize(sh.union_all(p), 1.0)))
        for k, p in sorted(assigned.items())
    }
