"""Does the game end cleanly while an optional GL page (engine 1.0 explore, giant planets) is open?

Starts the real build/m2_app.py again and again (2035, EU), opens the page (F9 action / Saturn), waits until it has
drawn, closes the main window like a player does and lets the program end by itself. ``--end bare`` checks the other
order: only the GL widget, no event loop, still open when Python takes the application down.

A run fails when the exit code is not 0, when anything is raised or complained about on the way out (a Python exception
in a Qt callback does not change the exit code), when the GL objects were not released exactly once with GL calls, or
when Python owns the release surface (then PySide may delete it before the window: the fault this checks for, visible in
some runs only). Nothing is saved or sent.

Linux:   QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1700x1100x24" .venv/bin/python tools/check_app_exit.py --runs 5
Windows: .venv\\Scripts\\python tools\\check_app_exit.py --runs 20
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BAD = ("Traceback", "Error", "already deleted", "Must construct", "Destroyed while", "Fatal", "QOpenGLContext::")
COUNTRY = "EUR"
FRAMES = 5


def child(page: str, end: str) -> int:
    """One run of the program. The last line it prints is written after PySide has taken the application down."""
    rep = {"page": page, "end": end, "opened": False}
    seen: dict = {}

    def last_word() -> None:
        g = seen.get("gpu")
        if g is not None:
            rep.update(releases=g.releases, note=g.note, left=g.renderer is not None)
        print("EXIT " + json.dumps(rep), flush=True)

    atexit.register(last_word)  # before PySide6 is imported: exit functions run last in, first out
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    import shiboken6

    def watch(surface) -> bool:
        """Has the page drawn? Then note its GL objects."""
        g = surface._gpu
        if g.renderer is None or not surface.isVisible():
            return False
        seen["gpu"] = g
        seen["n"] = seen.get("n", 0) + 1
        surface.update()
        if seen["n"] < FRAMES:
            return False
        rep["opened"] = True
        rep["surface_owned_by_python"] = bool(shiboken6.ownedByPython(g.surface))
        return True

    if end == "bare":
        from PySide6.QtWidgets import QApplication

        app = QApplication(sys.argv[:1])
        if page == "engine1":
            from game.engine1.session import ExploreSession
            from game.engine1.widget import Engine1GL

            w = Engine1GL(ExploreSession())
        else:
            from game.giants_view.spec import load_spec
            from game.giants_view.view import GiantGL

            w = GiantGL(load_spec(), "saturn")
        w.resize(640, 480)
        w.show()
        stop = time.monotonic() + 30
        while not watch(w) and time.monotonic() < stop:
            app.processEvents()
            time.sleep(0.02)
        return 0

    os.environ["EARTHTOSPACE_ENGINE1" if page == "engine1" else "EARTHTOSPACE_GIANTS_VIEW"] = "1"
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    import build.m2_app as m2
    from game.renderer.picking import VIEW_LAYER_SOLAR
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    def accept(dlg):
        combo = dlg._scen_combo
        combo.setCurrentIndex(next(i for i in range(combo.count()) if "2035" in Path(str(combo.itemData(i))).name))
        codes = [c["code"] for c in json.loads((ROOT / "data" / "scenario_2035.json").read_text(encoding="utf-8"))["countries"]]
        for i in range(dlg._list.count()):
            if int(dlg._list.item(i).data(256)) == codes.index(COUNTRY):
                dlg._list.setCurrentRow(i)
        dlg._accept_selected()
        rep["country"] = codes[dlg.selected_country_id]
        return CountrySelectDialog.DialogCode.Accepted

    CountrySelectDialog.exec = accept
    run = QApplication.exec
    stop = time.monotonic() + 120

    def play() -> None:
        win = next((x for x in QApplication.topLevelWidgets() if isinstance(x, MainWindow)), None)
        if time.monotonic() > stop:
            timer.stop()
            QApplication.exit(3)
        if win is None or win.current_diff is None:
            return
        if page == "engine1":
            if win.engine1.page is None:
                win.engine1.action.trigger()  # what F9 does
            surface = win.engine1.page.gl if win.engine1.page is not None else None
        else:
            if win.giants_view.page is None:
                win.switch_layer(VIEW_LAYER_SOLAR)
                win.giants_view.open("saturn")
            surface = win.giants_view.page.surface if win.giants_view.page is not None else None
        if surface is not None and watch(surface):
            timer.stop()
            win.close()

    timer = QTimer()
    timer.timeout.connect(play)

    def exec_(*_a) -> int:
        timer.start(60)
        code = run()
        rep["released_before_teardown"] = seen["gpu"].releases if "gpu" in seen else None
        return code

    m2.QApplication.exec = exec_
    return m2.main()


def judge(rc: int, out: str, err: str, end: str) -> tuple[dict, list[str]]:
    line = next((x for x in reversed(out.splitlines()) if x.startswith("EXIT ")), None)
    rep = json.loads(line[5:]) if line else {}
    bad = []
    if rc != 0:
        bad.append(f"exit code {rc} (0x{rc & 0xFFFFFFFF:08X})")
    bad += [f"stderr: {x.strip()[:200]}" for x in err.splitlines() if any(b in x for b in BAD)]
    if not rep:
        return rep, bad + ["the program ended before its last word"]
    if not rep["opened"]:
        return rep, bad + ["the page never drew"]
    if rep.get("releases") != 1 or rep.get("note") or rep.get("left"):
        bad.append(f"GL objects: releases={rep.get('releases')} left={rep.get('left')} {rep.get('note')}")
    if rep["surface_owned_by_python"]:
        bad.append("the release surface is owned by Python: it may be deleted before the window")
    if end == "close" and rep.get("released_before_teardown") != 1:
        bad.append("not released when the event loop ended: left to the teardown")
    return rep, bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", choices=("engine1", "giants", "both"), default="both")
    ap.add_argument("--end", choices=("close", "bare", "both"), default="both")
    ap.add_argument("--runs", type=int, default=5, help="runs per page and end")
    ap.add_argument("--jobs", type=int, default=1, help="programs at the same time")
    ap.add_argument("--json", default="")
    ap.add_argument("--child", nargs=2, metavar=("PAGE", "END"), help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.child:
        return child(*args.child)
    todo = [(p, e) for p in ("engine1", "giants") if args.page in (p, "both")
            for e in ("close", "bare") if args.end in (e, "both") for _ in range(args.runs)]

    def one(job):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        try:
            r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--child", *job], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=240, env=env, cwd=str(ROOT))
        except subprocess.TimeoutExpired:
            return job, {}, ["no end within 240 s"]
        return (job, *judge(r.returncode, r.stdout, r.stderr, job[1]))

    failed, rows = 0, []
    with ThreadPoolExecutor(max(1, args.jobs)) as pool:
        for i, (job, rep, bad) in enumerate(pool.map(one, todo), 1):
            failed += bool(bad)
            rows.append({"page": job[0], "end": job[1], "report": rep, "problems": bad})
            print("FAIL" if bad else "OK  ", f"{i}/{len(todo)}", *job, "; ".join(bad), flush=True)
    print(f"{len(todo) - failed} of {len(todo)} runs ended cleanly", flush=True)
    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return 1 if failed or not todo else 0


if __name__ == "__main__":
    raise SystemExit(main())
