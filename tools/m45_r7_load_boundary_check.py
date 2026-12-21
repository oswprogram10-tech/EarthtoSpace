"""M4-5 R7 check through the real game entry: region edit requests across a load (ETS-M45-R7-LOAD-BOUNDARY,
verification only: changes no game file).

Starts the game the way the player does (``build/m2_app.py`` -> ``launch_m2_app``: start dialog, main window with its
running worker thread), with the relief pilot switched on, 1836 / Prussia. Two test saves are made in a temporary
folder by the game itself (the player's own saves are never read): A (week 2) and B (week 4, a relief order placed in
between) — two different games whose regions keep the same permanent uid, name and provinces. Then, with the window's
own buttons (저장, 불러오기, 이름 변경, 주 분할, the windows' run buttons):

  1. rename window opened on A, B loaded, run pressed           -> must not rename B
  2. split window opened on A, B loaded, run pressed            -> must not split B
  3. rename sent on A (queued, paused), B loaded before the week -> must not rename B
  4. split sent on A (queued), B loaded                          -> must not split B
  5. rename window opened on A, a broken file fails to load, run -> renames A (the failed load replaces nothing)
  6. split sent on A (queued), a broken file fails to load       -> splits A
  7. on B's own screen after the load, rename and split work
  8. opening every window read no simulation state (no lock wait)

Each case compares the game with the engine alone playing the same save one week (with the edit for 5-7).

    python tools/m45_r7_load_boundary_check.py              (Windows: .venv\\Scripts\\python ...)
    python tools/m45_r7_load_boundary_check.py --report     (prints what happened, no pass/fail: for a build
                                                             before the fix, e.g. R6 229f58c)

Exit code 0 = every check passed (with --report: the run finished).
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
from game.core.commands import SplitRegionCommand  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation  # noqa: E402
from game.geo.region_edit import check_split  # noqa: E402
from game.ui.country_select import CountrySelectDialog  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402

REPORT = "--report" in sys.argv
RESULTS: list[tuple[str, bool, str]] = []
NEW_NAME = "R7 시험 이름"


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    tag = "INFO " if REPORT else ("PASS " if ok else "FAIL ")
    print(tag + name + (f"  ({detail})" if detail else ""), flush=True)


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
    ev = {"saved": [], "loaded": [], "failed": [], "msgs": []}
    wk.save_finished.connect(ev["saved"].append)
    wk.load_finished.connect(ev["loaded"].append)
    wk.load_failed.connect(ev["failed"].append)
    wk.status_message.connect(ev["msgs"].append)
    QMessageBox.warning = staticmethod(lambda *a, **k: None)  # the failed-load warning is modal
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
    opened: list[tuple[str, int, float]] = []

    def pump(cond, secs=180.0) -> None:
        t = time.monotonic()
        while not cond():
            app.processEvents()
            time.sleep(0.01)
            if time.monotonic() - t > secs:
                raise TimeoutError("the game did not answer in time")

    def settle() -> None:
        t = time.monotonic()
        while time.monotonic() - t < 0.3:
            app.processEvents()
            time.sleep(0.01)
        with wk._core_lock:
            pass
        app.processEvents()

    def state_call(fn):
        with wk._core_lock:
            return fn(wk._core.state)

    def week() -> int:
        return state_call(lambda st: int(st.current_week))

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

    def load(p: Path, ok: bool = True) -> None:
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(p), ""))
        n_ok, n_bad = len(ev["loaded"]), len(ev["failed"])
        buttons["불러오기"].click()
        pump(lambda: len(ev["loaded"]) > n_ok or len(ev["failed"]) > n_bad)
        settle()
        if (len(ev["loaded"]) > n_ok) != ok:
            raise RuntimeError(f"load of {p.name}: expected {'success' if ok else 'failure'}")

    def press(btn) -> None:
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
        app.processEvents()

    def select(rid: int) -> None:
        win._on_region_selected(int(rid))
        app.processEvents()

    def open_window(kind: str):
        """Press 이름 변경 / 주 분할 on the shown screen (Posen / the split region), fill it in; returns the window."""
        select(posen if kind == "rename" else split_r)
        reads["n"], reads["ms"] = 0, 0.0
        t = time.perf_counter()
        if kind == "rename":
            press(ri._btn_rename)
            dlg = ri.rename_dialog
        else:
            press(ri._btn_split)
            dlg = ri.split_dialog
        opened.append((kind, reads["n"], (time.perf_counter() - t) * 1000.0))
        if dlg is None:
            raise RuntimeError(f"the {kind} window did not open")
        if kind == "rename":
            dlg.set_name(NEW_NAME)
        else:
            dlg.toggle_province(split_u)
        return dlg

    def run(dlg) -> None:
        press(dlg._run)

    def control_hash(p: Path, cmds: list) -> str:
        core = load_simulation(p, experiment=context_of(wk._core))
        pc = int(core.player_country_id)
        core.set_player_country(pc)
        if cmds:
            core.enqueue_commands(list(cmds))
        st = core.state
        ai = evaluate_all_ai_countries(core.create_snapshot(),
                                       [c for c in range(int(st.country_id.shape[0])) if c != pc])
        if ai:
            core.enqueue_commands(ai)
        core.step_week()
        return core.state.compute_state_hash()

    def outcome() -> tuple[bool, bool, str]:
        return state_call(lambda st: (NEW_NAME in st.region_display_names,
                                      int(st.region_id.shape[0]) > n_regions, st.compute_state_hash()))

    def sent_of(fn) -> list:
        got: list = []
        ri.command_emitted.connect(got.append)
        try:
            fn()
        finally:
            ri.command_emitted.disconnect(got.append)
        return got

    try:
        pump(lambda: ri._diff is not None)
        pru = state_call(lambda st: list(st.country_idx_to_code).index("PRU"))
        posen = state_call(lambda st: list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE))
        n_regions = state_call(lambda st: int(st.region_id.shape[0]))
        step(2)
        save_a = save("A.sgs")
        select(posen)
        ri._relief_qty.setValue(10000.0)
        ri._relief_cap.setValue(2000.0)
        ri._btn_relief_order.click()
        step(2)
        save_b = save("B.sgs")
        broken = tmp / "broken.sgs"
        broken.write_bytes(b"not a save")
        a = load_simulation(save_a, experiment=context_of(wk._core)).state
        b = load_simulation(save_b, experiment=context_of(wk._core)).state
        split_r, split_u = -1, -1
        for r in range(int(a.region_id.shape[0])):
            if r == posen or int(a.region_owner_country_id[r]) != pru or int(a.region_node_type[r]) != 0:
                continue
            pa = tuple(int(a.province_uid[i]) for i in np.flatnonzero(a.province_region_id == r))
            pb = tuple(int(b.province_uid[i]) for i in np.flatnonzero(b.province_region_id == r))
            if len(pa) < 2 or pa != pb:
                continue
            for u in pa:
                c = SplitRegionCommand(pru, int(a.region_uid[r]), (u,), pa)
                if check_split(a, c, pru).ok and check_split(b, c, pru).ok:
                    split_r, split_u = r, u
                    break
            if split_r >= 0:
                break
        same = (a.compute_state_hash() != b.compute_state_hash()
                and a.region_display_names[posen] == b.region_display_names[posen]
                and np.array_equal(a.province_region_id == posen, b.province_region_id == posen))
        check("setup: saves A and B are different games, Posen same uid/name/provinces, a region both allow to split",
              same and split_r >= 0, f"A week {int(a.current_week)}, B week {int(b.current_week)}, split row {split_r}")
        ctl_b = control_hash(save_b, [])

        for n, kind, when in ((1, "rename", "window"), (2, "split", "window"), (3, "rename", "queued"),
                              (4, "split", "queued")):
            load(save_a)
            dlg = open_window(kind)
            if when == "queued":
                sent = sent_of(lambda: run(dlg))
                load(save_b)
            else:
                load(save_b)
                sent = sent_of(lambda: run(dlg))
            m0 = len(ev["msgs"])
            step(1)
            renamed, split, h = outcome()
            hit = renamed if kind == "rename" else split
            dropped = any("주 편집" in m and "적용하지 않았습니다" in m for m in ev["msgs"][m0:])
            check(f"{n}. {kind} {'window opened' if when == 'window' else 'sent'} on A, B loaded: B untouched",
                  not hit and h == ctl_b and dropped and len(sent) == 1,
                  ("APPLIED TO B (defect)" if hit else "B untouched") + f", B equals the engine alone: {h == ctl_b}, "
                  f"drop reported: {dropped}, request generation {getattr(sent[0], 'timeline', None) if sent else None}")

        for n, kind, when in ((5, "rename", "window"), (6, "split", "queued")):
            load(save_a)
            dlg = open_window(kind)
            if when == "queued":
                sent = sent_of(lambda: run(dlg))
                load(broken, ok=False)
            else:
                load(broken, ok=False)
                sent = sent_of(lambda: run(dlg))
            m0 = len(ev["msgs"])
            step(1)
            renamed, split, h = outcome()
            hit = renamed if kind == "rename" else split
            ctl = control_hash(save_a, sent)
            dropped = any("주 편집" in m and "적용하지 않았습니다" in m for m in ev["msgs"][m0:])
            check(f"{n}. {kind} {'window opened' if when == 'window' else 'sent'} on A, broken file failed to load: "
                  "A edited", hit and h == ctl and not dropped,
                  f"applied: {hit}, equals the engine alone with the edit: {h == ctl}, dropped: {dropped}")

        load(save_b)
        sent = sent_of(lambda: run(open_window("rename")))
        sent += sent_of(lambda: run(open_window("split")))
        step(1)
        renamed, split, h = outcome()
        check("7. on B's own screen rename and split are applied, equal to the engine alone with them",
              renamed and split and h == control_hash(save_b, sent), f"renamed {renamed}, split {split}")
        check("8. opening the edit windows read no simulation state (no lock wait)",
              all(nr == 0 for _k, nr, _ms in opened),
              ", ".join(f"{k} {ms:.0f}ms/{nr} reads" for k, nr, ms in opened))
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        RESULTS.append(("driver ran to the end", False, f"{type(exc).__name__}: {exc}"))
        print(f"FAIL driver ran to the end ({type(exc).__name__}: {exc})")
    finally:
        win.close()
        app.quit()


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    tmp = Path(tempfile.mkdtemp(prefix="m45_r7_"))
    CountrySelectDialog.exec = _pick_1836_prussia
    QTimer.singleShot(0, lambda: driver(app, tmp))
    m2.launch_m2_app()
    finished = bool(RESULTS) and RESULTS[-1][0] != "driver ran to the end"
    if REPORT:
        print("R7 REPORT FINISHED" if finished else "R7 REPORT DID NOT FINISH", f"(test saves in {tmp})")
        return 0 if finished else 1
    ok = finished and all(r[1] for r in RESULTS)
    print("ALL R7 CHECKS PASSED" if ok else "R7 CHECKS FAILED", f"(test saves in {tmp})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
