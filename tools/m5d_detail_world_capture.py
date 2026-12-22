"""M5-D detail map, world regions: drive the real game window in one scenario year and record what happens.

    QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5d_detail_world_capture.py --year 1836 --out OUT
    .venv\\Scripts\\python tools/m5d_detail_world_capture.py --year 1836 --out OUT          (Windows; also 1957 and 2035)

For every region of tools/m5d_detail/regions_world.json: click its place on the globe, check that the button is
shown exactly when the registry allows a scene for that state and year, enter with the button, capture the page
wide / mid / near (near and far model counts), go back, and zoom the globe in fully before and after (nothing of
the detail map may be created, loaded or drawn there). Counter-examples: the switch OFF; another year's state
code; a scene with a model the registry does not allow; an empty model kit. Exit code 0 only if every check
holds. Reads local files only; changes no game data, save or setting.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.m5d_detail_capture import click, detail_modules, globe_zoom_frames, pump, save  # noqa: E402

SCENARIO = {1836: "scenario_1836.json", 1957: "scenario_1957.json", 2035: "scenario_2035.json"}
PLAYER = {1836: "GBR", 1957: "", 2035: ""}
VIEWS = {"wide": {"distance": 950.0, "pitch_deg": 22.0}, "mid": {"distance": 430.0, "pitch_deg": 34.0},
         "near": {"distance": 90.0, "pitch_deg": 20.0}}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--year", type=int, choices=sorted(SCENARIO), required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    os.environ.pop("EARTHTOSPACE_DETAIL_MAP", None)

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    path = ROOT / "data" / SCENARIO[a.year]
    codes = [c["code"] for c in json.loads(path.read_text(encoding="utf-8"))["countries"]]
    w = MainWindow(str(path), player_country_id=codes.index(PLAYER[a.year]) if PLAYER[a.year] else 0, start_worker=False)
    w.resize(1460, 900)
    w.show()
    pump(app, 5)
    if w._view_stack.currentWidget() is not w.globe:
        click(w._btn_layer_globe)
        pump(app, 3)
    g = w.globe
    h0 = w.worker._core.state.compute_state_hash()  # the worker is not started: the state cannot move by itself
    checks: dict[str, bool] = {}
    rep: dict = {"year": a.year, "renderer": g.renderer_status()["renderer"], "platform": sys.platform, "regions": {}}

    def click_at(lat, lon) -> dict:
        g.look_at(lat, lon, 0.35)
        pump(app)
        g.grabFramebuffer()
        click(g)
        pump(app, 2)
        return {"code": w._selected_detail_code(), "button": not w._btn_detail_map.isHidden()}

    # (plain JSON: the builder module would import detail-map modules and spoil the switch-off check)
    regions = json.loads((ROOT / "tools" / "m5d_detail" / "regions_world.json").read_text(encoding="utf-8"))["regions"]
    checks["off_no_detail_map_enabled"] = not w.detail_map_enabled()
    for r in regions:
        checks[f"off_no_button_{r['id']}"] = not click_at(r["lat"], r["lon"])["button"]
    checks["off_no_detail_module"] = detail_modules() == []

    os.environ["EARTHTOSPACE_DETAIL_MAP"] = "1"
    from game.renderer.detail_map import kit_dir, scene_ids_for, scenes_dir
    from game.renderer.detail_map import scene as scene_mod
    from game.renderer.detail_map.selection import select, state_uid

    rep["scenes"] = scene_ids_for(a.year)
    for r in regions:
        sid, code = r["id"], r["states"][str(a.year)]
        sel = select(a.year, code, r["koppen"])
        expect = bool(sel.dwellings) if r["kind"] == "settlement" else bool(sel.nature)
        got = click_at(r["lat"], r["lon"])
        rec: dict = {"state": code, "expected_scene": expect, "clicked": got}
        rep["regions"][sid] = rec
        checks[f"{sid}_button_matches_registry"] = got["button"] == expect
        if not expect:
            # the reason must come from the registry, and even a direct call opens nothing
            rec["reason"] = sel.reason
            checks[f"{sid}_direct_call_refused"] = not w.enter_detail_map(code) and w._detail_view is None
            continue
        checks[f"{sid}_selected_code"] = got["code"] == code
        c0 = dict(scene_mod.COUNTERS)
        rec["globe_before"] = globe_zoom_frames(app, w, r["lat"], r["lon"])
        checks[f"{sid}_globe_zoom_adds_nothing_before"] = dict(scene_mod.COUNTERS) == c0
        save(g.grabFramebuffer(), a.out / f"{a.year}_{sid}_globe_max_zoom.jpg")
        click(w._btn_detail_map)
        pump(app, 3)
        view = w._detail_view
        ok = view is not None and view.gl is not None
        checks[f"{sid}_entered"] = ok
        if not ok:
            rec["error"] = w.detail_map_error
            continue
        gl, sc = view.gl, view.scene
        select_uid = w.region_inspector.readonly_state_uid  # what the player selected on this year's map
        uid = state_uid(a.year, code)
        rec["identity"] = {"state": sc.state, "region_uid": sc.region_uid, "selected_uid": select_uid, "registry_uid": uid}
        checks[f"{sid}_scene_is_the_selected_state_of_this_year"] = (
            (sc.state, sc.region_uid) == (code, uid) == (sc.raw["state"], sc.raw["region_uid"]) and select_uid == uid)
        gl.grabFramebuffer()
        hs = sc.raw["houses"]
        x0, y0 = sc.anchor
        target = min(((h["x"], h["y"]) for h in hs), key=lambda p: (p[0] - x0) ** 2 + (p[1] - y0) ** 2, default=None)
        if target is None:  # a natural scene: the tree or shrub nearest the middle
            big = [n for n in sc.raw["nature"] if "tree" in n["e"] or "shrub" in n["e"]]
            target = min(((n["x"], n["y"]) for n in big), key=lambda p: (p[0] - x0) ** 2 + (p[1] - y0) ** 2)
        caps = {}
        for name, p in VIEWS.items():
            cam = gl.camera
            cam.tx, cam.tz = target if name == "near" else (x0, y0)
            cam.ty = sc.height_at(cam.tx, cam.tz)
            cam.distance, cam.pitch_deg, cam.yaw_deg = p["distance"], p["pitch_deg"], 200.0
            img = gl.grabFramebuffer()
            caps[name] = dict(gl.last_stats)
            save(img, a.out / f"{a.year}_{sid}_{name}.jpg")
        save(w.grab(), a.out / f"{a.year}_{sid}_window.jpg")
        rec.update(captures=caps, gl_error=gl.error, counts=sc.counts(), note=view.lbl_assets.toolTip())
        checks[f"{sid}_no_gl_error"] = not gl.error
        checks[f"{sid}_houses_only_if_registered"] = {h["model"] for h in hs} <= set(sel.dwellings)
        click(view.btn_back)
        pump(app, 3)
        checks[f"{sid}_back_on_globe"] = w._view_stack.currentWidget() is g and w._detail_view is None
        c1 = dict(scene_mod.COUNTERS)
        globe_zoom_frames(app, w, r["lat"], r["lon"])
        checks[f"{sid}_globe_zoom_adds_nothing_after"] = dict(scene_mod.COUNTERS) == c1
        checks[f"{sid}_gpu_released"] = c1["renderers_released"] == c1["renderers_created"]

    # counter-examples: other years' codes; a forbidden model; an empty kit
    wrong = [c for r in regions for y, c in r["states"].items() if int(y) != a.year and c not in rep["scenes"]]
    if a.year != 1836:
        wrong.append("hist1836.JOS_JEOLLA")  # a pilot (built before the registry): 1836 only
    checks["other_years_codes_refused"] = not any(w.detail_map_scene_for(c) or w.enter_detail_map(c) for c in wrong)
    nat = next(r for r in regions if r["kind"] == "natural")
    code, sid = nat["states"][str(a.year)], nat["id"]
    raw = json.loads((scenes_dir() / f"{sid}.json").read_text(encoding="utf-8"))
    raw["houses"] = [{"id": "h000", "model": "house_tile", "x": 600.0, "y": 600.0, "z": 0.0, "yaw_deg": 0.0, "scale": 1.0}]
    with tempfile.TemporaryDirectory(prefix="m5d_neg_") as td:
        d = Path(td)
        (d / f"{sid}.json").write_text(json.dumps(raw), encoding="utf-8")
        try:
            scene_mod.load_scene_for(d, kit_dir(), sid, a.year, code)
            rep["forbidden_model"] = ""
        except scene_mod.SceneUnavailable as exc:
            rep["forbidden_model"] = str(exc)
        checks["forbidden_model_refused"] = "house_tile" in rep["forbidden_model"]
        rep["no_years"] = {}
        for how in ("missing", "null"):  # the same forbidden house, without the table the permission check reads
            bad = {k: v for k, v in raw.items() if k != "states_by_year"} | ({"states_by_year": None} if how == "null" else {})
            (d / f"{sid}.json").write_text(json.dumps(bad), encoding="utf-8")
            try:
                scene_mod.load_scene_for(d, kit_dir(), sid, a.year, code)
                rep["no_years"][how] = ""
            except scene_mod.SceneUnavailable as exc:
                rep["no_years"][how] = str(exc)
            checks[f"scene_with_{how}_years_refused"] = "states_by_year" in rep["no_years"][how]
        if a.year == 1836:  # the reviewed pilots: opened as themselves, refused with a foreign year table
            import shutil

            from game.renderer.detail_map import PILOTS, ENV_SCENES

            rep["pilots"] = {}
            keep = os.environ.get(ENV_SCENES)
            good_dir = scenes_dir()
            for pid, (pcode, puid) in PILOTS.items():
                if not w.enter_detail_map(pcode):
                    checks[f"{pid}_opens_as_itself"] = False
                    continue
                s = w._detail_view.scene
                w._detail_view.gl.grabFramebuffer()
                checks[f"{pid}_opens_as_itself"] = (s.id, s.state, s.region_uid) == (pid, pcode, puid)
                w.exit_detail_map()
                shutil.copyfile(good_dir / "summary.json", d / "summary.json")
                shutil.copyfile(good_dir / f"{pid}_terrain.npz", d / f"{pid}_terrain.npz")
                src = json.loads((good_dir / f"{pid}.json").read_text(encoding="utf-8"))
                os.environ[ENV_SCENES] = str(d)
                for how, v in (("djenne_uid", {"1836": 961868411}), ("empty", {}), ("null", None)):
                    (d / f"{pid}.json").write_text(json.dumps(dict(src, region_uid_by_year=v)), encoding="utf-8")
                    c0 = dict(scene_mod.COUNTERS)
                    opened = w.enter_detail_map(pcode)
                    pump(app, 2)
                    rep["pilots"][f"{pid}_{how}"] = w.detail_map_error
                    checks[f"{pid}_{how}_refused_reading_nothing"] = (
                        not opened and "region_uid_by_year" in w.detail_map_error and dict(scene_mod.COUNTERS) == c0
                        and w._detail_view is not None and w._detail_view.gl is None)
                    w.exit_detail_map()
                if keep is None:
                    os.environ.pop(ENV_SCENES)
                else:
                    os.environ[ENV_SCENES] = keep
            c1 = dict(scene_mod.COUNTERS)
            checks["pilots_gpu_released"] = c1["renderers_released"] == c1["renderers_created"] > 0
        old = os.environ.get("EARTHTOSPACE_DETAIL_KIT")
        os.environ["EARTHTOSPACE_DETAIL_KIT"] = str(d)
        entered = w.enter_detail_map(code)
        pump(app, 2)
        rep["empty_kit"] = {"entered": bool(entered), "message": w.detail_map_error}
        checks["empty_kit_says_why_and_draws_nothing"] = not entered and bool(w.detail_map_error) and (
            w._detail_view is None or w._detail_view.gl is None)
        if old is None:
            os.environ.pop("EARTHTOSPACE_DETAIL_KIT")
        else:
            os.environ["EARTHTOSPACE_DETAIL_KIT"] = old
        if w._detail_view is not None:
            save(w.grab(), a.out / f"{a.year}_empty_kit_message.jpg")
            click(w._detail_view.btn_back)
            pump(app, 2)
    checks["simulation_state_unchanged"] = w.worker._core.state.compute_state_hash() == h0
    w.close()
    rep["checks"] = checks
    rep["ok"] = all(checks.values())
    (a.out / f"world_capture_{a.year}.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    bad = [k for k, v in checks.items() if not v]
    print(f"{a.year}: {sum(checks.values())}/{len(checks)} checks", "OK" if not bad else f"FAILED: {bad}")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
