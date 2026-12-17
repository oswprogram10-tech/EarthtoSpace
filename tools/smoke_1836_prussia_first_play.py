"""ETS-M4-2 1836 Prussia first play: cargo, a new law, and a 2-week save/load comparison in the real window.

One process, the build/m2_app.py path: country select dialog (1836, [PRU]) -> MainWindow with the real worker
thread (other five countries run by AI) -> the 1836 world layer on the 3D globe. Every player action goes through
the real panels (combo boxes + buttons); the save and load go through the real 저장 / 불러오기 buttons, with only
the file dialog answered by this script so that every save is written to an isolated temporary folder (never to
saves/, never to a user save).

  A start    : player is [PRU], 1836 layer shown, land provinces of the shared grid = 79,988, npz SHA-256 pinned.
  B cargo    : 시장·물류 -> export PRU / import FRA / 곡물 -> 개설. The route shows in the table, a PRU -> FRA
               grain cargo is dispatched, appears in the cargo table, advances leg by leg and is DELIVERED;
               money is conserved every week and the income / movement ledgers close every week.
  C law      : 정치·법률 -> [교역법] 자유무역 -> 법률 제정 착수. Progress shows in the panel and the outliner, the
               law is enacted (country_laws trade slot, ★ in the panel) and the enacting slot is cleared.
  D save     : 저장 at week W -> 2 weeks -> 불러오기 the same file -> state equals week W again (state hash,
               semantic hash, every permanent uid array, treasuries, laws, routes, escrow ledger) -> 2 weeks ->
               equals the uninterrupted run (state hash, semantic hash, both weeks' income-ledger totals,
               movement-ledger totals, ledger checks empty).
  E files    : npz SHA-256 unchanged, no file written under saves/.

    .venv\\Scripts\\python tools/smoke_1836_prussia_first_play.py --out <folder>
Exit code 0 = every check passed. Results: <out>/prussia_first_play.json, screenshots <out>/*.png.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtGui import QSurfaceFormat  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton, QTabWidget  # noqa: E402

from build.numba_cache import configure_numba_cache  # noqa: E402

from game.core.constants import ESCROW_DELIVERED, ESCROW_IN_TRANSIT, LAW_SLOT_TRADE  # noqa: E402
from game.core.semantic_hash import compute_semantic_hash  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402
from game.population import movement_ledger as ML  # noqa: E402
from game.ui.country_select import CountrySelectDialog  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402
from game.ui.theme import AEROSPACE_TELEMETRY_QSS  # noqa: E402

NPZ = ROOT / "assets" / "maps" / "history" / "world_1836" / "world_1836_uid.npz"
NPZ_SHA = "811057aca7f7e59fbd9901d8f9d0858fda758ee5eb868a2b879c8cfd5327dc78"
LAND_UIDS = 79_988
GRAIN = 47
LAW_ID = "law.trade_free_trade"
UID_FIELDS = ("country_uid", "pop_uid", "bldg_uid", "region_uid", "province_uid")
SCALAR_UIDS = ("next_country_uid", "next_pop_uid", "next_bldg_uid", "next_region_uid")
ESCROW_FIELDS = ("escrow_cargo_id", "escrow_status", "escrow_good_id", "escrow_qty", "escrow_amount_money",
                 "escrow_origin_region", "escrow_dest_region", "escrow_current_hop", "escrow_eta_week",
                 "escrow_path_edges", "escrow_buyer_entity_id", "escrow_seller_entity_id")
ROUTE_FIELDS = ("route_active", "route_exporter_market", "route_importer_market", "route_good_id", "route_volume",
                "route_hop_edges")


class Run:
    def __init__(self, app: QApplication, out: Path, tag: str) -> None:
        self.app, self.out, self.tag = app, out, tag
        self.checks: list[dict] = []
        self.metrics: dict = {}
        self.n = 0

    def pump(self, s: float = 0.2) -> None:
        end = time.time() + s
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def wait(self, cond, timeout: float = 30.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return bool(cond())

    def shot(self, w, name: str) -> str:
        self.pump(0.25)
        self.n += 1
        p = self.out / f"{self.tag}_{self.n:02d}_{name}.png"
        w.grab().save(str(p))
        return p.name

    def check(self, step: str, ok: bool, detail: str = "", shot: str = "") -> None:
        self.checks.append({"run": self.tag, "step": step, "ok": bool(ok), "detail": detail, "screenshot": shot})
        print(f"[{'OK ' if ok else 'FAIL'}] {self.tag:6s} {step}: {detail}", flush=True)


def _sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _arr_sha(a) -> str:
    return hashlib.sha256(np.ascontiguousarray(np.asarray(a)).tobytes()).hexdigest()[:16]


def _core(win):
    return win.worker._core


def _state(win):
    return win.worker._core.state


def _click(btn) -> None:
    QTest.mouseClick(btn, Qt.MouseButton.LeftButton)


def _button(root, text: str) -> QPushButton:
    return next(b for b in root.findChildren(QPushButton) if b.text() == text)


def _step(r: Run, win, ledgers: list | None = None) -> None:
    """One week through the worker thread (paused game, 'one step' budget), then let the UI take the diff."""
    w0 = int(_state(win).current_week)
    win.worker.request_step_once()
    r.wait(lambda: int(_state(win).current_week) > w0, 120)
    r.wait(lambda: win.current_diff is not None and int(win.current_diff.tick.week) > w0, 10)
    r.pump(0.15)
    if ledgers is not None:
        with win.worker._core_lock:
            st = _state(win)
            led = IL.current(st)
            mv = ML.current(st)
            ledgers.append({
                "week": int(st.current_week),
                "income_totals": {k: round(float(v), 6) for k, v in (led.totals() if led else {}).items()},
                "income_check": IL.check(st) if led else ["no ledger"],
                "move_totals": {k: int(v) for k, v in (mv.totals() if mv else {}).items()},
                "move_check": ML.check(st) if mv else ["no ledger"],
                "money": float(st.total_system_money()),
            })


def _fingerprint(win) -> dict:
    with win.worker._core_lock:
        st = _state(win)
        fp = {
            "week": int(st.current_week),
            "state_hash": st.compute_state_hash(),
            "semantic_hash": compute_semantic_hash(st),
            "money": round(float(st.total_system_money()), 4),
            "treasury": [round(float(x), 4) for x in st.country_treasury],
            "laws": _arr_sha(st.country_laws),
            "trade_law_pru": int(st.country_laws[4, LAW_SLOT_TRADE]),
            "enacting": [int(x) for x in st.country_enacting_law_option],
            "pop_total": float(np.sum(st.pop_size)) if hasattr(st, "pop_size") else None,
            "n_pops": int(st.pop_uid.shape[0]),
            "n_bldgs": int(st.bldg_uid.shape[0]),
            "region_owner": _arr_sha(st.region_owner_country_id),
        }
        for f in UID_FIELDS:
            fp[f] = _arr_sha(getattr(st, f))
        for f in SCALAR_UIDS:
            fp[f] = int(getattr(st, f))
        fp["escrow"] = _arr_sha(np.concatenate([np.asarray(getattr(st, f), dtype=np.float64).reshape(-1)
                                                for f in ESCROW_FIELDS]))
        fp["escrow_next_cargo_id"] = int(st.escrow_next_cargo_id)
        fp["routes"] = _arr_sha(np.concatenate([np.asarray(getattr(st, f), dtype=np.float64).reshape(-1)
                                                for f in ROUTE_FIELDS]))
        fp["n_in_transit"] = int(np.sum(st.escrow_status == ESCROW_IN_TRANSIT))
        fp["n_delivered"] = int(np.sum(st.escrow_status == ESCROW_DELIVERED))
    return fp


def _start(r: Run) -> MainWindow:
    dlg = CountrySelectDialog(scenario_path=str(ROOT / "data" / "scenario_2035.json"))
    dlg.show()
    idx = next(i for i in range(dlg._scen_combo.count()) if Path(str(dlg._scen_combo.itemData(i))).name == "scenario_1836.json")
    dlg._scen_combo.setCurrentIndex(idx)
    r.pump(0.3)
    rows = [dlg._list.item(i).text() for i in range(dlg._list.count())]
    pick = next(i for i, t in enumerate(rows) if "[PRU]" in t)
    dlg._list.setCurrentRow(pick)
    r.shot(dlg, "country_select_pru")
    _click(_button(dlg, "캠페인 시작"))
    r.wait(lambda: dlg.result() == CountrySelectDialog.DialogCode.Accepted, 5)
    win = MainWindow(scenario_path=dlg.selected_scenario_path, player_country_id=dlg.selected_country_id,
                     start_worker=True, enable_m3=dlg.enable_m3)
    win.worker.set_paused(True)
    win.resize(1460, 900)
    win.show(); win.raise_(); win.activateWindow()
    r.wait(lambda: win.current_diff is not None, 120)
    if win.globe is not None and win.scenario_meta.has_geography:
        r.wait(lambda: win.globe.frames_drawn > 0, 120)
    r.check("A 국가 선택", "[PRU]" in rows[pick] and dlg.selected_country_id == 4
            and Path(dlg.selected_scenario_path).name == "scenario_1836.json",
            f"{rows[pick].splitlines()[0]} -> 국가 번호 {dlg.selected_country_id}, M3 체크 {dlg.enable_m3}")
    dlg.close()
    return win


def _rail(win, text: str) -> None:
    for b in win._rail_group.buttons():
        if b.text() == text:
            _click(b)
            return
    raise RuntimeError(f"rail button {text!r} not found")


def part_start(r: Run, win) -> None:
    p = win.current_diff.player
    r.check("A 플레이어 국가", p.tag == "PRU", f"[{p.tag}] {p.name}, 국고 ${p.treasury:,.0f}, 주 {win.current_diff.tick.date_str}")
    g = win.globe
    land = -1
    if g is not None:
        land = int(np.count_nonzero(np.asarray(g.geo.province_kind) == 0))
    r.check("A 1836 지도·공용 육지 UID", g is not None and g.geo_variant == "world1836" and land == LAND_UIDS,
            f"지도 {getattr(g, 'geo_variant', '-')}, 육지 프로빈스 {land:,}")
    r.check("A world_1836_uid.npz 해시(시작)", _sha_file(NPZ) == NPZ_SHA, _sha_file(NPZ))
    r.metrics["start_screenshot"] = r.shot(win, "start_pru")


def part_cargo(r: Run, win, ledgers: list) -> dict:
    _rail(win, "시장·물류")
    mp = win.market_panel
    r.pump(0.3)

    def pick(combo, data) -> bool:
        for i in range(combo.count()):
            if combo.itemData(i) == data:
                combo.setCurrentIndex(i)
                return True
        return False

    ok = pick(mp._export_combo, 4) and pick(mp._import_combo, 2) and pick(mp._good_combo, GRAIN)
    tabs = mp.findChildren(QTabWidget)
    if tabs:
        tabs[0].setCurrentIndex(1)  # 무역로 tab, so the screenshot shows the route the player opened
    r.check("B 무역로 입력", ok, f"수출 {mp._export_combo.currentText()} / 수입 {mp._import_combo.currentText()} / "
            f"품목 {mp._good_combo.currentText()}")
    st = _state(win)
    pru_regions = set(int(x) for x in np.nonzero(st.region_market_id == 4)[0])
    fra_regions = set(int(x) for x in np.nonzero(st.region_market_id == 2)[0])
    known = set(int(c) for c, s in zip(st.escrow_cargo_id, st.escrow_status) if int(s) != -1)
    win._lbl_status.setText("")
    _click(_button(mp, "개설"))
    week_open = int(st.current_week)
    money0 = float(st.total_system_money())
    _step(r, win, ledgers)
    st = _state(win)
    routes = [t for t in win.current_diff.markets.routes
              if t.exporter_tag == "PRU" and t.importer_tag == "FRA" and t.good_id == GRAIN]
    rej = win._lbl_status.text()
    r.check("B 무역로 개설", len(routes) == 1 and "거부" not in rej,
            f"{routes[0] if routes else '없음'}; 상태줄 '{rej}'", r.shot(win, "route_opened"))

    cargo: dict[int, list] = {}
    delivered_at = None
    target = None
    seen_in_table = False
    for _ in range(30):
        with win.worker._core_lock:
            st = _state(win)
            for i in range(st.escrow_status.shape[0]):
                cid = int(st.escrow_cargo_id[i])
                if (int(st.escrow_status[i]) == -1 or cid in known or int(st.escrow_good_id[i]) != GRAIN
                        or int(st.escrow_origin_region[i]) not in pru_regions
                        or int(st.escrow_dest_region[i]) not in fra_regions):
                    continue
                cargo.setdefault(cid, []).append({
                    "week": int(st.current_week), "status": int(st.escrow_status[i]),
                    "hop": int(st.escrow_current_hop[i]), "legs": int(st.escrow_path_len[i]),
                    "leg_eta": int(st.escrow_eta_week[i]), "qty": round(float(st.escrow_qty[i]), 3),
                    "money": round(float(st.escrow_amount_money[i]), 3),
                    "origin": st.region_display_names[int(st.escrow_origin_region[i])],
                    "dest": st.region_display_names[int(st.escrow_dest_region[i])],
                })
        if target is None and cargo:
            target = min(cargo)
        if target is not None:
            rows = [mp._cargo_table.item(k, 0).text() for k in range(mp._cargo_table.rowCount())
                    if mp._cargo_table.item(k, 0) is not None]
            if f"#{target}" in rows and not seen_in_table:
                seen_in_table = True
                if tabs:
                    tabs[0].setCurrentIndex(2)  # 발사 창 · 비축고 · 화물: the cargo table itself
                r.metrics["cargo_table_shot"] = r.shot(win, "cargo_in_table")
                if tabs:
                    tabs[0].setCurrentIndex(1)
            if cargo[target][-1]["status"] == ESCROW_DELIVERED:
                delivered_at = cargo[target][-1]["week"]
                break
        _step(r, win, ledgers)
    hist = cargo.get(target, []) if target is not None else []
    legs_seen = sorted({h["hop"] for h in hist})
    r.check("B 화물 출발", target is not None,
            f"화물 #{target}: {hist[0]['origin']} → {hist[0]['dest']}, 곡물 {hist[0]['qty']}, 대금 ${hist[0]['money']}, "
            f"{hist[0]['legs']}구간, 첫 확인 W{hist[0]['week']}" if hist else "PRU→FRA 곡물 화물 없음")
    r.check("B 화물 표 표시", seen_in_table, f"#{target} 운송 중 화물 표에 표시" if seen_in_table else "표에 없음")
    r.check("B 화물 도착", delivered_at is not None and len(legs_seen) >= 2,
            f"#{target} W{hist[0]['week'] if hist else '?'} 출발 → W{delivered_at} 도착, 거친 구간 {legs_seen}"
            if hist else "-")
    weeks = [x for x in ledgers if x["week"] > week_open]
    drift = [abs(weeks[i]["money"] - (weeks[i - 1]["money"] if i else money0)) for i in range(len(weeks))]
    r.check("B 돈 보존(매주)", max(drift, default=0.0) <= 1e-6 * max(1.0, money0),
            f"{len(weeks)}주, 최대 주간 변화 {max(drift, default=0.0):.3e} (전체 {money0:,.0f})")
    bad = [(x["week"], x["income_check"][:1], x["move_check"][:1]) for x in weeks if x["income_check"] or x["move_check"]]
    r.check("B 소득·이동 원장 매주 닫힘", not bad, f"{len(weeks)}주 점검, 오류 {bad[:3]}")
    return {"open_week": week_open, "cargo_id": target, "history": hist, "delivered_week": delivered_at,
            "other_matching_cargo": sorted(cargo)[:10]}


def part_law(r: Run, win, ledgers: list) -> dict:
    _rail(win, "정치·법률")
    pp = win.politics_panel
    r.pump(0.3)
    st = _state(win)
    before = int(st.country_laws[4, LAW_SLOT_TRADE])
    idx = next((i for i in range(pp._law_option_combo.count()) if pp._law_option_combo.itemData(i) == LAW_ID), -1)
    pp._law_option_combo.setCurrentIndex(idx)
    r.check("C 법률 선택", idx >= 0, f"{pp._law_option_combo.currentText()} (현재 교역법 값 {before})")
    def pru_tariffs():
        st_ = _state(win)
        out = []
        for tr in range(st_.route_active.shape[0]):
            if st_.route_active[tr] == 1 and int(st_.route_exporter_market[tr]) == 4:
                p_exp = float(st_.market_current_price[4, int(st_.route_good_id[tr])])
                out.append(round(float(st_.route_export_tariff[tr]) / p_exp, 4) if p_exp > 0 else None)
        return out

    tariff_before = pru_tariffs()
    _click(_button(pp, "법률 제정 착수"))
    progress = []
    enacted_week = None
    for _ in range(12):
        _step(r, win, ledgers)
        st = _state(win)
        progress.append((int(st.current_week), win.politics_panel._enacting_lbl.text(), win._out_law.text()))
        if len(progress) == 1:
            r.metrics["law_progress_shot"] = r.shot(win, "law_in_progress")
        if int(st.country_laws[4, LAW_SLOT_TRADE]) != before and int(st.country_enacting_law_option[4]) == -1:
            enacted_week = int(st.current_week)
            break
    shown = "★ 자유무역" in pp._law_summary_lbl.text()
    r.check("C 법률 진행 표시", any("진행 중" in p[1] for p in progress), f"{progress[0] if progress else '-'}")
    r.check("C 법률 제정", enacted_week is not None and shown,
            f"W{enacted_week} 제정, 교역법 {before} → {int(_state(win).country_laws[4, LAW_SLOT_TRADE])}, "
            f"패널 ★ 표시 {shown}", r.shot(win, "law_enacted"))
    _step(r, win, ledgers)  # the next market clearing prices PRU exports under the new law
    tariff_after = pru_tariffs()
    r.check("C 법률 효과(수출 관세)", bool(tariff_before) and all(t == 0.05 for t in tariff_before)
            and bool(tariff_after) and all(t == 0.0 for t in tariff_after),
            f"PRU 수출 무역로 관세율 제정 전 {sorted(set(tariff_before))} ({len(tariff_before)}개) → "
            f"제정 다음 주 {sorted(set(tariff_after))} ({len(tariff_after)}개)")
    return {"law": LAW_ID, "before": before, "tariff_before": tariff_before, "tariff_after": tariff_after, "after": int(_state(win).country_laws[4, LAW_SLOT_TRADE]),
            "enacted_week": enacted_week, "progress": progress}


def part_save(r: Run, win, tmp: Path) -> dict:
    save_path = tmp / "prussia_first_play.sgs"
    orig_save = QFileDialog.getSaveFileName
    orig_open = QFileDialog.getOpenFileName
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(save_path), "Solaris Save (*.sgs)"))
    QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(save_path), "Solaris Save (*.sgs)"))
    try:
        fp_w = _fingerprint(win)
        win._lbl_status.setText("")
        _click(_button(win, "저장"))
        r.wait(lambda: "저장" in win._lbl_status.text(), 60)
        r.check("D 저장(버튼)", save_path.is_file() and "저장 완료" in win._lbl_status.text(),
                f"W{fp_w['week']} → 격리 폴더 {save_path.name} {save_path.stat().st_size if save_path.is_file() else 0:,} B; "
                f"상태줄 '{win._lbl_status.text()}'")
        led_a: list = []
        for _ in range(2):
            _step(r, win, led_a)
        fp_a = _fingerprint(win)

        win._lbl_status.setText("")
        _click(_button(win, "불러오기"))
        r.wait(lambda: "불러오기" in win._lbl_status.text() or "실패" in win._lbl_status.text(), 120)
        r.pump(0.5)
        fp_l = _fingerprint(win)
        diff_l = [k for k in fp_w if fp_w[k] != fp_l[k]]
        r.check("D 불러오기(버튼)", "불러오기 완료" in win._lbl_status.text() and win.worker.player_country_id == 4
                and win.current_diff.player.tag == "PRU",
                f"상태줄 '{win._lbl_status.text()}', 플레이어 [{win.current_diff.player.tag}]")
        r.check("D 저장 시점 상태 일치(UID·장부·주요 상태)", not diff_l,
                f"W{fp_l['week']} 비교 항목 {len(fp_w)}개, 다른 항목 {diff_l}", r.shot(win, "after_load"))
        led_b: list = []
        for _ in range(2):
            _step(r, win, led_b)
        fp_b = _fingerprint(win)
        diff_b = [k for k in fp_a if fp_a[k] != fp_b[k]]
        r.check("D 불러온 뒤 2주 = 끊김 없는 2주", not diff_b,
                f"W{fp_b['week']} 해시 {fp_b['state_hash'][:16]} / {fp_a['state_hash'][:16]}, 다른 항목 {diff_b}")
        led_eq = [(a["week"], a["income_totals"] == b["income_totals"], a["move_totals"] == b["move_totals"])
                  for a, b in zip(led_a, led_b)]
        checks = [x["income_check"] + x["move_check"] for x in led_a + led_b]
        r.check("D 2주 정산 장부 일치", len(led_a) == len(led_b) == 2 and all(e[1] and e[2] for e in led_eq)
                and not any(checks), f"주별(소득 합계 같음, 이동 합계 같음) {led_eq}, 원장 오류 {sum(map(len, checks))}건")
        return {"save_file": save_path.name, "save_bytes": save_path.stat().st_size, "fp_save": fp_w,
                "fp_after_2w": fp_a, "fp_loaded": fp_l, "fp_loaded_2w": fp_b, "ledgers_run": led_a,
                "ledgers_loaded": led_b}
    finally:
        QFileDialog.getSaveFileName = orig_save
        QFileDialog.getOpenFileName = orig_open


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    saves_dir = ROOT / "saves"
    saves_before = sorted(p.name for p in saves_dir.glob("*")) if saves_dir.is_dir() else None
    tmp = Path(tempfile.mkdtemp(prefix="ets_m42_prussia_saves_"))
    configure_numba_cache()  # as build/m2_app.py
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(AEROSPACE_TELEMETRY_QSS)
    r = Run(app, out, "pru")
    result: dict = {"tmp_save_dir": str(tmp)}
    win = None
    t0 = time.time()
    try:
        win = _start(r)
        part_start(r, win)
        ledgers: list = []
        result["cargo"] = part_cargo(r, win, ledgers)
        result["law"] = part_law(r, win, ledgers)
        result["weekly_ledgers"] = ledgers
        result["save"] = part_save(r, win, tmp)
    except Exception:  # noqa: BLE001 - reported as a failed check
        r.check("예외 없음", False, traceback.format_exc()[-1500:])
    finally:
        if win is not None:
            win.close()
            r.pump(0.3)
    r.check("E world_1836_uid.npz 해시(끝)", _sha_file(NPZ) == NPZ_SHA, _sha_file(NPZ))
    saves_after = sorted(p.name for p in saves_dir.glob("*")) if saves_dir.is_dir() else None
    r.check("E saves 폴더 무변경", saves_before == saves_after, f"전 {saves_before} / 후 {saves_after}")
    shutil.rmtree(tmp, ignore_errors=True)
    result["tmp_removed"] = not tmp.exists()
    result["checks"] = r.checks
    result["metrics"] = r.metrics
    result["seconds"] = round(time.time() - t0, 1)
    (out / "prussia_first_play.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str),
                                                 encoding="utf-8")
    n_ok = sum(c["ok"] for c in r.checks)
    print(f"{n_ok}/{len(r.checks)} checks passed ({result['seconds']} s)")
    return 0 if n_ok == len(r.checks) else 1


if __name__ == "__main__":
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    raise SystemExit(main())
