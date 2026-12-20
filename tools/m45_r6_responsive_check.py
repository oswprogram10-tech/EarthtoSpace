"""M4-5 R6 check through the real game entry: the region edit windows while a relief re-judgment week runs
(ETS-M45-R6-UI, verification only: changes no game file).

Starts the game the way the player does (``build/m2_app.py`` -> ``launch_m2_app``: start dialog, main window with its
running worker thread), with the relief pilot switched on, 1836 / Prussia. Prussia orders 3,000 relief grain with
1,000 a week in week 8 (the Windows review case); the week-11 tick then runs the supply-protection projections (about
a second). That week is started with the window's own 1x button and, while it runs, the player presses ⏸ and then
이름 변경 / 주 분할, or picks another region. Each press is timed until the window is shown, together with the time
spent waiting for the simulation lock (``SimWorker.read_snapshot``) and whether the week was still running when the
window appeared.

    python tools/m45_r6_responsive_check.py              (Windows: .venv\\Scripts\\python ...)
    python tools/m45_r6_responsive_check.py --measure    (timings only; also runs on a build without the R6 fix)

Checks (without --measure):
  1. 이름 변경 / 주 분할 / another region open while the week still runs, without reading the simulation state
     (no lock wait); ⏸ answers at once
  2. the rename sent from that window (permanent region uid and the name the player saw, from the completed screen)
     is applied in the next week, and the game equals the engine alone playing the same weeks with that command
  3. the same for a split (provinces listed from the completed screen)
  4. a rename window opened on one save, another save loaded where the region has another name, then sent: dropped
     by the worker before the engine (R7: older load generation), the loaded game runs as with no input
  5. another country's region: both buttons off with the owner reason, no window opens

Exit code 0 = every check passed (with --measure: the timings were taken).
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from game.core.engine import SimulationCore  # noqa: E402,F401  (import order: engine before relief_pilot)
from game.economy import relief_pilot as R  # noqa: E402

os.environ[R.ENV_FLAG] = "1"

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton  # noqa: E402

import build.m2_app as m2  # noqa: E402
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import RenameRegionCommand, SplitRegionCommand  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation  # noqa: E402
from game.ui.country_select import CountrySelectDialog  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402

MEASURE = "--measure" in sys.argv
REPEAT = 3
RESULTS: list[tuple[str, bool, str]] = []
TIMES: dict[str, list[tuple[float, float, bool]]] = {}


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)


def _pick_1836_prussia(self) -> int:
    for i in range(self._scen_combo.count()):
        if Path(self._scen_combo.itemData(i)).name == "scenario_1836.json":
            self._scen_combo.setCurrentIndex(i)
    for i in range(self._list.count()):
        if self._list.item(i).text().startswith("[PRU]"):
            self._list.setCurrentRow(i)
    self._accept_selected()
    return int(CountrySelectDialog.DialogCode.Accepted)


def driver(app: QApplication, tmp: Path) -> None:
    win = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
    wk = win.worker
    ri = win.region_inspector
    buttons = {b.text(): b for b in win.findChildren(QPushButton)}
    ev = {"saved": [], "loaded": [], "failed": []}
    wk.save_finished.connect(ev["saved"].append)
    wk.load_finished.connect(ev["loaded"].append)
    wk.load_failed.connect(ev["failed"].append)
    QMessageBox.warning = staticmethod(lambda *a, **k: None)

    # every read of the simulation state by the window: count and time spent (waiting for the lock included)
    reads = {"n": 0, "ms": 0.0}
    plain_read = wk.read_snapshot

    def counted_read():
        t = time.perf_counter()
        try:
            return plain_read()
        finally:
            if threading.current_thread() is threading.main_thread():
                reads["n"] += 1
                reads["ms"] += (time.perf_counter() - t) * 1000.0

    wk.read_snapshot = counted_read

    def pump(cond, secs=180.0) -> None:
        t = time.monotonic()
        while not cond():
            app.processEvents()
            time.sleep(0.005)
            if time.monotonic() - t > secs:
                raise TimeoutError("the game did not answer in time")

    def lock_held() -> bool:
        if wk._core_lock.acquire(blocking=False):
            wk._core_lock.release()
            return False
        return True

    def settle() -> None:
        t = time.monotonic()
        while time.monotonic() - t < 0.3:
            app.processEvents()
            time.sleep(0.01)
        with wk._core_lock:
            pass
        app.processEvents()

    def week() -> int:
        with wk._core_lock:
            return int(wk._core.state.current_week)

    def step(n: int = 1) -> None:
        for _ in range(n):
            w0 = week()
            wk.request_step_once()
            pump(lambda: week() >= w0 + 1)
        settle()

    def save(name: str) -> Path:
        p = tmp / name
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(p), ""))
        n = len(ev["saved"])
        buttons["저장"].click()
        pump(lambda: len(ev["saved"]) > n)
        return Path(ev["saved"][-1])

    def load(p: Path) -> None:
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(p), ""))
        n_ok, n_bad = len(ev["loaded"]), len(ev["failed"])
        buttons["불러오기"].click()
        pump(lambda: len(ev["loaded"]) > n_ok or len(ev["failed"]) > n_bad)
        settle()
        if len(ev["loaded"]) <= n_ok:
            raise RuntimeError(f"load of {p.name} failed")

    def state_call(fn):
        with wk._core_lock:
            return fn(wk._core.state)

    def select(rid: int) -> None:
        win._on_region_selected(int(rid))
        app.processEvents()

    def control_hash(p: Path, weeks_cmds: list[list]) -> str:
        """The save loaded and played by the engine alone: one entry per week, the player's commands of that week
        first (as the worker queues them), then the AI of the other countries."""
        core = load_simulation(p, experiment=context_of(wk._core))
        pc = int(core.player_country_id)
        core.set_player_country(pc)
        for cmds in weeks_cmds:
            if cmds:
                core.enqueue_commands(list(cmds))
            st = core.state
            ai = evaluate_all_ai_countries(core.create_snapshot(),
                                           [c for c in range(int(st.country_id.shape[0])) if c != pc])
            if ai:
                core.enqueue_commands(ai)
            core.step_week()
        return core.state.compute_state_hash()

    def game_hash() -> str:
        return state_call(lambda st: st.compute_state_hash())

    def heavy_week(action, label: str):
        """Start the re-judgment week with 1x; while it runs press ⏸, then do ``action`` and time it."""
        w0 = week()
        buttons["1x"].click()
        pump(lambda: lock_held() or week() > w0, secs=60.0)
        time.sleep(0.05)
        running_before = lock_held()
        t = time.perf_counter()
        QTest.mouseClick(buttons["⏸"], Qt.MouseButton.LeftButton)
        pause_ms = (time.perf_counter() - t) * 1000.0
        TIMES.setdefault("⏸ (일시정지)", []).append((pause_ms, 0.0, running_before))
        reads["n"], reads["ms"] = 0, 0.0
        t = time.perf_counter()
        out = action()
        ms = (time.perf_counter() - t) * 1000.0
        still = lock_held()
        TIMES.setdefault(label, []).append((ms, reads["ms"], still))
        n_reads = reads["n"]
        pump(lambda: not lock_held() and week() >= w0 + 1, secs=120.0)
        settle()
        return out, ms, n_reads, still, running_before, week() - w0

    def press(btn) -> None:
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)

    try:
        pump(lambda: ri._diff is not None)
        pru = state_call(lambda st: list(st.country_idx_to_code).index("PRU"))
        posen = state_call(lambda st: list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE))
        posen_uid = state_call(lambda st: int(st.region_uid[posen]))

        def own_land_with(n_min: int, skip: set[int]):
            def f(st):
                for r in range(int(st.region_id.shape[0])):
                    if r in skip or int(st.region_owner_country_id[r]) != pru or int(st.region_node_type[r]) != 0:
                        continue
                    if int((st.province_region_id == r).sum()) >= n_min:
                        return r
                return -1
            return state_call(f)

        split_r = own_land_with(2, {posen})
        other_r = own_land_with(1, {posen, split_r})
        foreign_r = state_call(lambda st: next(r for r in range(int(st.region_id.shape[0]))
                                               if int(st.region_owner_country_id[r]) not in (pru, -1)
                                               and int(st.region_node_type[r]) == 0))
        step(8 - week())
        select(posen)
        ri._relief_qty.setValue(3000.0)
        ri._relief_cap.setValue(1000.0)
        ri._btn_relief_order.click()
        step(3)
        check("setup: week 11, Prussia's relief order open", week() == 11
              and len(state_call(lambda st: st.m45_relief["orders"])) == 1, f"week {week()}")
        w11 = save("W11.sgs")

        # --- timings: rename, split, another region, each while the re-judgment week runs
        for i in range(REPEAT):
            load(w11)
            select(posen)
            if ri.rename_dialog is not None:
                ri.rename_dialog.reject()
            heavy_week(lambda: (press(ri._btn_rename), pump(lambda: ri.rename_dialog is not None
                                                            and ri.rename_dialog.isVisible())),
                       "이름 변경 창")
            ri.rename_dialog.reject()
            app.processEvents()
        for i in range(REPEAT):
            load(w11)
            select(split_r)
            heavy_week(lambda: (press(ri._btn_split), pump(lambda: ri.split_dialog is not None
                                                           and ri.split_dialog.isVisible())),
                       "주 분할 창")
            ri.split_dialog.reject()
            app.processEvents()
        for i in range(REPEAT):
            load(w11)
            select(posen)
            heavy_week(lambda: select(other_r), "다른 주 선택(편집 버튼 갱신)")

        print("\n시간 (ms): 누름부터 창 표시까지 / 그중 상태 잠금 대기 / 창이 뜰 때 주간 계산이 아직 진행 중이었나")
        for label, rows in TIMES.items():
            print(f"  {label}: " + ", ".join(f"{ms:.0f}/{wait:.0f}/{'진행중' if run else '끝남'}"
                                             for ms, wait, run in rows))
        if MEASURE:
            check("timings taken", True)
            return

        for label in ("이름 변경 창", "주 분할 창", "다른 주 선택(편집 버튼 갱신)"):
            rows = TIMES[label]
            check(f"1. {label}: shown while the week still runs, no lock wait",
                  all(run and wait == 0.0 for _ms, wait, run in rows),
                  "ms " + ", ".join(f"{ms:.0f}" for ms, _w, _r in rows))
        check("1. ⏸ answers at once", all(ms < 200.0 for ms, _w, _r in TIMES["⏸ (일시정지)"]),
              "ms " + ", ".join(f"{ms:.0f}" for ms, _w, _r in TIMES["⏸ (일시정지)"]))

        # --- 2. rename from the window opened during the week
        load(w11)
        select(posen)
        _o, _ms, n_reads, still, _rb, adv = heavy_week(lambda: press(ri._btn_rename), "rename-run")
        dlg = ri.rename_dialog
        sent = []
        ri.command_emitted.connect(sent.append)
        dlg.set_name("포젠 구호지")
        press(dlg._run)
        ri.command_emitted.disconnect(sent.append)
        cmd = sent[-1] if sent else None
        expected_name = state_call(lambda st: str(st.region_display_names[posen]))
        check("2. rename window: Posen's permanent uid and the name the player saw, from the completed screen",
              isinstance(cmd, RenameRegionCommand) and cmd.region_uid == posen_uid and cmd.expected_name == expected_name
              and cmd.country_id == pru and n_reads == 0 and still and adv == 1,
              f"uid {getattr(cmd, 'region_uid', None)}, expected '{getattr(cmd, 'expected_name', None)}', reads {n_reads}")
        step(1)
        name_now = state_call(lambda st: str(st.region_display_names[posen]))
        ctl = control_hash(w11, [[], [cmd]])
        check("2. rename applied in the next week, game equals the engine alone with that command",
              name_now == "포젠 구호지" and game_hash() == ctl, f"name '{name_now}'")
        renamed = save("RENAMED.sgs")

        # --- 3. split from the window opened during the week. A split the engine allows when the command arrives
        # (its own checks refuse a region with cargo or trade routes on it): found on the engine alone, one week on.
        from game.geo.region_edit import check_split

        ahead = load_simulation(w11, experiment=context_of(wk._core))
        ahead.set_player_country(pru)
        ai = evaluate_all_ai_countries(ahead.create_snapshot(),
                                       [c for c in range(int(ahead.state.country_id.shape[0])) if c != pru])
        if ai:
            ahead.enqueue_commands(ai)
        ahead.step_week()
        a_st = ahead.state
        split_ok_r, split_u = -1, -1
        for r in range(int(a_st.region_id.shape[0])):
            if r == posen or int(a_st.region_owner_country_id[r]) != pru or int(a_st.region_node_type[r]) != 0:
                continue
            own_p = tuple(int(a_st.province_uid[i]) for i in np.flatnonzero(a_st.province_region_id == r))
            for u in own_p if len(own_p) >= 2 else ():
                if check_split(a_st, SplitRegionCommand(pru, int(a_st.region_uid[r]), (u,), own_p), pru).ok:
                    split_ok_r, split_u = r, u
                    break
            if split_ok_r >= 0:
                break
        check("3. setup: a Prussian region the engine lets the player split in week 12", split_ok_r >= 0,
              f"region row {split_ok_r}, province {split_u}")
        load(w11)
        select(split_ok_r)
        _o, _ms, n_reads, still, _rb, adv = heavy_week(lambda: press(ri._btn_split), "split-run")
        sdlg = ri.split_dialog
        provs_state = state_call(lambda st: tuple(int(st.province_uid[i])
                                                  for i in range(int(st.province_uid.shape[0]))
                                                  if int(st.province_region_id[i]) == split_ok_r))
        sdlg.toggle_province(split_u)
        sent = []
        ri.command_emitted.connect(sent.append)
        press(sdlg._run)
        ri.command_emitted.disconnect(sent.append)
        scmd = sent[-1] if sent else None
        n_r0 = state_call(lambda st: int(st.region_id.shape[0]))
        check("3. split window: provinces listed from the completed screen equal the state's",
              isinstance(scmd, SplitRegionCommand) and tuple(scmd.expected_province_uids) == provs_state
              and n_reads == 0 and still, f"{len(provs_state)} provinces, reads {n_reads}")
        step(1)
        n_r1 = state_call(lambda st: int(st.region_id.shape[0]))
        why = [f"{v.code} {v.detail}" for c, v in wk._core.last_region_edit_verdicts if c == scmd]
        ctl = control_hash(w11, [[], [scmd]])
        check("3. split applied in the next week, game equals the engine alone with that command",
              n_r1 == n_r0 + 1 and game_hash() == ctl, f"regions {n_r0} -> {n_r1}" + (f", refused: {why[0]}" if why else ""))

        # --- 4. a rename window from another save
        load(w11)
        select(posen)
        press(ri._btn_rename)
        dlg = ri.rename_dialog
        load(renamed)
        sent = []
        ri.command_emitted.connect(sent.append)
        dlg.set_name("다른 이름")
        press(dlg._run)
        ri.command_emitted.disconnect(sent.append)
        msgs: list = []
        wk.status_message.connect(msgs.append)
        step(1)
        wk.status_message.disconnect(msgs.append)
        name_now = state_call(lambda st: str(st.region_display_names[posen]))
        refused = [v for c, v in wk._core.last_region_edit_verdicts if c in sent]
        dropped = any("주 편집" in m and "적용하지 않았습니다" in m for m in msgs)
        # ETS-M45-R7-LOAD-BOUNDARY: the request from the replaced save no longer reaches the engine (whose own
        # STALE_SELECTION refusal caught only this different-name case): the worker drops it after the load
        check("4. rename window from save A sent after save B (other name) was loaded: dropped before the engine, "
              "B plays as with no input",
              name_now == "포젠 구호지" and game_hash() == control_hash(renamed, [[]]) and dropped and not refused,
              f"name '{name_now}', drop reported {dropped}, engine verdict {refused[0].code if refused else None}")

        # --- 5. another country's region
        select(foreign_r)
        check("5. another country's region: both buttons off with the owner reason, no window",
              not ri.split_enabled and not ri.rename_enabled and "소유" in ri.edit_reason_text
              and ri.open_rename_dialog() is None and ri.open_split_dialog() is None, ri.edit_reason_text)
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        check("driver ran to the end", False, f"{type(exc).__name__}: {exc}")
    finally:
        win.close()
        app.quit()


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    tmp = Path(tempfile.mkdtemp(prefix="m45_r6_"))
    CountrySelectDialog.exec = _pick_1836_prussia
    QTimer.singleShot(0, lambda: driver(app, tmp))
    m2.launch_m2_app()
    ok = bool(RESULTS) and all(r[1] for r in RESULTS)
    print(("ALL R6 CHECKS PASSED" if not MEASURE else "R6 TIMINGS TAKEN") if ok else "R6 CHECKS FAILED",
          f"(saves in {tmp})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
