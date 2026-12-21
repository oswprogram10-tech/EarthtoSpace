"""M4-5 R9 forecast pair through the real game entry (ETS-M45-R9-FORECAST-PAIR, verification only).

Starts the game the way the player does (``build/m2_app.py`` -> ``launch_m2_app``: start dialog, main window with its
running worker thread) with the relief pilot and the forecast pair switched on (``ETS_M45_FORECAST_PAIR=1``; the
entry point sizes the game's Numba thread pool), 1836 / Prussia. With the window's own buttons it places the Windows
review's order (3,000 / 1,000 at W8), saves test saves in a temporary folder (the player's own saves are never read)
and plays on:

  1. the W11 re-judgment week in the window: the pair's answer was used, and the game equals the engine alone
     (a separate process with the pair OFF) playing the same save one week
  2. W12 and W13 likewise (whatever the relief check does there)
  3. the W11 save loaded again, its week replayed: equal to the engine alone again (nothing of the earlier session
     is reused), the pair used again
  4. another save (W9, a different game state) loaded and played two weeks: equal to the engine alone
  5. the window closed and the game process ended: the pair's second process is gone too

    python tools/m45_r9_app_pair_check.py      (Windows: .venv\\Scripts\\python ...)

Exit code 0 = every check passed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CONTROL = r"""
import sys, json
sys.path.insert(0, sys.argv[1])
from game.core.engine import SimulationCore
from game.economy import relief_pilot as R
from game.ai import evaluate_all_ai_countries
from game.core.experiment_save import ExperimentContext
from game.core.persistence import load_simulation
from game.economy import forecast_pair as FP
assert not FP.enabled()
import game.core.experiment_save as ES
core = load_simulation(sys.argv[2], experiment=ES.context_of(SimulationCore.load_scenario(
    sys.argv[1] + "/data/scenario_1836.json", relief_pilot=True)))
pc = int(core.player_country_id)
core.set_player_country(pc)
out = []
for _ in range(int(sys.argv[3])):
    st = core.state
    ai = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(int(st.country_id.shape[0])) if c != pc])
    if ai:
        core.enqueue_commands(ai)
    core.step_week()
    out.append(core.state.compute_state_hash())
print(json.dumps(out))
"""


def control(save: Path, weeks: int) -> list[str]:
    """The engine alone, in a separate process with the pair OFF: hashes after each of ``weeks`` weeks."""
    env = dict(os.environ)
    env.pop("ETS_M45_FORECAST_PAIR", None)
    env.pop("NUMBA_NUM_THREADS", None)
    env["ETS_M45_RELIEF_PILOT"] = "1"
    r = subprocess.run([sys.executable, "-c", CONTROL, str(ROOT), str(save), str(weeks)], env=env,
                       capture_output=True, text=True, cwd=str(ROOT), timeout=1200)
    line = [x for x in r.stdout.splitlines() if x.startswith("[")]
    if r.returncode != 0 or not line:
        raise RuntimeError("control failed: " + r.stderr[-2000:])
    return json.loads(line[-1])


def inner() -> int:
    os.environ["ETS_M45_FORECAST_PAIR"] = "1"
    os.environ["ETS_M45_RELIEF_PILOT"] = "1"
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    import build.m2_app as m2  # applies the pair's thread budget before Numba loads, as in the game

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton

    import numba

    from game.economy import forecast_pair as FP
    from game.economy import relief_pilot as R
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, bool(ok), detail))
        print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)

    def pick(self) -> int:
        for i in range(self._scen_combo.count()):
            if Path(self._scen_combo.itemData(i)).name == "scenario_1836.json":
                self._scen_combo.setCurrentIndex(i)
        for i in range(self._list.count()):
            if self._list.item(i).text().startswith("[PRU]"):
                self._list.setCurrentRow(i)
        self._accept_selected()
        return int(CountrySelectDialog.DialogCode.Accepted)

    tmp = Path(tempfile.mkdtemp(prefix="m45_r9_"))

    def driver(app: QApplication) -> None:
        win = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
        wk = win.worker
        ri = win.region_inspector
        buttons = {b.text(): b for b in win.findChildren(QPushButton)}
        ev = {"saved": [], "loaded": [], "failed": []}
        wk.save_finished.connect(ev["saved"].append)
        wk.load_finished.connect(ev["loaded"].append)
        wk.load_failed.connect(ev["failed"].append)

        def pump(cond, secs=300.0) -> None:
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

        def step(n: int = 1) -> list[tuple[str, float]]:
            out = []
            for _ in range(n):
                w0 = week()
                t = time.perf_counter()
                wk.request_step_once()
                pump(lambda: week() >= w0 + 1)
                ms = (time.perf_counter() - t) * 1000.0
                settle()
                out.append((state_call(lambda st: st.compute_state_hash()), ms))
            return out

        def save(name: str) -> Path:
            p = tmp / name
            QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(p), ""))
            n = len(ev["saved"])
            buttons["저장"].click()
            pump(lambda: len(ev["saved"]) > n)
            return Path(ev["saved"][-1])

        def load(p: Path) -> None:
            QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(p), ""))
            n = len(ev["loaded"])
            buttons["불러오기"].click()
            pump(lambda: len(ev["loaded"]) > n or ev["failed"])
            settle()
            if len(ev["loaded"]) <= n:
                raise RuntimeError(f"load of {p.name} failed")

        def stats() -> dict:
            s = FP._SESSION
            return dict(s.stats) if s is not None else {}

        try:
            pump(lambda: ri._diff is not None)
            posen = state_call(lambda st: list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE))
            print(f"game process: pid {os.getpid()}, Numba threads {numba.config.NUMBA_NUM_THREADS}, pair enabled "
                  f"{FP.enabled()}", flush=True)
            step(8)
            win._on_region_selected(int(posen))
            app.processEvents()
            ri._relief_qty.setValue(3000.0)
            ri._relief_cap.setValue(1000.0)
            ri._btn_relief_order.click()
            step(1)
            s9 = save("W9.sgs")
            step(2)
            s11 = save("W11.sgs")
            st0 = stats()
            got = step(3)
            st1 = stats()
            ctl = control(s11, 3)
            used = int(st1.get("used", 0)) - int(st0.get("used", 0))
            pid = FP._SESSION.pid() if FP._SESSION is not None else -1
            print(f"PAIR_WORKER_PID {pid}", flush=True)
            print("worker warm-up:", st1.get("warm"), flush=True)
            check("1. W11 re-judgment in the window: the pair's answer used, game = engine alone (pair OFF process)",
                  used >= 1 and got[0][0] == ctl[0],
                  f"used {used}, week {got[0][1]:.0f} ms, worker pid {pid}, alive {FP.pid_alive(pid)}; "
                  # R12: diagnosis only (the gate is unchanged): a worker still warming at W11 runs it serially by
                  # design (not_ready, no failure); a failure shows in the failure counters and last error
                  + ", ".join(f"{k} +{int(st1.get(k, 0)) - int(st0.get(k, 0))}" for k in
                              ("not_ready", "fallback_error", "fallback_wait", "failed_generations", "ready"))
                  + f", last error {st1.get('last_error', '') or '-'!r}")
            check("2. W12 and W13 equal the engine alone", [g[0] for g in got[1:]] == ctl[1:],
                  ", ".join(f"{g[1]:.0f} ms" for g in got[1:]))
            load(s11)
            u0 = int(stats().get("used", 0))
            again = step(1)
            check("3. W11 save loaded again, its week replayed: equal to the engine alone, the pair used again",
                  again[0][0] == ctl[0] and int(stats().get("used", 0)) > u0,
                  f"{again[0][1]:.0f} ms, used +{int(stats().get('used', 0)) - u0}")
            load(s9)
            other = step(2)
            c9 = control(s9, 2)
            check("4. another save (W9) loaded, two weeks: equal to the engine alone", [g[0] for g in other] == c9,
                  ", ".join(f"{g[1]:.0f} ms" for g in other) + f"; pair stats {stats()}")
        except Exception as exc:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            check("driver ran to the end", False, f"{type(exc).__name__}: {exc}")
        finally:
            win.close()
            app.quit()

    app = QApplication.instance() or QApplication(sys.argv)
    CountrySelectDialog.exec = pick
    QTimer.singleShot(0, lambda: driver(app))
    m2.launch_m2_app()
    ok = bool(results) and all(r[1] for r in results)
    print("INNER_OK" if ok else "INNER_FAILED", f"(test saves in {tmp})", flush=True)
    return 0 if ok else 1


def main() -> int:
    if "--inner" in sys.argv:
        return inner()
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", env.get("QT_QPA_PLATFORM", ""))
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--inner"], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, cwd=str(ROOT), env=env)
    pid, ok = -1, False
    for line in p.stdout:
        if line.startswith("PAIR_WORKER_PID"):
            pid = int(line.split()[1])
        if line.startswith(("PASS", "FAIL", "INNER", "game process", "worker warm-up")) or "Traceback" in line:
            print(line.rstrip(), flush=True)
        ok = ok or line.startswith("INNER_OK")
    rc = p.wait()
    sys.path.insert(0, str(ROOT))
    import game.core.engine  # noqa: F401 - import order (game.economy alone first is circular)
    from game.economy.forecast_pair import pid_alive

    t = time.monotonic()
    while pid_alive(pid) and time.monotonic() - t < 10.0:
        time.sleep(0.2)
    gone = pid > 0 and not pid_alive(pid)
    print(("PASS " if gone else "FAIL ") + "5. the game process ended (window closed): the pair's second process is gone"
          + f"  (pid {pid}, game exit code {rc})", flush=True)
    allok = ok and rc == 0 and gone
    print("ALL R9 APP CHECKS PASSED" if allok else "R9 APP CHECKS FAILED", flush=True)
    return 0 if allok else 1


if __name__ == "__main__":
    raise SystemExit(main())
