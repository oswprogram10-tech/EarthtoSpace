r"""ETS-20-E01: plays through the normal entry point of the game (build/m2_app.py) in one tree and writes down what happened.

    PYTHONPATH=<tree> python tools/e01_entry_play.py --scenario scenario_1836.json --weeks 30 --out run.json [--shot run.png]

It opens the start screen, picks the scenario and the first country, starts the game, steps week by week, saves with the save button,
plays on, opens the save with the load button, plays the same weeks again and closes the window. The result holds the state hashes and
the times of the window (drawing excluded: a screen of a test machine says nothing about the player's). Run it in two trees to compare.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

TREE = Path.cwd()
if str(TREE) not in sys.path:
    sys.path.insert(0, str(TREE))


def rss_mb() -> float:
    pages = Path("/proc/self/statm")  # Linux; 0 elsewhere
    return int(pages.read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6 if pages.is_file() else 0.0


def stats(ms: list[float]) -> dict:
    import numpy as np

    a = np.asarray(ms[3:])  # the first weeks load code
    return {"n": len(a), "mean": float(a.mean()), "p95": float(np.percentile(a, 95)), "p99": float(np.percentile(a, 99)), "max": float(a.max())}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--weeks", type=int, default=30)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--shot", type=Path)
    a = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="e01_play_")
    os.environ.update({"XDG_DATA_HOME": tmp, "LOCALAPPDATA": tmp, "HOME": tmp})
    t0 = time.perf_counter()
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton

    from build import m2_app
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    save = Path(tmp) / "played.sgs"
    QFileDialog.getSaveFileName = staticmethod(lambda *_a, **_k: (str(save), ""))
    QFileDialog.getOpenFileName = staticmethod(lambda *_a, **_k: (str(save), ""))
    out: dict = {"scenario": a.scenario, "import_s": time.perf_counter() - t0, "messages": []}
    QMessageBox.warning = staticmethod(lambda _p, title, text, *_a: out["messages"].append(f"{title}: {text}"))
    weeks: list[str] = []
    ui_ms: list[float] = []
    tick_ms: list[float] = []
    week_s: list[float] = []
    show = MainWindow._on_state_diff

    def timed(self, diff) -> None:
        t = time.perf_counter()
        show(self, diff)
        ui_ms.append((time.perf_counter() - t) * 1000.0)
        tick_ms.append(float(diff.tick.tick_ms))

    MainWindow._on_state_diff = timed
    app = QApplication.instance() or QApplication(sys.argv[:1])

    def run():
        """One step per yield; the timer below asks again until the awaited condition holds."""
        dlg = yield lambda: next((w for w in app.topLevelWidgets() if isinstance(w, CountrySelectDialog) and w.isVisible()), None)
        out["start_screen"] = [dlg._scen_combo.itemText(i) for i in range(dlg._scen_combo.count())]
        rows = [i for i in range(dlg._scen_combo.count()) if Path(dlg._scen_combo.itemData(i)).name == a.scenario]
        dlg._scen_combo.setCurrentIndex(rows[0])
        out["countries"] = [dlg._list.item(i).text() for i in range(dlg._list.count())]
        t = time.perf_counter()
        next(b for b in dlg.findChildren(QPushButton) if b.text() == "캠페인 시작").click()
        win = yield lambda: next((w for w in app.topLevelWidgets() if isinstance(w, MainWindow) and w.current_diff is not None), None)
        out["window_s"] = time.perf_counter() - t
        w, press = win.worker, {b.text(): b for b in win.findChildren(QPushButton)}
        out["rss_mb_start"] = rss_mb()

        def step(n: int):
            for _ in range(n):
                seen, t1 = len(ui_ms), time.perf_counter()
                w.request_step_once()
                yield lambda: len(ui_ms) > seen
                week_s.append((time.perf_counter() - t1) * 1000.0)

        def state() -> str:
            with w._core_lock:
                return f"{int(w._core.state.current_week)}:{w._core.get_state_hash()}"

        weeks.append(state())
        yield from step(a.weeks // 2)
        weeks.append(state())
        press["저장"].click()
        yield lambda: save.is_file() and not w.save_outstanding()
        out["save_bytes"] = save.stat().st_size
        yield from step(a.weeks - a.weeks // 2)
        weeks.append(state())
        seen = len(ui_ms)
        press["불러오기"].click()
        yield lambda: len(ui_ms) > seen and state().split(":")[0] == weeks[1].split(":")[0]
        weeks.append(state())
        yield from step(a.weeks - a.weeks // 2)
        weeks.append(state())
        out["rss_mb_end"] = rss_mb()
        if a.shot:
            win.grab().save(str(a.shot))
        win.close()

    script = run()
    waiting = [next(script), time.perf_counter()]

    def tick() -> None:
        got = waiting[0]()
        if not got:
            if time.perf_counter() - waiting[1] > 90.0:
                print("STUCK", len(weeks), out, flush=True)
                os._exit(3)
            return
        try:
            waiting[:] = [script.send(got if not isinstance(got, bool) else None), time.perf_counter()]
        except StopIteration:
            timer.stop()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(0)
    out["exit_code"] = m2_app.main()
    out.update(hashes=weeks, resumed_equal=weeks[2] == weeks[4], loaded_equal=weeks[1] == weeks[3], ui_ms=stats(ui_ms), tick_ms=stats(tick_ms),
               week_ms=stats(week_s))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = out["exit_code"] == 0 and out["resumed_equal"] and out["loaded_equal"] and not out["messages"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
