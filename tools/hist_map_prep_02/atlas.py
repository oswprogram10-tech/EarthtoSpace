"""Embed geometry and facts as UTF-8 so file:// needs no server."""

import csv
import json
from collections import defaultdict
from pathlib import Path

from overlay import parts

HERE = Path(__file__).resolve().parent


def path(g, whole=False):
    def fmt(x, y):
        a = (x + 180) * 4096 / 360
        b = (90 - y) * 2048 / 180
        return f"{round(a)} {round(b)}" if whole else f"{a:.3f} {b:.3f}"

    return "".join(
        "M" + "L".join(fmt(x, y) for x, y in list(ring.coords)[:-1]) + "Z"
        for p in parts(g)
        for ring in [p.exterior, *p.interiors]
    )


def render(out, land, g, r, d, entities, ledger):
    shares = defaultdict(list)
    for row in d:
        shares[row["province_uid"]].append(row)
    for row in r:
        uid = row["province_uid"]
        row.update(svg=path(land[uid], True), shares=shares[uid], bbox=land[uid].bounds)
    data = {
        "stats": json.loads((out / "stats.json").read_text()),
        "places": list(
            csv.DictReader((out / "REVIEW_LOCATORS.csv").open(encoding="utf-8-sig"))
        ),
        "rows": r,
        "entities": {e["historical_entity_id"]: e for e in entities.values()},
        "borders": {k: path(v) for k, v in g.items()},
        "sources": {s["source_id"]: s for s in ledger},
    }
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    (out / "index.html").write_text(
        (HERE / "viewer.html").read_text(encoding="utf8").replace("/*DATA*/", text),
        encoding="utf8",
    )
