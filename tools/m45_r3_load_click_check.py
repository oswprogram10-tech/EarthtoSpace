"""M4-5 R3/R4 check through the real game entry (ETS-M45-CIVIL-CLOSEOUT-R3/-R4, verification only: changes no game file).

Starts the game the way the player does (``build/m2_app.py`` -> ``launch_m2_app``: scenario and country dialog,
main window with its running worker thread), with the relief pilot switched on, picks 1836 / Prussia in the start
dialog and then presses the window's own buttons: speed (5x, pause), 저장, 불러오기 and the relief tab's order and
cancel. File dialogs are answered with paths in a temporary folder; the failed-load warning is recorded instead of
waiting for a click. The checks read the running game's state.

Cases (Codex Windows review, M4-5 R3):
  1. cancel clicked on save A's open order 1, save B (a different order 1) loaded before the next tick:
     B's order stays open, its commitment stays, B runs exactly as B loaded and played with no click
  2. order clicked on save E's screen, an empty save loaded before the next tick: nothing is ordered there
  3. cancel clicked on A, a broken file loaded (fails): A's cancel is still applied to A
  4. control: on B's own screen after the load, cancel works
  R4 (a real Qt mouse press on save A's screen, the load of B through 불러오기, the release at the same spot on B's
  screen; the Windows 125% review of 65cef73):
  5. cancel pressed on A, released on B: nothing sent, B's order 1 stays open, B runs as with no input
  6. order pressed on E, released on the loaded empty save: nothing ordered
  7. cancel pressed on A, B shown, pointer leaves and comes back, released: nothing sent
  8. after the cancelled input, a new click on B's screen acts

    python tools/m45_r3_load_click_check.py          (Windows: .venv\\Scripts\\python ...)
    python tools/m45_r3_load_click_check.py --off-starts

``--off-starts`` (ETS-M45-CIVIL-CLOSEOUT-R5-PERF): the three ordinary starts with the relief pilot OFF (environment
flag removed), each in its own process through the same real entry: 1836, 1957 and 2035 with the start dialog's
first country, 5x for a few weeks, then pause. Checks: no relief tab, no relief block in the state, the weeks
advanced, and the game equals the engine alone playing the same weeks (same scenario, player and AI).

Exit code 0 = every check passed.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from game.core.engine import SimulationCore  # noqa: E402,F401  (import order: engine before relief_pilot)
from game.economy import relief_pilot as R  # noqa: E402

OFF_START = "--off-start" in sys.argv  # this process plays one ordinary start with the relief pilot OFF
if OFF_START:
    os.environ.pop(R.ENV_FLAG, None)
else:
    os.environ[R.ENV_FLAG] = "1"

from PySide6.QtCore import QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton  # noqa: E402

import build.m2_app as m2  # noqa: E402
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation  # noqa: E402
from game.ui.country_select import CountrySelectDialog  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)


def _pick_1836_prussia(self) -> int:
    """The start dialog as the player uses it: the 1836 scenario, then Prussia, then 캠페인 시작."""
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
    ev = {"saved": [], "loaded": [], "failed": [], "msgs": [], "warned": []}
    wk.save_finished.connect(ev["saved"].append)
    wk.load_finished.connect(ev["loaded"].append)
    wk.load_failed.connect(ev["failed"].append)
    wk.status_message.connect(ev["msgs"].append)
    QMessageBox.warning = staticmethod(lambda *a, **k: ev["warned"].append(a[2] if len(a) > 2 else ""))

    def pump(cond, secs=120.0) -> None:
        t = time.monotonic()
        while not cond():
            app.processEvents()
            time.sleep(0.02)
            if time.monotonic() - t > secs:
                raise TimeoutError("the game did not answer in time")

    def settle() -> None:  # paused: let a tick that already started finish
        t = time.monotonic()
        while time.monotonic() - t < 0.4:
            app.processEvents()
            time.sleep(0.02)
        with wk._core_lock:
            pass
        app.processEvents()

    def week() -> int:
        with wk._core_lock:
            return int(wk._core.state.current_week)

    def run_weeks(n: int) -> None:
        w0 = week()
        buttons["5x"].click()
        pump(lambda: week() >= w0 + n)
        buttons["⏸"].click()
        settle()

    def save(name: str) -> Path:
        p = tmp / name
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(p), ""))
        n = len(ev["saved"])
        buttons["저장"].click()
        pump(lambda: len(ev["saved"]) > n)
        return Path(ev["saved"][-1])

    def load(p: Path, ok: bool = True) -> None:
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(p), ""))
        n_ok, n_bad = len(ev["loaded"]), len(ev["failed"])
        buttons["불러오기"].click()
        pump(lambda: len(ev["loaded"]) > n_ok or len(ev["failed"]) > n_bad)
        settle()
        if (len(ev["loaded"]) > n_ok) != ok:
            raise RuntimeError(f"load of {p.name}: expected {'success' if ok else 'failure'}")

    def posen() -> None:
        with wk._core_lock:
            r = list(wk._core.state.region_idx_to_code).index(R.DISASTER_REGION_CODE)
        ri.set_selected_region(r)
        app.processEvents()

    def order(qty: float, cap: float) -> None:
        posen()
        ri._relief_qty.setValue(qty)
        ri._relief_cap.setValue(cap)
        ri._btn_relief_order.click()

    def orders():
        with wk._core_lock:
            return [dict(o) for o in wk._core.state.m45_relief["orders"]]

    def control_hash(p: Path, weeks: int) -> str:
        """The save loaded and played the same number of weeks with nothing clicked (AI for the other countries)."""
        core = load_simulation(p, experiment=context_of(wk._core))
        pc = int(core.player_country_id)
        core.set_player_country(pc)
        for _ in range(weeks):
            st = core.state
            cmds = evaluate_all_ai_countries(core.create_snapshot(),
                                             [c for c in range(int(st.country_id.shape[0])) if c != pc])
            if cmds:
                core.enqueue_commands(cmds)
            core.step_week()
        return core.state.compute_state_hash()

    def game_hash() -> str:
        with wk._core_lock:
            return wk._core.state.compute_state_hash()

    try:
        pump(lambda: ri._diff is not None)
        posen()
        check("start: 1836 Prussia, relief tab shown (pilot on)", ri.relief_tab_visible(), f"week {week()}")
        save_e = save("E.sgs")
        order(3000.0, 1000.0)
        run_weeks(3)
        save_a = save("A.sgs")
        load(save_e)
        order(10000.0, 2000.0)
        run_weeks(2)
        save_b = save("B.sgs")
        broken = tmp / "broken.sgs"
        broken.write_bytes(b"not a save")
        with wk._core_lock:
            b_out = R.outstanding(wk._core.state)

        # 1. cancel on A, then B loaded before the next tick
        load(save_a)
        posen()
        a_ids = [o["id"] for o in orders()]
        check("A: order 1 open, cancel enabled", a_ids == [1] and ri.relief_actions_enabled[1])
        ri._btn_relief_cancel.click()
        load(save_b)
        wb = week()
        run_weeks(1)
        ob = orders()[0]
        n = week() - wb
        check("1. B's order 1 not cancelled by A's click", ob["dispatch_open"] and ob["close_reason"] != "CANCELLED",
              f"qty {ob['qty']:g}, close_reason {ob['close_reason']!r}")
        with wk._core_lock:
            out_now = R.outstanding(wk._core.state)
        check("1. B runs exactly as B with no click", game_hash() == control_hash(save_b, n),
              f"{n} week(s); commitment at save {b_out:,.2f}, now {out_now:,.2f}")
        check("1. the dropped click is reported", any("구호 발주·취소 1건은 적용하지 않았습니다" in m for m in ev["msgs"]))

        # 4. control: B's own cancel works
        posen()
        ri._btn_relief_cancel.click()
        run_weeks(1)
        ob = orders()[0]
        check("4. cancel on B's own screen is applied", not ob["dispatch_open"] and ob["close_reason"] == "CANCELLED")

        # 2. order on E, then an empty save loaded before the next tick
        load(save_e)
        order(3000.0, 1000.0)
        load(save_e)
        we = week()
        run_weeks(1)
        check("2. no order placed in the loaded empty save", orders() == [])
        check("2. it runs exactly as with no click", game_hash() == control_hash(save_e, week() - we))

        # 3. cancel on A, then a failed load: A's own click still applies
        load(save_a)
        posen()
        ri._btn_relief_cancel.click()
        load(broken, ok=False)
        run_weeks(1)
        oa = orders()[0]
        check("3. failed load: A's cancel still applied to A", not oa["dispatch_open"] and oa["close_reason"] == "CANCELLED",
              f"warning shown: {bool(ev['warned'])}")
        with wk._core_lock:
            check("relief books consistent", R.errors(wk._core.state) == [])

        # R4: one input that spans the load (press on the old screen, release on the new one, same spot)
        sent: list = []
        ri.command_emitted.connect(sent.append)

        def press_load_release(btn, target: Path, leave_and_return: bool = False) -> None:
            ri._tabs.setCurrentIndex(ri._relief_tab_index)
            app.processEvents()
            pos = btn.rect().center()
            QTest.mousePress(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
            load(target)
            ri._tabs.setCurrentIndex(ri._relief_tab_index)
            app.processEvents()
            if leave_and_return:
                QTest.mouseMove(btn, QPoint(-20, -20))
                QTest.mouseMove(btn, pos)
            QTest.mouseRelease(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
            app.processEvents()

        load(save_a)
        posen()
        sent.clear()
        press_load_release(ri._btn_relief_cancel, save_b)
        wb = week()
        check("5. cancel pressed on A, released on B: nothing sent", sent == [], f"sent {sent}")
        run_weeks(1)
        ob = orders()[0]
        check("5. B's order 1 stays open", ob["dispatch_open"] and ob["close_reason"] != "CANCELLED",
              f"qty {ob['qty']:g}, close_reason {ob['close_reason']!r}")
        check("5. B runs exactly as with no input", game_hash() == control_hash(save_b, week() - wb))

        load(save_e)
        posen()
        ri._relief_qty.setValue(3000.0)
        ri._relief_cap.setValue(1000.0)
        sent.clear()
        press_load_release(ri._btn_relief_order, save_e)
        we = week()
        check("6. order pressed on E, released on the loaded empty save: nothing sent", sent == [], f"sent {sent}")
        run_weeks(1)
        check("6. nothing ordered, runs as with no input",
              orders() == [] and game_hash() == control_hash(save_e, week() - we))

        load(save_a)
        posen()
        sent.clear()
        press_load_release(ri._btn_relief_cancel, save_b, leave_and_return=True)
        check("7. pressed on A, left and re-entered on B, released: nothing sent", sent == [], f"sent {sent}")

        posen()
        ri._tabs.setCurrentIndex(ri._relief_tab_index)
        app.processEvents()
        QTest.mouseClick(ri._btn_relief_cancel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         ri._btn_relief_cancel.rect().center())
        run_weeks(1)
        ob = orders()[0]
        check("8. a new click on B's screen acts", len(sent) == 1 and not ob["dispatch_open"]
              and ob["close_reason"] == "CANCELLED", f"sent {len(sent)}")
        with wk._core_lock:
            check("relief books consistent (R4)", R.errors(wk._core.state) == [])
    except Exception as exc:  # report, never hang
        check("driver", False, f"{type(exc).__name__}: {exc}")
    finally:
        app.quit()


def _off_driver(app: QApplication, scenario: str, dlg_box: list) -> None:
    win = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
    wk = win.worker
    ri = win.region_inspector
    buttons = {b.text(): b for b in win.findChildren(QPushButton)}

    def pump(cond, secs=300.0) -> None:
        t = time.monotonic()
        while not cond():
            app.processEvents()
            time.sleep(0.02)
            if time.monotonic() - t > secs:
                raise TimeoutError("the game did not answer in time")

    def week() -> int:
        with wk._core_lock:
            return int(wk._core.state.current_week)

    try:
        pump(lambda: ri._diff is not None)
        dlg = dlg_box[0]
        w0 = week()
        check(f"{scenario}: started OFF, no relief tab", not ri.relief_tab_visible() and getattr(ri._diff, "relief", None) is None)
        buttons["5x"].click()
        pump(lambda: week() >= w0 + 3)
        buttons["⏸"].click()
        t = time.monotonic()
        while time.monotonic() - t < 0.5:
            app.processEvents()
            time.sleep(0.02)
        with wk._core_lock:
            st = wk._core.state
            n = int(st.current_week) - w0
            h = st.compute_state_hash()
            relief_block = bool(st.m45_relief)
            pc = int(wk.player_country_id)
        check(f"{scenario}: weeks advanced, still no relief block", n >= 3 and not relief_block, f"{n} weeks")
        core = SimulationCore.load_scenario(str(dlg.selected_scenario_path), m3_override=dlg.enable_m3)
        for _ in range(w0):
            core.step_week()
        for _ in range(n):
            core.set_player_country(pc)
            cs = core.state
            cmds = evaluate_all_ai_countries(core.create_snapshot(),
                                             [c for c in range(int(cs.country_id.shape[0])) if c != pc])
            if cmds:
                core.enqueue_commands(cmds)
            core.step_week()
        check(f"{scenario}: the window's game equals the engine alone", core.state.compute_state_hash() == h,
              f"player row {pc}")
    except Exception as exc:  # report, never hang
        check(f"{scenario}: driver", False, f"{type(exc).__name__}: {exc}")
    finally:
        app.quit()


def off_start_main(scenario: str) -> int:
    """One ordinary start (relief pilot OFF) through the real entry; this process only."""
    app = QApplication.instance() or QApplication(sys.argv)
    dlg_box: list = []

    def pick(self) -> int:
        for i in range(self._scen_combo.count()):
            if Path(self._scen_combo.itemData(i)).name == scenario:
                self._scen_combo.setCurrentIndex(i)
        self._list.setCurrentRow(0)
        self._accept_selected()
        dlg_box.append(self)
        return int(CountrySelectDialog.DialogCode.Accepted)

    CountrySelectDialog.exec = pick
    QTimer.singleShot(0, lambda: _off_driver(app, scenario, dlg_box))
    m2.launch_m2_app()
    return 0 if RESULTS and all(r[1] for r in RESULTS) else 1


def off_starts_main() -> int:
    import subprocess

    ok = True
    for sc in ("scenario_1836.json", "scenario_1957.json", "scenario_2035.json"):
        env = {k: v for k, v in os.environ.items() if k != R.ENV_FLAG}
        p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--off-start", sc], env=env,
                           capture_output=True, text=True)
        for line in p.stdout.splitlines():
            if line.startswith(("PASS", "FAIL")):
                print(line, flush=True)
        ok = ok and p.returncode == 0
    print("ALL OFF-START CHECKS PASSED" if ok else "OFF-START CHECKS FAILED")
    return 0 if ok else 1


def main() -> int:
    if OFF_START:
        return off_start_main(sys.argv[sys.argv.index("--off-start") + 1])
    if "--off-starts" in sys.argv:
        return off_starts_main()
    app = QApplication.instance() or QApplication(sys.argv)
    tmp = Path(tempfile.mkdtemp(prefix="m45_r3_"))
    CountrySelectDialog.exec = _pick_1836_prussia
    QTimer.singleShot(0, lambda: driver(app, tmp))
    m2.launch_m2_app()
    ok = bool(RESULTS) and all(r[1] for r in RESULTS)
    print("ALL R3/R4 CHECKS PASSED" if ok else "R3/R4 CHECKS FAILED", f"(saves in {tmp})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
