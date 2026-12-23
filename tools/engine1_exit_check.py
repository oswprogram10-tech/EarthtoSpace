"""S32 runtime R2: does the real game leave the satellite kernels mapped when its event loop returns? Under a minute.

Runs the real program (build/m2_app.launch_m2_app) with its real QApplication.exec(); only the country dialog is
answered by the tool (2035, USA). Once the main window is up, the explore page is opened through its menu entry
(F9), drawn for a moment, then the game ends the chosen way:

  --end close   the window is closed (the X button)
  --end quit    the application quits (QApplication.quit)
  --end error   a slot raises and the error handler ends the program with code 3

Recorded (engine1_exit.json, one line on stdout; exit code 1 when a check fails):
* satellite kernel mappings while the page is open, at aboutToQuit (after every slot of it ran: the last moment
  inside exec) and after exec() returned. Linux: /proc/self/maps lines of the satellite folder. Windows: the five
  files are renamed and renamed back after exec() returned (a mapped file cannot be renamed).
* GL objects of the page released (exactly once), the controller's dispose (once, no errors)
* the time to open the page with the kernels, memory now / peak (tools/proc_memory.py; an error is reported)
* the base DE440 files (EARTHTOSPACE_SKY_KERNEL_DIR) for information: R2 does not change them

Linux:   QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1700x1100x24" .venv/bin/python tools/engine1_exit_check.py --kernels BASE --satellites SAT --out OUT
Windows: .venv\\Scripts\\python tools\\engine1_exit_check.py --kernels D:\\ets_kernels\\base --satellites D:\\ets_kernels\\sat --out D:\\ets_tmp\\exit
--during-check: the game ends while the files are still being checked (S32 cold open R1).
--off: satellites switched off (the default game). Nothing is downloaded; --out must be outside the repository.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from proc_memory import measure  # noqa: E402


def maps_of(folder: Path | None) -> int | None:
    """Mappings of files in ``folder`` (Linux); None elsewhere."""
    p = Path("/proc/self/maps")
    if folder is None or not p.exists():
        return None
    key = str(folder.resolve()) + os.sep
    return sum(1 for line in p.read_text().splitlines() if key in line)


def rename_check(folder: Path | None, names) -> dict:
    out = {}
    for n in names:
        f = None if folder is None else folder / n
        if f is None or not f.is_file():
            continue
        moved = f.with_name(n + ".ets_rename_check")
        try:
            os.replace(f, moved)
        except OSError as exc:
            out[n] = f"{type(exc).__name__}: {exc}"
            continue
        os.replace(moved, f)
        out[n] = "ok"
    return out


def run(a) -> dict:
    os.environ["EARTHTOSPACE_ENGINE1"] = "1"
    os.environ["EARTHTOSPACE_SKY_KERNEL_DIR"] = str(Path(a.kernels).resolve())
    sat = None if a.off else Path(a.satellites).resolve()
    if sat is None:
        os.environ["EARTHTOSPACE_SKY_SATELLITES"] = "0"
        os.environ.pop("EARTHTOSPACE_SKY_SATELLITE_DIR", None)
    else:
        os.environ["EARTHTOSPACE_SKY_SATELLITES"] = "1"
        os.environ["EARTHTOSPACE_SKY_SATELLITE_DIR"] = str(sat)
    base = Path(a.kernels).resolve()
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    import build.m2_app as m2
    from game.engine1.adapters import dated_sky as D
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    if a.synthetic:
        from m5d_s32_cold_open import use_fixture
        use_fixture(sat)
    scenario = ROOT / "data" / "scenario_2035.json"
    codes = [c["code"] for c in json.loads(scenario.read_text(encoding="utf-8"))["countries"]]
    checks: dict = {}
    rep: dict = {"checks": checks, "end": a.end, "switch": "off" if sat is None else "on", "notes": []}

    def check(name, ok, **detail):
        checks[name] = {"ok": bool(ok), "detail": detail}

    def answer_dialog(dlg):  # the country dialog only; the main loop below is the program's own exec()
        combo = dlg._scen_combo
        combo.setCurrentIndex(next(i for i in range(combo.count()) if Path(combo.itemData(i)).name == scenario.name))
        dlg._list.setCurrentRow(codes.index("USA"))
        dlg._accept_selected()
        return CountrySelectDialog.DialogCode.Accepted

    CountrySelectDialog.exec = answer_dialog
    state: dict = {"page": None, "win": None, "ctl": None}

    def counts() -> dict:
        return {"satellites": maps_of(sat), "base": maps_of(base)}

    def at_quit():  # connected after the controller's dispose: it has run when this runs
        rep["maps_at_quit"] = counts()
        ctl = state["ctl"]
        rep["disposed_at_quit"] = getattr(ctl, "disposed", None)

    def start():
        win = next((w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow) and w.isVisible()), None)
        if win is None:
            QTimer.singleShot(200, start)
            return
        state["win"] = win
        ctl = state["ctl"] = getattr(win, "engine1", None)
        if ctl is None:
            rep["notes"].append("no explore entry (EARTHTOSPACE_ENGINE1 not seen)")
            win.close()
            return
        QApplication.instance().aboutToQuit.connect(at_quit)
        rep["memory_before_open"] = measure()
        t0 = time.monotonic()
        ctl.action.trigger()  # the menu entry, F9
        rep["menu_call_s"] = round(time.monotonic() - t0, 3)
        rep["checking_in_background"] = getattr(ctl, "load", None) is not None
        if a.during_check:  # the files are still being checked: end the game now
            QTimer.singleShot(300, finish)
            return
        opened(t0)

    def opened(t0):  # S32 cold open R1: the page opens once the files have been checked in the background
        ctl = state["ctl"]
        if getattr(ctl, "load", None) is not None:
            QTimer.singleShot(20, lambda: opened(t0))
            return
        rep["open_s"] = round(time.monotonic() - t0, 3)
        state["page"] = ctl.page
        src = ctl.source
        rep["satellites_state"] = src.satellites.state if src is not None else None
        QTimer.singleShot(int(a.hold * 1000), finish)

    def finish():
        rep["maps_open"] = counts()
        rep["still_checking"] = getattr(state["ctl"], "load", None) is not None
        rep["memory_open"] = measure()
        page = state["page"]
        rep["gpu_made_while_open"] = bool(page is not None and page.gl._gpu.renderer is not None)
        win, app = state["win"], QApplication.instance()
        if a.end == "close":
            win.close()
        elif a.end == "quit":
            app.quit()
        else:
            def fatal(kind, exc, tb):
                rep["notes"].append(f"unhandled {kind.__name__}: {exc}")
                QApplication.exit(3)
            sys.excepthook = fatal
            QTimer.singleShot(0, lambda: (_ for _ in ()).throw(RuntimeError("slot failed")))

    QApplication.instance() or QApplication(sys.argv)
    QTimer.singleShot(0, start)
    code = m2.launch_m2_app()
    rep["exit_code"] = int(code)
    rep["maps_after_return"] = counts()
    rep["rename_after_return"] = rename_check(sat, D.SATELLITE_FILES)
    rep["base_rename_after_return"] = rename_check(base, ("de440.bsp", "moon_pa_de440_200625.bpc"))
    rep["memory_end"] = measure()
    win = state["win"]
    if win is not None and win.isVisible():
        # QApplication.exit(code) ends exec() without closing the window, so the game's simulation thread still runs
        # and Python aborts at exit ("QThread: Destroyed while thread is still running", also without engine 1.0:
        # an existing behaviour of the main window, not of this page). Close it as the X button would.
        rep["notes"].append("window still open after exec() returned: closed by the tool (stops the game thread)")
        win.close()
    ctl, page = state["ctl"], state["page"]
    rep["gpu_releases"] = page.gl._gpu.releases if page is not None else None
    rep["disposed"] = getattr(ctl, "disposed", None)
    rep["dispose_errors"] = getattr(ctl, "dispose_errors", None)
    rep["counters"] = dict(ctl.counters) if ctl is not None else None

    linux = maps_of(ROOT) is not None
    want_open = 0 if sat is None else len(D.SATELLITE_FILES)
    if a.during_check:
        import threading
        left = [t.name for t in threading.enumerate() if t.name.startswith(("engine1-sky-load", "sky-hash"))]
        check("ended_during_the_check", rep.get("still_checking") is True and page is None and ctl.source is None
              and not left, still_checking=rep.get("still_checking"), threads=left)
    else:
        check("page_opened", ctl is not None and page is not None, satellites=rep.get("satellites_state"))
    if a.during_check:
        pass
    elif sat is None:
        check("satellites_off", rep.get("satellites_state") == D.SAT_OFF, state=rep.get("satellites_state"))
    elif linux:
        check("satellites_mapped_while_open", (rep.get("maps_open") or {}).get("satellites") == want_open,
              got=rep.get("maps_open"), want=want_open)
    check("no_satellite_mapping_at_quit", (rep.get("maps_at_quit") or {}).get("satellites") in (0, None),
          got=rep.get("maps_at_quit"))
    check("no_satellite_mapping_after_return", rep["maps_after_return"]["satellites"] in (0, None)
          and all(v == "ok" for v in rep["rename_after_return"].values()),
          maps=rep["maps_after_return"], rename=rep["rename_after_return"])
    check("dispose_once_without_errors", rep["disposed"] is True and rep.get("disposed_at_quit") is True
          and rep["dispose_errors"] == [], errors=rep["dispose_errors"])
    check("gpu_released_exactly_once", (page is None and a.during_check)
          or rep["gpu_releases"] == (1 if rep.get("gpu_made_while_open") else 0),
          made=rep.get("gpu_made_while_open"), releases=rep["gpu_releases"])
    check("exit_code", rep["exit_code"] == (3 if a.end == "error" else 0), code=rep["exit_code"])
    check("memory_measured", all("error" not in rep.get(k, {"error": "missing"})
                                 for k in ("memory_before_open", "memory_open", "memory_end")),
          before=rep.get("memory_before_open"), open=rep.get("memory_open"), end=rep.get("memory_end"))
    rep["ok"] = all(c["ok"] for c in checks.values())
    return rep


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernels", required=True, help="folder with the four DE440 files")
    ap.add_argument("--satellites", help="folder with the five official satellite kernels")
    ap.add_argument("--off", action="store_true", help="satellites switched off")
    ap.add_argument("--end", choices=("close", "quit", "error"), default="close")
    ap.add_argument("--hold", type=float, default=2.0, help="seconds the page stays open")
    ap.add_argument("--during-check", action="store_true",
                    help="end the game 0.3 s after F9, while the files are being checked")
    ap.add_argument("--synthetic", action="store_true",
                    help="--satellites is a fixture of tools/m5d_s32_cold_open.py make (no real positions)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if not a.off and not a.satellites:
        ap.error("--satellites is needed unless --off")
    out = Path(a.out).resolve()
    if ROOT in out.parents or out == ROOT:
        ap.error("--out must be outside the repository")
    out.mkdir(parents=True, exist_ok=True)
    rep = run(a)
    (out / "engine1_exit.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    bad = {k: v["detail"] for k, v in rep["checks"].items() if not v["ok"]}
    print(json.dumps({k: rep.get(k) for k in ("switch", "end", "exit_code", "open_s", "maps_open", "maps_at_quit",
                                              "maps_after_return", "gpu_releases")}, ensure_ascii=False),
          "failed:", bad, flush=True)
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
