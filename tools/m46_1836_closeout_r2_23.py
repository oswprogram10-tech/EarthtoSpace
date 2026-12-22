"""ETS-M46-R2-23: review checks of the closeout candidate's fixes (review only; nothing here is a default).

#2  A resource-pilot save written with other resource data (here: the R1 candidate's data, before the Goodna evidence
    correction) is still refused by the unchanged data-hash check, and the game shows the player one guidance text.
    No bypass, no conversion. The running game and the save file stay as they were. A normal save and a save of the
    new data load and resume. Other refusals keep their own text.
#1  The resource tab sizes its label again at once when its text changes (Moreton Bay 1 deposit -> Van Diemen's Land
    2 -> Moreton Bay 1) and a small tab scrolls to its last line.
#3  The tab shows no evidence, source or research note; the Goodna-Ipswich evidence is corrected in the data only.

    python tools/m46_1836_closeout_r2_23.py --save-guidance [--resume-to 52] [--seed 1000] [--workdir DIR]
    python tools/m46_1836_closeout_r2_23.py --tab-check [--tab-heights 0,200,150]
    python tools/m46_1836_closeout_r2_23.py --old-data OUT.json      # the R1 resource data, for a manual check
    python tools/m46_1836_closeout_r2_23.py --play-old-data          # the real game on the R1 resource data
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import m46_1836_closeout as co  # noqa: E402

R1_CANDIDATE_SHA = "d2063f3d6bbb78fc05a174217a977c8d86660f3d"
R1_DATA_SHA256 = "74cf92053618b9c306a8a4e8681e5629cfbd5f22cda2d0925e3d7f3a748c345a"  # closeout data of R1
GOODNA = "ets36_goodna_ipswich"
# The R1 evidence text of the Goodna-Ipswich row (its unconfirmed 1824 is corrected in R2-23). Kept here only to
# rebuild the R1 data file byte-for-content, so that an "old data" save can be made and refused.
R1_GOODNA_SOURCE = ("모턴베이 구드나–입스위치 일대 석탄 노두: 1824~25년 확인, 상업 채굴은 1840년대. "
                    "1836년 이전 비공식 개발 여부는 불명(생산 중으로 보지 않음)")
R2_23_NOTE_MARK = " R2-23:"
VARIANT = "combined"
WORK = co.RUN_DIR / "r2_23"


def r1_data(root: Path = co.ROOT) -> dict:
    """The R1 candidate's closeout resource data, rebuilt from this branch's file (only the Goodna evidence text and
    the data note differ) and proved by its content hash."""
    from game.history import resource_discovery as rd

    data = json.loads((root / co.RESOURCE_OUT).read_text(encoding="utf-8"))
    old = copy.deepcopy(data)
    old["note"] = data["note"].split(R2_23_NOTE_MARK)[0]
    rows = [r for r in old["deposits"] if r["deposit_id"] == GOODNA]
    if len(rows) != 1:
        raise co.CloseoutError(f"{GOODNA} 행이 하나가 아닙니다")
    rows[0]["evidence"]["source"] = R1_GOODNA_SOURCE
    if rd.data_sha256(old) != R1_DATA_SHA256:
        raise co.CloseoutError("다시 만든 R1 자원 자료의 해시가 R1 후보의 것과 다릅니다")
    return old


def write_r1_data(out: Path, root: Path = co.ROOT) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(r1_data(root), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def _core(data: Path | None, seed: int, root: Path = co.ROOT):
    from game.core.engine import SimulationCore

    scen, _ = co.variant_files(VARIANT, root)
    return SimulationCore.load_scenario(str(scen), seed=seed, resource_discovery=data is not None,
                                        resource_data=str(data) if data is not None else None)


def _worker(core, player: int):
    from game.ui.worker import SimWorker

    scen, _ = co.variant_files(VARIANT)
    w = SimWorker(str(scen), player_country_id=player)
    w._core = core
    w._player_country_id = player
    failed: list[str] = []
    w.load_failed.connect(failed.append)
    return w, failed


def _try(w, failed: list[str], path: Path, player: int) -> dict:
    """One load through the game's own load path; what the player sees and what stayed as it was."""
    core = w._core
    h, week, raw = core.state.compute_state_hash(), int(core.state.current_week), path.read_bytes()
    n0 = len(failed)
    got = w._try_load(str(path), player, 1)
    return {"loaded": got is not None, "player": got, "message": failed[n0] if len(failed) > n0 else None,
            "same_core": w._core is core, "state_unchanged": core.state.compute_state_hash() == h
            and int(core.state.current_week) == week, "file_unchanged": path.read_bytes() == raw}


def _rewrite(src: Path, dst: Path, change) -> Path:
    import msgpack
    import zstandard as zstd

    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(src.read_bytes()), raw=False)
    change(env)
    dst.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return dst


def save_guidance(seed: int = 1000, resume_to: int = 52, workdir: Path | None = None, root: Path = co.ROOT,
                  ai: bool = False) -> dict:
    from game.core import persistence
    from game.core.experiment_save import context_of
    from game.history import resource_discovery as rd

    work = Path(workdir or (root / WORK)).resolve()
    saves = work / "saves"
    saves.mkdir(parents=True, exist_ok=True)
    _, new_data = co.variant_files(VARIANT, root)
    old_data = write_r1_data(work / "r1_resource_data.json", root)
    out: dict = {"seed": seed, "ai": ai, "resume_to": resume_to, "r1_candidate_sha": R1_CANDIDATE_SHA,
                 "message_expected": rd.MSG_DATA_MISMATCH}

    def run(core, weeks):
        for _ in range(weeks):
            if ai:
                from game.ai import evaluate_all_ai_countries
                cids = list(range(int(core.state.country_id.shape[0])))
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), cids))
            core.step_week()
        return core

    # 1) a save of the R1 data, opened in a session of the new data: refused with the guidance, nothing changes
    a = _core(old_data, seed, root)
    gbr = list(a.state.country_idx_to_code).index("GBR")
    a.set_player_country(gbr)
    old_save = persistence.save_simulation(run(a, 4), saves / "r1_data_w4.sgs")
    w, failed = _worker(run(_core(new_data, seed, root), 4), gbr)
    w._core.set_player_country(gbr)
    r = _try(w, failed, Path(old_save), gbr)
    out["old_data_save"] = {**r, "saved_data_sha256": a.state.m46_resources["data_sha256"],
                            "current_data_sha256": w._core.state.m46_resources["data_sha256"],
                            "guidance_shown": r["message"] == rd.MSG_DATA_MISMATCH}
    try:
        persistence.load_simulation(str(old_save), experiment=context_of(w._core))
        out["old_data_save"]["error_kind"] = None
    except persistence.SaveLoadError as exc:
        out["old_data_save"]["error_kind"] = getattr(exc, "kind", None)

    # 2) a save of the new data: loads and resumes exactly like the uninterrupted run
    new_save = Path(persistence.save_simulation(w._core, saves / "new_data_w4.sgs"))
    ref = run(w._core, resume_to - 4).state.compute_state_hash()
    w2, failed2 = _worker(_core(new_data, seed, root), 0)
    r = _try(w2, failed2, new_save, 0)
    resumed = run(w2._core, resume_to - 4).state.compute_state_hash() if r["loaded"] else None
    out["new_data_save"] = {**r, "player_restored": r["player"] == gbr, "resumed_equal": resumed == ref}

    # 3) a normal save (no pilot block, format 6): loads and resumes in a normal session
    n = run(_core(None, seed, root), 4)
    normal_save = Path(persistence.save_simulation(n, saves / "normal_w4.sgs"))
    ref = run(n, resume_to - 4).state.compute_state_hash()
    w3, failed3 = _worker(_core(None, seed, root), gbr)
    r = _try(w3, failed3, normal_save, gbr)
    resumed = run(w3._core, resume_to - 4).state.compute_state_hash() if r["loaded"] else None
    out["normal_save"] = {**r, "resumed_equal": resumed == ref}

    # 4) every other refusal keeps its own text (never the guidance above)
    others = {
        "no_opt_in_session": (_worker(_core(None, seed, root), gbr), Path(old_save)),
        "damaged_bytes": (None, saves / "damaged.sgs"),
        "other_scenario": (None, saves / "other_scenario.sgs"),
        "bad_hash_record": (None, saves / "bad_hash.sgs"),
        "defs_differ_same_hash": (None, saves / "defs_differ.sgs"),
        # R2-23 follow-up: an identifier with a trailing newline is damage, never "an older data version"
        "old_hash_trailing_newline": (None, saves / "old_hash_newline.sgs"),
        "new_hash_trailing_newline": (None, saves / "new_hash_newline.sgs"),
        "scenario_id_trailing_newline": (None, saves / "scenario_newline.sgs"),
    }
    (saves / "damaged.sgs").write_bytes(new_save.read_bytes()[: len(new_save.read_bytes()) // 2])
    _rewrite(new_save, saves / "other_scenario.sgs", lambda e: e.__setitem__("scenario_id", "scenario_2035"))
    _rewrite(new_save, saves / "bad_hash.sgs", lambda e: e.__setitem__("data_sha256", "not-a-hash"))
    _rewrite(Path(old_save), saves / "old_hash_newline.sgs", lambda e: e.__setitem__("data_sha256", e["data_sha256"] + "\n"))
    _rewrite(new_save, saves / "new_hash_newline.sgs", lambda e: e.__setitem__("data_sha256", e["data_sha256"] + "\n"))
    _rewrite(new_save, saves / "scenario_newline.sgs", lambda e: e.__setitem__("scenario_id", e["scenario_id"] + "\n"))
    _rewrite(new_save, saves / "defs_differ.sgs",
             lambda e: e["state"]["m46_resources"]["defs"][GOODNA].__setitem__("name_ko", "바뀐 이름"))
    out["other_refusals"] = {}
    for name, (wf, path) in others.items():
        if wf is None:
            wf = _worker(_core(new_data, seed, root), gbr)
        r = _try(wf[0], wf[1], path, gbr)
        out["other_refusals"][name] = {**r, "own_message": r["message"] is not None
                                       and r["message"] != rd.MSG_DATA_MISMATCH}
    ok = (out["old_data_save"]["guidance_shown"] and not out["old_data_save"]["loaded"]
          and out["old_data_save"]["state_unchanged"] and out["old_data_save"]["file_unchanged"]
          and out["old_data_save"]["same_core"] and out["old_data_save"]["error_kind"] == rd.DATA_MISMATCH_KIND
          and out["new_data_save"]["loaded"] and out["new_data_save"]["resumed_equal"]
          and out["new_data_save"]["player_restored"]
          and out["normal_save"]["loaded"] and out["normal_save"]["resumed_equal"]
          and all(not v["loaded"] and v["own_message"] and v["state_unchanged"] and v["file_unchanged"]
                  for v in out["other_refusals"].values()))
    out["ok"] = bool(ok)
    return out


# ------------------------------------------------------------------------------------------------ #1 tab heights
def tab_check(tab_heights=(0, 200, 150), long_lines: bool = False, process_events: int = 0) -> list[dict]:
    """Offscreen: the resource tab after each selection, measured right away (``process_events`` = 0: no queued
    layout request is needed) - label height vs the height its text needs, and whether the last line can be reached."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.update(co._resource_env(VARIANT))
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    scen, _ = co.variant_files(VARIANT)
    out = []
    for th in tab_heights:
        win = MainWindow(str(scen), player_country_id=3, start_worker=False)
        win.show()
        app.processEvents()
        insp = win.region_inspector
        insp._tabs.setCurrentIndex(insp._resources_tab_index)
        if th:
            insp._tabs.setFixedHeight(int(th))
        app.processEvents()
        st = win.worker._core.state
        if long_lines:
            _make_long(insp)
        for code in ("hist1836.GBR_MORETON_BAY", "hist1836.GBR_VAN_DIEMENS_LAND", "hist1836.GBR_MORETON_BAY"):
            insp.set_selected_region(st.region_code_to_idx[code])
            for _ in range(process_events):
                app.processEvents()
            out.append({"tab_height": th, "state": code, **tab_metrics(insp)})
        win.close()
    return out


def tab_metrics(insp) -> dict:
    lbl, sc = insp._resources_lbl, insp._resources_scroll
    need = int(insp._resources_fit.needed_height_now())
    bottom = lbl.geometry().bottom() + 1 + sc.widget().layout().contentsMargins().bottom()
    vb = sc.verticalScrollBar()
    return {"lines": lbl.text().count("<br>") + 1, "label_height": lbl.height(), "needed": need,
            "label_width": lbl.width(), "inner_height": sc.widget().height(), "viewport_height": sc.viewport().height(),
            "scroll_max": vb.maximum(), "full_height": lbl.height() >= need,
            "last_line_reachable": vb.maximum() + sc.viewport().height() >= bottom}


def _make_long(insp) -> None:
    """Replace the shown view's lines with long names and many rows (no evidence text: the tab has none)."""
    import dataclasses

    from game.history.resource_discovery import ResourceLine

    v = insp._diff.resources

    def many(lines, k):
        base = lines[0]
        return tuple(dataclasses.replace(base, deposit_id=f"long{i}", name=("아주 긴 광상 이름 " * 6) + str(i),
                                         status_text=base.status_text + " (여러 줄 확인용 긴 상태 문구)")
                     for i in range(k))
    by_region = dict(v.by_region)
    for r, lines in v.by_region.items():
        by_region[r] = many(lines, 6 if len(lines) > 1 else 3)
    assert all(isinstance(x, ResourceLine) for t in by_region.values() for x in t)
    insp._diff = dataclasses.replace(insp._diff, resources=dataclasses.replace(v, by_region=by_region))


# ------------------------------------------------------------------------------------------------ overview tab
OVERVIEW_TABS = ["개요", "건물·PM", "팝·SoL", "지역재화", "물류"]
LONG_OVERVIEW = tuple(f"{i + 1}번째 줄: 작은 창이나 125% 배율에서 개요 본문이 길어질 때 마지막 줄까지 스크롤로 닿는지 보는 긴 안내 문구"
                      for i in range(14)) + ("마지막 줄(여기까지 보여야 함)",)


def overview_metrics(insp) -> dict:
    sc, lb = insp._overview_scroll, insp._overview_lbl
    need = int(insp._overview_fit.needed_height_now())
    bottom = lb.geometry().bottom() + 1 + sc.widget().layout().contentsMargins().bottom()
    vb, hb = sc.verticalScrollBar(), sc.horizontalScrollBar()
    tabs = [insp._tabs.tabText(i) for i in range(insp._tabs.count()) if insp._tabs.isTabVisible(i)]
    return {"label_height": lb.height(), "needed": need, "viewport_height": sc.viewport().height(),
            "content_fits": bottom <= sc.viewport().height(), "vbar_visible": vb.isVisible(), "scroll_max": vb.maximum(),
            "hbar_visible": hb.isVisible(), "full_height": lb.height() >= need,
            "last_line_reachable": vb.maximum() + sc.viewport().height() >= bottom,
            "vbar_only_when_needed": vb.isVisible() == (bottom > sc.viewport().height()),
            "bottom_shown_at_end": _bottom_shown_at_end(sc, lb),
            "tabs": tabs, "title": insp._title_lbl.text(), "text": lb.text()}


def _bottom_shown_at_end(sc, lb) -> bool:
    """Scroll to the end for real and see the label's last pixel row inside the viewport; then scroll back."""
    vb = sc.verticalScrollBar()
    old = vb.value()
    vb.setValue(vb.maximum())
    try:
        last = lb.mapTo(sc.viewport(), lb.rect().bottomLeft()).y()
        return 0 <= last < sc.viewport().height()
    finally:
        vb.setValue(old)


def overview_check(tab_heights=(0, 200, 120, 80), process_events: int = 0) -> list[dict]:
    """Offscreen (or any platform): the 2035 window at its normal size; the overview of a Moon base (with its
    life-support account), a short Earth region, a long map-only detail (15 lines), the Moon base and the Earth region
    again, with the tab area at its normal height or squeezed. Measured right after
    each change (no queued Qt event processed when ``process_events`` is 0). Run with QT_SCALE_FACTOR=1.25 for 125 %."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow, MapDetail

    out = []
    for th in tab_heights:
        win = MainWindow(str(co.ROOT / "data" / "scenario_2035.json"), player_country_id=0, start_worker=False)
        win._on_state_diff(win.worker._execute_one_week(True, 1, 0))
        win.resize(1460, 900)
        win.show()
        app.processEvents()
        insp = win.region_inspector
        insp._tabs.setCurrentIndex(0)
        if th:
            insp._tabs.setFixedHeight(int(th))
        app.processEvents()
        st = win.worker._core.state
        # ETS-M5C-D04 + #32: the Moon base's overview also carries its life-support account (several lines), so it is
        # no longer a short text; the Earth region is the short one, shown again after the long text at the end.
        steps = [("luna_shackleton", None), ("earth_usa_ksc", None), ("map_detail_long", LONG_OVERVIEW),
                 ("luna_shackleton", None), ("earth_usa_ksc", None)]
        for name, lines in steps:
            if lines is None:
                insp.set_selected_region(int(st.region_code_to_idx[name]))
            else:
                insp.show_map_detail(MapDetail(1, "water", "긴 지도 설명", tuple(lines)))
            for _ in range(process_events):
                app.processEvents()
            ls = ""
            if lines is None and name == "luna_shackleton":  # the life-support account the overview must show whole
                from game.economy.life_support_account import panel_text

                acc = insp._diff.life_support.get(int(st.region_code_to_idx[name]))
                ls = panel_text(acc) if acc is not None else ""
            out.append({"tab_height": th, "scale": os.environ.get("QT_SCALE_FACTOR", "1"), "shown": name,
                        "life_support_text": ls, **overview_metrics(insp)})
        win.close()
    return out


def overview_ok(rows: list[dict]) -> bool:
    return all(r["full_height"] and r["last_line_reachable"] and r["bottom_shown_at_end"] and not r["hbar_visible"]
               and r["vbar_only_when_needed"]
               and r["tabs"] == OVERVIEW_TABS for r in rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--save-guidance", action="store_true")
    ap.add_argument("--tab-check", action="store_true")
    ap.add_argument("--overview-check", action="store_true",
                    help="the overview tab's vertical scroll (set QT_SCALE_FACTOR=1.25 for 125 %%)")
    ap.add_argument("--long", action="store_true", help="with --tab-check: long names and many rows")
    ap.add_argument("--tab-heights", default="0,200,150")
    ap.add_argument("--old-data", type=Path)
    ap.add_argument("--play-old-data", action="store_true")
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--ai", action="store_true", help="with --save-guidance: every country's AI also runs")
    ap.add_argument("--resume-to", type=int, default=52)
    ap.add_argument("--workdir", type=Path)
    args = ap.parse_args(argv)
    if args.old_data:
        print(f"wrote {write_r1_data(args.old_data)} (R1 자원 자료, 해시 {R1_DATA_SHA256})")
        return 0
    if args.play_old_data:
        work = Path(args.workdir or (co.ROOT / co.RUN_DIR / VARIANT))
        data = write_r1_data(work / "r1_resource_data.json")
        print("R1 자원 자료로 엽니다(이전 빌드 역할, 검수 전용). 여기서 저장한 파일은 새 자료 실행에서 안내와 함께 거부되어야 합니다")
        return co.play(VARIANT, work, data=data)
    if args.save_guidance:
        r = save_guidance(args.seed, args.resume_to, args.workdir, ai=args.ai)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r["ok"] else 1
    if args.overview_check:
        rows = overview_check()
        for r in rows:
            print(json.dumps(r, ensure_ascii=False))
        return 0 if overview_ok(rows) else 1
    if args.tab_check:
        rows = tab_check(tuple(int(x) for x in args.tab_heights.split(",")), args.long)
        for r in rows:
            print(json.dumps(r, ensure_ascii=False))
        return 0 if all(r["full_height"] and r["last_line_reachable"] for r in rows) else 1
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
