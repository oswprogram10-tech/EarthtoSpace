"""M5-B/C/D Windows review candidate: the three opt-in screens switched on TOGETHER in the real game (build/m2_app.py).

Arcadia supply tab (ETS_M5B_ARCADIA_FLOW), polity tab (ETS_M5C_POLITY_FOUNDATION) and the dated explore page
(EARTHTOSPACE_ENGINE1). The tool sets the three switches itself, for its own process only; the game's default stays OFF.

2035 [EUR]: both tabs get their data from the same StateDiff, screens are switched back and forth with the explore
page open, one game week moves the picture 7 real days, save -> play on -> load -> play on gives the same game, and
the same save played WITHOUT any window or switch ends in the same state hash.
1957 / 1836: the start date shown by the explore page, the polity tab, and no Arcadia tab.

    .venv\\Scripts\\python tools\\m5_bcd_review_smoke.py --out C:\\ets_bcd\\2035 --kernels C:\\ets_kernels
    .venv\\Scripts\\python tools\\m5_bcd_review_smoke.py --out C:\\ets_bcd\\1957 --kernels C:\\ets_kernels --scenario 1957
    .venv\\Scripts\\python tools\\m5_bcd_review_smoke.py --out C:\\ets_bcd\\2035s --no-kernels   (labelled schematic)
    .venv\\Scripts\\python tools\\m5_bcd_review_smoke.py --out C:\\ets_bcd\\off --off             (nothing installed)
Linux: QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1700x1100x24" .venv/bin/python tools/m5_bcd_review_smoke.py ...
       --scale 1.25 (only where the display itself is at 100%)

Every check is printed and written to <out>/m5_bcd_review_smoke.json with the renderer name; screenshots next to it.
Exit code 0 = every check passed. Give --out a folder outside the repository.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
FLAGS = ("ETS_M5B_ARCADIA_FLOW", "ETS_M5C_POLITY_FOUNDATION", "EARTHTOSPACE_ENGINE1")
KERNELS = "EARTHTOSPACE_SKY_KERNEL_DIR"
PLAYER = {"2035": "EUR", "1957": "USA", "1836": "PRU"}


def load_without_switches(save: Path):
    """The save opened without a window and with every switch off (this process only)."""
    from game.core.persistence import load_simulation

    kept = {k: os.environ.pop(k) for k in FLAGS if k in os.environ}
    try:
        core = load_simulation(save)
    finally:
        os.environ.update(kept)
    assert core.arcadia_flow is None
    return core


def body(a, r, win) -> None:
    import m5b_supply_ui_smoke as kit
    from smoke_1836_prussia_first_play import _rail, _state

    from game.politics import polity_foundation as pf
    from game.space import arcadia_flow as af

    r.wait(lambda: win.current_diff is not None, 120)
    win.worker.set_paused(True)
    r.pump(0.5)
    insp, pol, ctl = win.region_inspector, win.politics_panel, getattr(win, "engine1", None)
    year = int(a.scenario)

    def state_hash() -> str:
        with win.worker._core_lock:
            return _state(win).compute_state_hash()

    def tabs(t) -> list[str]:
        return [t.tabText(i) for i in range(t.count())]

    r.check("시작 연도", win.scenario_meta.start_year == year, f"{win.scenario_meta.start_year}")
    if a.off:
        d = win.current_diff
        r.check("OFF: 탭·메뉴·자료 없음", ctl is None and insp.arcadia_tab is None and pol._polity_tab is None
                and af.TAB_TITLE not in tabs(insp._tabs) and pf.TAB_TITLE not in tabs(pol._tabs)
                and d.arcadia is None and d.polity is None and "game.engine1" not in sys.modules
                and not [x for x in win.menuBar().actions() if x.objectName() == "engine1_explore"], "", r.shot(win, "off"))
        return

    d = win.current_diff
    r.check("StateDiff에 C 자료", d.polity is not None and not d.polity.error, "")
    r.check("StateDiff에 B 자료(2035만)", (d.arcadia is not None) == (year == 2035), f"{type(d.arcadia).__name__}")
    r.check("탐색 메뉴 설치", ctl is not None, "")

    def settle(max_s: float = 25.0) -> None:
        gl, n = ctl.page.gl, [0]
        tick = lambda: n.__setitem__(0, n[0] + 1)  # noqa: E731
        gl.frame_drawn.connect(tick)

        def done() -> bool:
            gl.update()
            return n[0] >= 3 and not ctl.session.nav.busy()

        r.wait(done, max_s)
        gl.frame_drawn.disconnect(tick)
        r.pump(0.1)

    def explore() -> str:
        if ctl.page is None:
            ctl.action.trigger()
            r.pump(0.2)
        settle()
        return ctl.page.lbl_date.full_text()

    def arcadia_text() -> str:
        _rail(win, "거점 상세")
        kit._select(r, win, af.BASE_CODE)
        insp.arcadia_tab.bring_to_front()
        r.pump(0.1)
        return insp.arcadia_tab.text()

    def polity_text(i: int = 0) -> str:
        _rail(win, "정치·법률")
        pol._tabs.setCurrentWidget(pol._polity_tab)
        pol._polity_tab.page_combo.setCurrentIndex(i)
        r.pump(0.1)
        return pol._polity_tab.body.toPlainText()

    # -- 1. the date shown
    h0 = state_hash()
    line = explore()
    dated = ctl.session.dated
    r.meta = {"dpr": ctl.page.gl.devicePixelRatioF(), "dated": dated, "date_line": line}
    want = line.startswith(f"하늘 {year}-01-01 ") if a.kernels else (line.startswith("도식") and f"게임 {year}년 W01" in line)
    r.check("날짜 표시", want and dated == bool(a.kernels) and ctl.counters["failed"] == 0, line, r.shot(win, "explore"))
    r.check("HUD 날짜", f"{year}년 W01" in win._lbl_date.text(), win._lbl_date.text())

    # -- 2. switching between the three screens
    bad, pages = [], len(pf.PAGES)
    for k in range(pages):
        opened = explore()
        if year == 2035 and not ("비축" in arcadia_text() and insp.arcadia_tab.shown):
            bad.append(f"arcadia {k}")
        if len(polity_text(k)) < 40:
            bad.append(f"polity {k}")
        if k in (0, 3):
            r.shot(win, f"polity_{pf.PAGES[k][0]}")
        if ctl.page is None or ctl.page.lbl_date.full_text() != opened:
            bad.append(f"explore page lost {k}")
        for b in (win._btn_layer_globe, win._btn_layer_earth):  # the game's own views, then back to the page
            b.click()
            r.pump(0.2)
        if ctl.page is not None:
            bad.append(f"explore page still open under another view {k}")
        if explore() != opened:
            bad.append(f"date changed {k}")
    r.check(f"화면 전환 {pages}회", not bad and ctl.counters["failed"] == 0, f"{bad} {ctl.counters}")
    r.check("전환만으로 게임이 바뀌지 않음", state_hash() == h0 and int(_state(win).current_week) == 0, h0[:16])
    if year == 2035:
        arcadia_text()
        r.shot(win, "arcadia")
    else:
        r.check("화성 보급 탭 안 보임", not insp.arcadia_tab.shown, "")

    # -- 3. weeks, save, load with all three open
    def day() -> date:
        return date.fromisoformat(explore().split()[1])

    first = day() if dated else None
    for _ in range(3):
        kit._step(r, win)
    d = win.current_diff
    line = explore()
    ok = (day() - first).days == 21 if dated else f"게임 {year}년 W04" in line
    r.check("3주 진행: 날짜 이동, 두 탭 자료 함께 갱신", ok and d.polity is not None and not d.polity.error
            and (year != 2035 or (d.arcadia is not None and not d.arcadia.error)), line)
    save = r.out / "bcd_w3.sgs"
    r.check("저장(버튼)", kit._save(r, win, save), save.name)
    h3, t3 = state_hash(), line
    for _ in range(a.weeks):
        kit._step(r, win)
    whole = state_hash()
    r.shot(win, "played_on")
    ok = kit._load(r, win, save)
    r.pump(0.3)
    r.check("불러오기(버튼): 상태·날짜가 저장 때로", ok and state_hash() == h3 and explore() == t3
            and ctl.counters["failed"] == 0, explore())
    d = win.current_diff
    r.check("불러온 뒤 두 탭 자료", d.polity is not None and (year != 2035 or "비축" in arcadia_text()) and len(polity_text()) > 40, "")
    for _ in range(a.weeks):
        kit._step(r, win)
    r.check("이어서 진행 = 끊김 없는 진행", state_hash() == whole, whole[:16], r.shot(win, "resumed"))

    # -- 4. the same save without window and switches (as the worker plays: player idle, AI for the others)
    core = load_without_switches(save)
    from game.ai.controller import evaluate_all_ai_countries

    me = int(win.worker.player_country_id)
    others = [c for c in range(int(core.state.country_id.shape[0])) if c != me]
    for _ in range(a.weeks):
        cmds = evaluate_all_ai_countries(core.create_snapshot(), others)
        if cmds:
            core.enqueue_commands(cmds)
        core.step_week()
    r.check("같은 저장을 창·스위치 없이 진행 = 같은 결과", core.state.compute_state_hash() == whole,
            core.state.compute_state_hash()[:16])
    r.check("창 폭 1536 이하", win.minimumSizeHint().width() <= 1536, f"{win.minimumSizeHint().width()}")
    ctl.page.btn_exit.click()
    r.pump(0.3)
    r.check("탐색 화면 닫기", ctl.page is None and ctl.counters["failed"] == 0, f"{ctl.counters}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenario", choices=sorted(PLAYER), default="2035")
    ap.add_argument("--kernels", default="", help="folder with the 4 verified JPL/NAIF files (outside the repository)")
    ap.add_argument("--no-kernels", action="store_true")
    ap.add_argument("--scale", type=float, default=0.0)
    ap.add_argument("--weeks", type=int, default=8, help="weeks played after the save")
    ap.add_argument("--off", action="store_true")
    a = ap.parse_args()
    if bool(a.kernels) == a.no_kernels and not a.off:
        ap.error("give exactly one of --kernels DIR / --no-kernels")
    for k in (*FLAGS, KERNELS):
        os.environ.pop(k, None)
    if not a.off:
        os.environ.update({k: "1" for k in FLAGS})
        if a.kernels:
            os.environ[KERNELS] = str(Path(a.kernels).resolve())
    if a.scale:
        os.environ["QT_SCALE_FACTOR"] = str(a.scale)

    from PySide6.QtWidgets import QApplication

    import build.m2_app as m2
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow
    from smoke_1836_prussia_first_play import Run

    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    runs: list = []
    name = f"scenario_{a.scenario}.json"

    def pick(dlg):
        combo = dlg._scen_combo
        combo.setCurrentIndex(next(i for i in range(combo.count()) if Path(str(combo.itemData(i))).name == name))
        rows = [dlg._list.item(i).text() for i in range(dlg._list.count())]
        dlg._list.setCurrentRow(next(i for i, t in enumerate(rows) if f"[{PLAYER[a.scenario]}]" in t))
        dlg._accept_selected()
        return CountrySelectDialog.DialogCode.Accepted

    def scripted(_app=None):
        app = QApplication.instance()
        win = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
        win.resize(1460, 900)
        r = Run(app, out, a.scenario)
        r.meta = {}
        runs.append(r)
        try:
            body(a, r, win)
        except Exception:  # noqa: BLE001 - reported as a failed check
            r.check("예외 없음", False, traceback.format_exc()[-2000:])
        win.close()
        r.pump(0.3)
        return 0

    CountrySelectDialog.exec = pick
    m2.QApplication.exec = scripted
    m2.launch_m2_app()
    r = runs[0]
    ok = bool(r.checks) and all(c["ok"] for c in r.checks)
    (out / "m5_bcd_review_smoke.json").write_text(json.dumps(
        {"ok": ok, "platform": sys.platform, "scenario": a.scenario, "off": a.off, **r.meta, "checks": r.checks},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print("PASS" if ok else "FAIL", r.meta)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
