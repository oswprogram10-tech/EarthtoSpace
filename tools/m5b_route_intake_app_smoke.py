"""ETS-M5B-ROUTE-INTAKE-COMPARE-R1: the experiment through the player's own entry point, build/m2_app.py.

launch_m2_app() runs unchanged (OpenGL core format, Numba warm-up, country dialog, MainWindow, simulation worker). Timers act
like the player: pick the scenario and the first country, step weeks while paused, look at the region panel, save with the
window's own save, step on, load the save again, step the same weeks and compare.

  --mode A | B | AB | P | BP | BS | BR   ETS_M5B_ROUTE_INTAKE=<mode> is set here, as a player would before starting the game
  --mode off                      the flag is removed; ``--open FILE`` then tries to open an experiment save: it must be refused

Writes <out>/m5b_route_intake_app_<mode>.json and a window picture; exit code 0 = every check passed.
    Linux: QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" python tools/m5b_route_intake_app_smoke.py --out OUT --mode AB
    Windows: .venv\\Scripts\\python tools/m5b_route_intake_app_smoke.py --out OUT --mode AB"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
WEEKS = 6


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--mode", choices=("off", "A", "B", "AB", "P", "BP", "BS", "BR"), required=True)
    ap.add_argument("--scenario", default="scenario_2035")
    ap.add_argument("--open", type=Path)
    ap.add_argument("--keep", type=Path, help="a save of another kind: choosing its name must not write over it")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    os.environ.pop("ETS_M5B_ROUTE_INTAKE", None)
    if a.mode != "off":
        os.environ["ETS_M5B_ROUTE_INTAKE"] = a.mode
    os.environ["EARTHTOSPACE_USER_DATA"] = str((a.out / f"user_{a.mode}").resolve())
    os.chdir(ROOT)
    import game.core.engine  # noqa: F401  (engine before game.space)
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

    from game.core import save_kind
    from game.economy import route_intake as ri

    app = QApplication.instance() or QApplication(sys.argv)
    rep: dict = {"mode": a.mode, "checks": [], "said": []}
    save = (a.out / f"app_{a.scenario}_{a.mode}.sgs").resolve()
    chosen, offered = {"path": save}, {"name": ""}
    QFileDialog.getSaveFileName = staticmethod(lambda *x, **k: offered.update(name=Path(x[2]).name) or (str(chosen["path"]), ""))
    QFileDialog.getOpenFileName = staticmethod(lambda *x, **k: (str(chosen["path"]), ""))
    for n in ("warning", "critical", "information"):
        setattr(QMessageBox, n, staticmethod(lambda *x, **k: rep["said"].append(str(x[2]) if len(x) > 2 else "") or QMessageBox.StandardButton.Ok))

    def check(name: str, ok: bool, detail="") -> None:
        rep["checks"].append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})

    def find(cls_name):
        return next((w for w in app.topLevelWidgets() if type(w).__name__ == cls_name and w.isVisible()), None)

    def dialog_step():
        dlg = find("CountrySelectDialog")
        if dlg is None:
            QTimer.singleShot(200, dialog_step)
            return
        c = dlg._scen_combo
        c.setCurrentIndex(next(i for i in range(c.count()) if Path(str(c.itemData(i))).name == f"{a.scenario}.json"))
        app.processEvents()
        dlg._list.setCurrentRow(0)
        dlg._accept_selected()
        QTimer.singleShot(1000, window_step)

    state = {"gen": None, "deadline": 0.0, "pred": None}

    def drive():
        try:
            if state["pred"] is not None and not state["pred"]():
                if time.time() > state["deadline"]:
                    raise TimeoutError("the awaited state did not come in time")
                QTimer.singleShot(40, drive)
                return
            state["pred"] = next(state["gen"])
            state["deadline"] = time.time() + 120
            QTimer.singleShot(10, drive)
        except StopIteration:
            finish()
        except Exception:  # noqa: BLE001 - reported
            rep["error"] = traceback.format_exc()
            finish()

    def finish():
        w = find("MainWindow")
        if w is not None:
            w.close()
        app.quit()

    def window_step():
        w = find("MainWindow")
        if w is None or w.current_diff is None:
            QTimer.singleShot(300, window_step)
            return
        state["gen"] = flow(w)
        drive()

    def weeks(w, n):
        for _ in range(n):
            w0 = int(w.worker._core.current_week)
            w.worker.request_step_once()
            yield lambda: int(w.worker._core.current_week) == w0 + 1 and int(w.current_diff.tick.week) == w0 + 1

    def flow(w):
        w.worker.set_paused(True)
        core = lambda: w.worker._core  # noqa: E731 - replaced by a load
        check("rules of the game", ri.mode_of(core().state) == ("" if a.mode == "off" else a.mode), core().state.m5b_route_intake)
        yield from weeks(w, WEEKS)
        panel = w.region_inspector
        panel.set_selected_region(int(core().state.region_code_to_idx.get("neo_bennu", 0)))
        app.processEvents()
        text = panel._overview_lbl.text()
        check("notice on the region panel", ("[시험]" in text) is (a.mode != "off"), ri.status_text(core().state))
        w.grab().save(str(a.out / f"window_{a.mode}.png"))
        if a.open is not None:
            chosen["path"], before = a.open.resolve(), a.open.read_bytes()
            running, h = core(), core().get_state_hash()
            w._on_load_clicked()
            t = time.time()
            yield lambda: time.time() > t + 3
            check("another game's save is refused, the game and the file stay", core() is running and core().get_state_hash() == h
                  and a.open.read_bytes() == before and any(ri.NAME in s for s in rep["said"]), rep["said"])
            return
        if a.keep is not None:
            # the player picks the name of a save of the other kind: it is asked about, and the file stays
            chosen["path"], before, asked = a.keep.resolve(), a.keep.read_bytes(), []
            w._ask_new_save_name = lambda reason, name: asked.append((reason, name)) or ""
            w._on_save_clicked()
            t = time.time()
            yield lambda: time.time() > t + 1
            check("a save of the other kind is not written over", len(asked) == 1 and a.keep.read_bytes() == before, asked)
            chosen["path"] = save
        w._on_save_clicked()
        yield lambda: save.exists()
        check("the file says what it is", save_kind.read_kind(save).route == ("" if a.mode == "off" else a.mode) and ("운송입고시험" in offered["name"]) is (a.mode != "off"),
              offered["name"])
        saved = core().get_state_hash()
        t = time.time()
        yield lambda: time.time() > t + 1
        yield from weeks(w, WEEKS)
        want, old = core().get_state_hash(), core()
        w._on_load_clicked()
        yield lambda: core() is not old
        check("the save opens in the same window", core().get_state_hash() == saved)
        t = time.time()
        yield lambda: time.time() > t + 1
        yield from weeks(w, WEEKS)
        check("the reopened game goes on the same", core().get_state_hash() == want, want[:16])
        rep["hash"] = want

    QTimer.singleShot(300, dialog_step)
    from build.m2_app import launch_m2_app

    rep["exit"] = launch_m2_app()
    ok = bool(rep["checks"]) and all(c["ok"] for c in rep["checks"]) and "error" not in rep
    rep["passed"] = ok
    (a.out / f"m5b_route_intake_app_{a.mode}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False)[:1800])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
