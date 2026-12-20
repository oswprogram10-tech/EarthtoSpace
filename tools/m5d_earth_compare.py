"""M5-D comparison cameras for the Earth globe: coastline close-ups and zoom transitions.

    .venv/Scripts/python -m tools.m5d_earth_compare capture --out OUT_DIR [--scenarios 1836,1957,2035]
    .venv/Scripts/python -m tools.m5d_earth_compare compare BASELINE_DIR CANDIDATE_DIR

Read-only. ``capture`` opens the real game window offscreen for each scenario (so the globe holds exactly
the layer, colours, state lines, read-only states, display table and 1836 coast masks the game shows),
copies that globe's data into a standalone OpenGL 3.3 context and draws a fixed camera list with the
unchanged GlobeRenderer. No game, save, simulation or renderer code is changed; Qt labels are not drawn.

Per camera it writes the visible frame (PNG), the GPU id frame (mode 1, NPZ) and in ``metrics.json``:

* ``holes_px``           pixels where the CPU ray hits the globe but the frame drew no province (cracks)
* ``id_mismatch_px``     GPU id != CPU id, outside the float32 margin of picking.cpu_id_frame
* ``float32_margin_px``  GPU id != CPU id inside that margin (not a defect: see picking.FLOAT32_*)
* ``coast_edge_symdiff`` coast pixels (land/water change between 4-neighbours) of the GPU id frame that the
                         CPU id frame does not have, and the reverse, away from float32-margin pixels
                         (those next to the margin are counted apart in ``coast_edge_float32_px``)
* ``polar_*``            the same counts restricted to |lat| >= 80 (reported apart, never a visual verdict)
* ``picks``              a 3x3 grid of GPU picks (pick_pixel) with base uid, game region, read-only state,
                         bound state and display entity: what a click there selects

Zoom sequences add, at every globe LOD threshold (enter and leave), a pair of cameras one float step apart:
``pop_id_px`` counts id pixels that change across the pair (geometry popping; the sphere gives 0) and
``pop_rgb_px`` counts visible pixels that change (the LOD's own state/province lines).
``--extra-threshold D`` adds such a pair at any distance D (for a terrain on/off switch distance).

``compare`` matches two capture directories camera by camera (id frames and visible frames pixel by pixel,
picks, metrics) and writes ``compare.json`` plus a diff PNG for every camera that changed: red where another
province is drawn (and picked), magenta where only the colour changed (lines, shading, coast drawing).

Neither command certifies displaced terrain: with only the sphere on main, the terrain columns of the
report stay "not measured" until a reviewed terrain source is captured with the same cameras.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASE_MAIN = "2c04037b7296a951dacea9d02a65afc5abd0fe1d"
SIZE = (800, 500)
SCENARIOS = {1836: "scenario_1836.json", 1957: "scenario_1957.json", 2035: "scenario_2035.json"}
POLAR_LAT = 80.0


@dataclass(frozen=True)
class Cam:
    name: str
    lat: float
    lon: float
    distance: float
    why: str


# Fixed coastline close-ups (lat, lon in degrees, distance in globe radii above the surface; DIST_MIN 0.12).
COAST_CAMERAS = (
    Cam("gibraltar", 36.0, -5.6, 0.12, "narrow strait"),
    Cam("bosporus", 41.1, 29.0, 0.12, "narrow strait, two continents"),
    Cam("oresund", 55.8, 12.7, 0.12, "strait between islands"),
    Cam("kerch", 45.3, 36.5, 0.12, "strait, lagoon coast"),
    Cam("kanmon", 33.95, 130.95, 0.12, "narrow strait between islands"),
    Cam("norway_fjords", 61.0, 5.5, 0.18, "fjord coast"),
    Cam("aegean", 38.0, 25.0, 0.35, "many small islands"),
    Cam("lombok", -8.5, 116.0, 0.18, "island chain"),
    Cam("chile_fjords", -50.0, -75.0, 0.18, "southern fjords"),
    Cam("bering_strait", 65.8, -168.9, 0.18, "strait next to the antimeridian"),
    Cam("chukotka_antimeridian", 66.0, 180.0, 0.18, "coast across the antimeridian (id map wrap)"),
    Cam("fiji_antimeridian", -17.0, 179.9, 0.18, "islands across the antimeridian"),
    Cam("arctic_archipelago", 74.5, -95.0, 0.35, "high-latitude coast"),
    Cam("svalbard", 78.5, 16.0, 0.35, "near the polar band"),
    Cam("antarctic_peninsula", -64.0, -60.0, 0.35, "southern high-latitude coast"),
)

ZOOM_ANCHORS = (
    Cam("zoom_gibraltar", 36.0, -5.6, 0.0, "zoom on a strait"),
    Cam("zoom_chukotka_antimeridian", 66.0, 180.0, 0.0, "zoom across the antimeridian"),
    Cam("zoom_norway", 61.0, 5.5, 0.0, "zoom on a fjord coast"),
)


def sha(a: np.ndarray | bytes) -> str:
    return hashlib.sha256(a if isinstance(a, bytes) else np.ascontiguousarray(a).tobytes()).hexdigest()


def threshold_pairs(extra: tuple[float, ...] = ()) -> list[tuple[str, float, float, int]]:
    """(label, d, d', start level) with d' one float step closer to the surface, at every LOD enter and
    leave distance (+ extra). The start level is the LodTracker's level before the step, so the leave
    pairs follow the hysteresis the game applies when zooming out."""
    from game.themes.style import DEFAULT_STYLE

    rules = DEFAULT_STYLE.lod
    out = []
    for k, enter in enumerate(rules.enter):
        out.append((f"lod{k}->{k + 1}_enter", enter, math.nextafter(enter, 0.0), k))
        leave = enter * (1.0 + rules.hysteresis)
        out.append((f"lod{k + 1}->{k}_leave", math.nextafter(leave, math.inf), leave, k + 1))
    out += [(f"extra_{d:g}", d, math.nextafter(d, 0.0), -1) for d in extra]
    return out


def level_after(start: int, distance: float) -> int:
    """LodTracker level at ``distance`` when the previous frame was at level ``start`` (-1: no memory)."""
    from game.renderer.globe.lod import LodTracker
    from game.themes.style import DEFAULT_STYLE

    t = LodTracker(DEFAULT_STYLE.lod)
    if start < 0:
        return t.level_without_memory(distance)
    t.level = start
    return t.update(distance)


def zoom_distances() -> list[float]:
    from game.renderer.globe.camera import DIST_MAX, DIST_MIN

    n = 10
    return [DIST_MAX * (DIST_MIN / DIST_MAX) ** (i / (n - 1)) for i in range(n)]


def coast_edges(ids: np.ndarray, water: np.ndarray) -> np.ndarray:
    """Pixels whose 4-neighbour has the other land/water class (off-globe pixels are neither)."""
    on = ids >= 0
    wet = np.where(on, water[np.clip(ids, 0, None)], False)
    edge = np.zeros(ids.shape, dtype=bool)
    for a, b in (((slice(None), slice(1, None)), (slice(None), slice(None, -1))),
                 ((slice(1, None), slice(None)), (slice(None, -1), slice(None)))):
        both = on[a] & on[b]
        diff = both & (wet[a] != wet[b])
        edge[a] |= diff
        edge[b] |= diff
    return edge


def pixel_lat(snap, size) -> np.ndarray:
    """Latitude of each pixel's sphere hit (NaN off the globe), float64 like the CPU pick."""
    from game.renderer.globe.camera import basis, eye_position

    w, h = size
    r, u, f = basis(snap)
    t = math.tan(math.radians(snap.fov_deg) * 0.5)
    nx, ny = np.meshgrid(2.0 * (np.arange(w) + 0.5) / w - 1.0, 1.0 - 2.0 * (np.arange(h) + 0.5) / h)
    d = f + r * (nx * t * (w / h))[..., None] + u * (ny * t)[..., None]
    d /= np.linalg.norm(d, axis=-1, keepdims=True)
    o = eye_position(snap)
    q = o - (d @ o)[..., None] * d
    disc = 1.0 - np.einsum("ijk,ijk->ij", q, q)
    p = q - np.sqrt(np.maximum(disc, 0.0))[..., None] * d
    lat = np.degrees(np.arcsin(np.clip(p[..., 1] / np.linalg.norm(p, axis=-1), -1, 1)))
    return np.where(disc >= 0.0, lat, np.nan)


class Scene:
    """The globe data of one scenario as the game shows it, drawn in a standalone GL context."""

    def __init__(self, year: int, ctx) -> None:
        from PySide6.QtWidgets import QApplication

        from game.renderer.globe.gpu import GlobeRenderer
        from game.ui import main_window as mw

        QApplication.instance() or QApplication([])
        self.year = year
        self.win = mw.MainWindow(str(ROOT / "data" / SCENARIOS[year]), player_country_id=0, start_worker=False)
        self.win.switch_layer(mw.VIEW_LAYER_GLOBE)
        g = self.win.globe
        if g is None or g.geo is None:
            raise RuntimeError(f"{year}: globe unavailable: {self.win.globe_error}")
        self.g = g
        self.dense = np.ascontiguousarray(g.dense_map, dtype=np.int32)
        self.water = np.asarray(g.geo.province_kind) != 0
        self.ctx = ctx
        self.r = GlobeRenderer(ctx)
        self.r.set_geo(g.geo, self.dense)
        self.r.set_coast_masks(g.coast_mask_textures())
        self.r.set_province_state(*g._province_arrays())
        self.r.set_paper(g.style.paper_texture)
        self.fbo = ctx.simple_framebuffer(SIZE, components=4)
        self.pri = g._frame_arrays()[0]
        self.info = {"variant": g.geo_variant, "provinces": int(g.geo.n_provinces), "id_map": list(self.dense.shape),
                     "id_map_sha256": sha(self.dense), "coast_masks": 0 if g.holds is None else len(g.holds.coast_masks),
                     "readonly_states": 0 if g.readonly is None else len(g.readonly.states),
                     "display_entities": 0 if g.world_display is None else len(g.world_display.entities),
                     "bound_states": 0 if g.bindings is None else len(g.bindings.states),
                     "style": getattr(g.style, "name", ""), "gl_renderer": ctx.info.get("GL_RENDERER", "")}

    def close(self) -> None:
        self.fbo.release()
        self.r.release()
        self.win.close()

    def draw(self, snap, level: int, mode: int) -> np.ndarray:
        self.r.render(self.fbo, (0, 0, *SIZE), snap, self.g.style, level, mode=mode)
        self.ctx.finish()
        return np.frombuffer(self.fbo.read(components=3), dtype=np.uint8).reshape(SIZE[1], SIZE[0], 3)[::-1].copy()

    def select(self, snap, px: int, py: int) -> dict:
        """What a click at device pixel (px, py) selects, from the GPU pick of that frame."""
        from game.renderer.globe.picking import region_of_dense

        g = self.g
        d = self.r.pick_pixel(snap, SIZE, px, py)
        ro = g.readonly_state_at(d)
        bs = g.bound_state_at(d)
        de = g.display_entity_at(d)
        return {"px": [px, py], "dense": d, "base_uid": g.base_uid_of_dense(d), "region": region_of_dense(d, self.pri),
                "readonly_uid": None if ro is None else int(ro.region_uid),
                "bound_uid": None if bs is None else int(getattr(bs, "region_uid", -1)),
                "display": None if de is None else de.name}

    def measure(self, cam_name: str, snap, level: int, out: Path) -> dict:
        from PIL import Image

        from game.renderer.globe.gpu import MODE_ID, MODE_NORMAL, decode_id_rgb
        from game.renderer.globe.picking import cpu_id_frame

        rgb = self.draw(snap, level, MODE_NORMAL)
        gid = decode_id_rgb(self.draw(snap, level, MODE_ID))
        cid, unsure = cpu_id_frame(snap, SIZE, self.dense)
        lat = pixel_lat(snap, SIZE)
        polar = np.abs(np.nan_to_num(lat)) >= POLAR_LAT
        differ = gid != cid
        holes = (gid < 0) & (cid >= 0) & ~unsure
        bad = differ & ~unsure
        ge, ce = coast_edges(gid, self.water), coast_edges(cid, self.water)
        near_unsure = unsure.copy()  # an edge next to a float32-margin pixel may move with it
        near_unsure[1:, :] |= unsure[:-1, :]
        near_unsure[:-1, :] |= unsure[1:, :]
        near_unsure[:, 1:] |= unsure[:, :-1]
        near_unsure[:, :-1] |= unsure[:, 1:]
        edge_bad = (ge != ce) & ~near_unsure
        Image.fromarray(rgb).save(out / f"{cam_name}.png", optimize=True)
        np.savez_compressed(out / f"{cam_name}_id.npz", ids=gid.astype(np.int32))
        w, h = SIZE
        picks = [self.select(snap, int(w * (i + 0.5) / 3), int(h * (j + 0.5) / 3)) for j in range(3) for i in range(3)]
        return {
            "camera": {"yaw": snap.yaw_deg, "pitch": snap.pitch_deg, "distance": snap.distance, "fov": snap.fov_deg},
            "lod_level": level, "rgb_sha256": sha(rgb), "id_sha256": sha(gid.astype(np.int32)),
            "globe_px": int(np.count_nonzero(cid >= 0)),
            "holes_px": int(np.count_nonzero(holes & ~polar)), "polar_holes_px": int(np.count_nonzero(holes & polar)),
            "id_mismatch_px": int(np.count_nonzero(bad & ~polar)), "polar_id_mismatch_px": int(np.count_nonzero(bad & polar)),
            "float32_margin_px": int(np.count_nonzero(differ & unsure)),
            "coast_px": int(np.count_nonzero(ge)),
            "coast_edge_symdiff": int(np.count_nonzero(edge_bad & ~polar)),
            "polar_coast_edge_symdiff": int(np.count_nonzero(edge_bad & polar)),
            "coast_edge_float32_px": int(np.count_nonzero((ge != ce) & near_unsure)),
            "picks": picks,
            "picks_match_frame": all(p["dense"] == int(gid[p["px"][1], p["px"][0]]) for p in picks),
        }


def mask_edge_steps(g) -> dict:
    """1836 coast masks (display only): sub-cells on a masked cell's border whose drawn land/sea differs from
    the unmasked neighbour cell beyond that border, i.e. where the drawn coastline meets a cell edge."""
    from game.geo.holds_overlay import MASK_N

    if g.holds is None or not g.holds.coast_masks:
        return {"masked_cells": 0}
    dense = g._geo_dense_map
    water = np.asarray(g.geo.province_kind) != 0
    h, w = dense.shape
    masked = {(r, c): rows for r, c, rows in g.holds.coast_masks}
    steps, borders, cells = 0, 0, []
    for (r, c), rows in sorted(masked.items()):
        bits = np.array([[(int(rows[y]) >> x) & 1 for x in range(MASK_N)] for y in range(MASK_N)], dtype=bool)
        here = 0
        for dr, dc, edge in ((-1, 0, bits[0]), (1, 0, bits[-1]), (0, -1, bits[:, 0]), (0, 1, bits[:, -1])):
            rr, cc = r + dr, (c + dc) % w
            if not 0 <= rr < h or (rr, cc) in masked:
                continue  # a masked neighbour is compared from its own side by the same table
            land_n = not water[dense[rr, cc]] if dense[rr, cc] >= 0 else False
            n = int(np.count_nonzero(edge != land_n))
            here += n
            borders += 1
        steps += here
        if here:
            cells.append([int(r), int(c), here])
    return {"masked_cells": len(masked), "compared_borders": borders, "border_subcells_changing_class": steps,
            "cells": cells}


def capture(args) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import moderngl

    from game.geo.schema import latlon_of_pixel
    from game.renderer.globe.camera import CameraSnapshot, wrap_deg
    from game.renderer.globe.gpu import MODE_ID, MODE_NORMAL
    from game.renderer.globe.lod import LodTracker
    from game.themes.style import DEFAULT_STYLE

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception:  # noqa: BLE001 - Windows/macOS: the platform's own standalone context
        ctx = moderngl.create_standalone_context(require=330)
    years = [int(y) for y in args.scenarios.split(",")]
    extra = tuple(float(x) for x in args.extra_threshold)
    report = {"tool": "tools/m5d_earth_compare.py", "base_main": BASE_MAIN, "size": list(SIZE), "scenarios": {}}
    for year in years:
        sc = Scene(year, ctx)
        d = out / str(year)
        d.mkdir(exist_ok=True)
        rec = {"scene": sc.info, "coast": {}, "zoom": {}, "mask_edges": mask_edge_steps(sc.g)}
        cams = list(COAST_CAMERAS)
        if sc.g.holds is not None and sc.g.holds.coast_masks:  # 1836: close-ups on a few masked cells
            ms = sorted((r, c) for r, c, _ in sc.g.holds.coast_masks)
            h_, w_ = sc.dense.shape
            for k in sorted({0, len(ms) // 3, 2 * len(ms) // 3, len(ms) - 1}):
                r, c = ms[k]
                la, lo = latlon_of_pixel(np.array([c]), np.array([r]), w_, h_)
                cams.append(Cam(f"mask_{r}_{c}", float(la[0]), float(lo[0]), 0.12, "1836 coast-mask cell"))
        for cam in cams:
            snap = CameraSnapshot(wrap_deg(cam.lon), cam.lat, cam.distance)
            level = LodTracker(DEFAULT_STYLE.lod).update(snap.distance)
            rec["coast"][cam.name] = {"why": cam.why, **sc.measure(cam.name, snap, level, d)}
        for anchor in ZOOM_ANCHORS:
            tracker = LodTracker(DEFAULT_STYLE.lod)
            seq = []
            dists = zoom_distances()
            for i, dist in enumerate(dists + dists[::-1][1:]):  # zoom in, then back out (hysteresis)
                snap = CameraSnapshot(wrap_deg(anchor.lon), anchor.lat, dist)
                level = tracker.update(dist)
                m = sc.measure(f"{anchor.name}_{i:02d}", snap, level, d)
                seq.append({"step": i, "distance": dist, "lod_level": level, "id_sha256": m["id_sha256"],
                            "holes_px": m["holes_px"], "id_mismatch_px": m["id_mismatch_px"],
                            "coast_edge_symdiff": m["coast_edge_symdiff"], "centre_pick": m["picks"][4]})
            pops = []
            for label, a, b, start in threshold_pairs(extra):
                sa, sb = (CameraSnapshot(wrap_deg(anchor.lon), anchor.lat, x) for x in (a, b))
                la, lb = level_after(start, a), level_after(start, b)
                ida, idb = sc.draw(sa, la, MODE_ID), sc.draw(sb, lb, MODE_ID)
                ra, rb = sc.draw(sa, la, MODE_NORMAL), sc.draw(sb, lb, MODE_NORMAL)
                pops.append({"threshold": label, "d": a, "d_next": b, "levels": [la, lb],
                             "pop_id_px": int(np.count_nonzero(np.any(ida != idb, axis=-1))),
                             "pop_rgb_px": int(np.count_nonzero(np.any(ra != rb, axis=-1)))})
            rec["zoom"][anchor.name] = {"why": anchor.why, "sequence": seq, "thresholds": pops}
        report["scenarios"][str(year)] = rec
        contact_sheet(d, [c.name for c in cams], out / f"coast_{year}.png", f"{year} coast close-ups")
        contact_sheet(d, [f"{ZOOM_ANCHORS[0].name}_{i:02d}" for i in range(10)], out / f"zoom_{year}.png",
                      f"{year} zoom-in Gibraltar")
        sc.close()
    report["terrain"] = "not measured: no reviewed terrain source on this branch (sphere only)"
    (out / "metrics.json").write_text(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary(report), indent=1, ensure_ascii=False))
    return 0


def summary(report: dict) -> dict:
    s = {}
    for year, rec in report["scenarios"].items():
        cams = rec["coast"].values()
        seq = [x for z in rec["zoom"].values() for x in z["sequence"]]
        pops = [p for z in rec["zoom"].values() for p in z["thresholds"]]
        s[year] = {"variant": rec["scene"]["variant"], "coast_cameras": len(rec["coast"]),
                   "holes_px": sum(c["holes_px"] for c in cams) + sum(x["holes_px"] for x in seq),
                   "id_mismatch_px": sum(c["id_mismatch_px"] for c in cams) + sum(x["id_mismatch_px"] for x in seq),
                   "coast_edge_symdiff": sum(c["coast_edge_symdiff"] for c in cams) + sum(x["coast_edge_symdiff"] for x in seq),
                   "float32_margin_px": sum(c["float32_margin_px"] for c in cams),
                   "polar_id_mismatch_px": sum(c["polar_id_mismatch_px"] for c in cams),
                   "picks_match_frame": all(c["picks_match_frame"] for c in cams),
                   "max_pop_id_px": max((p["pop_id_px"] for p in pops), default=0),
                   "max_pop_rgb_px": max((p["pop_rgb_px"] for p in pops), default=0),
                   "mask_edges": {k: v for k, v in rec["mask_edges"].items() if k != "cells"}}
    return s


def contact_sheet(folder: Path, names: list[str], dest: Path, title: str, cols: int = 4) -> None:
    from PIL import Image, ImageDraw

    tw, th = SIZE[0] // 2, SIZE[1] // 2
    rows = math.ceil(len(names) / cols)
    sheet = Image.new("RGB", (cols * tw, rows * th + 24), (20, 20, 24))
    draw = ImageDraw.Draw(sheet)
    draw.text((6, 5), title, fill=(235, 235, 235))
    for k, n in enumerate(names):
        with Image.open(folder / f"{n}.png") as im:
            tile = im.convert("RGB").resize((tw, th), Image.Resampling.LANCZOS)
        x, y = (k % cols) * tw, 24 + (k // cols) * th
        sheet.paste(tile, (x, y))
        draw.rectangle((x, y, x + 8 + 7 * len(n), y + 16), fill=(0, 0, 0))
        draw.text((x + 4, y + 2), n, fill=(255, 230, 120))
    sheet.save(dest, optimize=True)


def compare(args) -> int:
    """Camera-by-camera differences between two capture directories (baseline first)."""
    from PIL import Image

    a_dir, b_dir = Path(args.baseline), Path(args.candidate)
    a = json.loads((a_dir / "metrics.json").read_text(encoding="utf-8"))
    b = json.loads((b_dir / "metrics.json").read_text(encoding="utf-8"))
    out = {"baseline": str(a_dir), "candidate": str(b_dir), "scenarios": {}}
    for year, ra in a["scenarios"].items():
        rb = b["scenarios"].get(year)
        if rb is None:
            out["scenarios"][year] = "missing in candidate"
            continue
        res = {"scene_changed": {k: [ra["scene"][k], rb["scene"].get(k)] for k in ra["scene"]
                                 if k != "gl_renderer" and ra["scene"][k] != rb["scene"].get(k)}, "cameras": {}}
        names = list(ra["coast"]) + [f"{z}_{s['step']:02d}" for z, v in ra["zoom"].items() for s in v["sequence"]]
        for n in names:
            fa, fb = a_dir / year / f"{n}_id.npz", b_dir / year / f"{n}_id.npz"
            if not fb.is_file():
                res["cameras"][n] = "missing in candidate"
                continue
            ia, ib = np.load(fa)["ids"], np.load(fb)["ids"]
            changed = ia != ib
            with Image.open(a_dir / year / f"{n}.png") as im_a, Image.open(b_dir / year / f"{n}.png") as im_b:
                pa, pb = np.asarray(im_a.convert("RGB")), np.asarray(im_b.convert("RGB"))
            recolored = np.any(pa != pb, axis=-1) & ~changed
            row = {"id_px_changed": int(np.count_nonzero(changed)), "rgb_only_px_changed": int(np.count_nonzero(recolored))}
            ca, cb = ra["coast"].get(n), rb["coast"].get(n)
            if ca and cb:
                row["picks_changed"] = [p for p, q in zip(ca["picks"], cb["picks"], strict=True) if p != q]
                for k in ("holes_px", "id_mismatch_px", "coast_edge_symdiff", "polar_id_mismatch_px"):
                    if ca[k] != cb[k]:
                        row[k] = [ca[k], cb[k]]
            if row["id_px_changed"] or row["rgb_only_px_changed"]:
                vis = pb.copy()
                vis[recolored] = (255, 0, 255)  # same province, other colour (lines, shading, coast drawing)
                vis[changed] = (255, 0, 0)  # another province drawn and picked there
                Image.fromarray(vis).save(b_dir / year / f"{n}_diff.png", optimize=True)
            res["cameras"][n] = row
        out["scenarios"][year] = res
    (b_dir / "compare.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    def count(key: str) -> dict:
        return {y: sum(1 for v in r["cameras"].values() if isinstance(v, dict) and v[key])
                for y, r in out["scenarios"].items() if isinstance(r, dict)}

    print(json.dumps({"cameras_with_changed_ids": count("id_px_changed"),
                      "cameras_with_changed_colours_only": count("rgb_only_px_changed")}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture")
    c.add_argument("--out", required=True)
    c.add_argument("--scenarios", default="1836,1957,2035")
    c.add_argument("--extra-threshold", action="append", default=[], help="another switch distance to test")
    k = sub.add_parser("compare")
    k.add_argument("baseline")
    k.add_argument("candidate")
    a = ap.parse_args(argv)
    return capture(a) if a.cmd == "capture" else compare(a)


if __name__ == "__main__":
    raise SystemExit(main())
