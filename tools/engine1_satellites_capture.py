"""S32 runtime R1: capture the explore page with the 18 moons + Triton (switch on) or without them (off). A minute.

Opens the real page (game/engine1/widget.Engine1Page) on its own, without a game, and saves what a player sees:
planet views with their moons and paths at the four game dates, a moon close-up with its labels, the date panel.
Also measures the time to open the files, the first and later frame times and the peak memory, and writes every
check to satellites_capture.json as {ok, detail}; exit code 1 when one fails.

Linux:   QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1700x1100x24" .venv/bin/python tools/engine1_satellites_capture.py ...
Windows: .venv\\Scripts\\python tools\\engine1_satellites_capture.py --kernels D:\\ets_kernels\\base --satellites D:\\ets_kernels\\sat --out D:\\ets_tmp\\cap
--off: the switch off (the default game). --expect-hidden a,b: moons that must not be drawn (a folder with missing or
damaged files). Give --out a folder outside the repository. Nothing is downloaded or written elsewhere.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# (name, start year, game week, views to open, camera distance in planet radii or None, spin guides, date panel)
SHOTS_ON = [
    ("system_2035", 2035, 0, [], None, False, False),
    ("mars_2035", 2035, 0, ["mars"], 9.0, False, False),
    ("jupiter_1836", 1836, 0, ["jupiter"], 32.0, False, False),
    ("jupiter_1957", 1957, 0, ["jupiter"], 32.0, False, False),
    ("jupiter_2035", 2035, 0, ["jupiter"], 32.0, False, False),
    ("jupiter_2100", 1836, 13827, ["jupiter"], 32.0, False, False),
    ("saturn_2035", 2035, 0, ["saturn"], 70.0, False, False),
    ("uranus_2035", 2035, 0, ["uranus"], 30.0, False, False),
    ("neptune_2035", 2035, 0, ["neptune"], 18.0, False, False),
    ("titan_2035", 2035, 0, ["saturn", "titan"], None, True, False),
    ("triton_2100_panel", 1836, 13827, ["neptune", "triton"], None, False, True),
]
SHOTS_OFF = [("saturn_2035_off", 2035, 0, ["saturn"], 70.0, False, True)]
SHOTS_FALLBACK = [("uranus_2035", 2035, 0, ["uranus"], 30.0, False, False),
                  ("neptune_2035_panel", 2035, 0, ["neptune"], 18.0, False, True),
                  ("saturn_2035", 2035, 0, ["saturn"], 70.0, False, False)]


def rss_mb() -> float:
    try:
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    except ImportError:  # Windows
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t)] + \
                       [(n, ctypes.c_size_t) for n in ("a", "b", "c", "d", "e", "f")]
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb)
        return c.PeakWorkingSetSize / 1048576.0


def run(a) -> dict:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    from game.engine1.adapters import dated_sky as D
    from game.engine1.camera import OrbitState
    from game.engine1.nav import BODY, View
    from game.engine1.session import ExploreSession
    from game.engine1.widget import Engine1Page

    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    checks: dict = {}
    rep: dict = {"checks": checks, "shots": [], "switch": "off" if a.off else "on"}

    def check(name, ok, **detail):
        checks[name] = {"ok": bool(ok), "detail": detail}

    app = QApplication.instance() or QApplication(sys.argv)
    rss0 = rss_mb()
    t0 = time.perf_counter()
    src = D.load_source(a.kernels, satellites=not a.off, satellite_dir=None if a.off else a.satellites)
    rep["open_s"] = round(time.perf_counter() - t0, 3)
    rep["satellites"] = D.satellite_file_lines(src.satellites)
    check("base_sky_ready", src.provider is not None, reason=src.reason)
    check("switch_state", src.satellites.state == (D.SAT_OFF if a.off else D.SAT_OPEN), state=src.satellites.state)
    hidden = set(filter(None, (a.expect_hidden or "").split(",")))
    ses = ExploreSession(week=0, source=src, start_year=2035)
    page = Engine1Page(ses)
    page.resize(1500, 940)
    page.show()

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)  # no exec() here: do its clean-up
            time.sleep(0.005)

    def settle():
        for _ in range(400):
            pump(0.02)
            if not ses.nav.busy() and page.gl.last_frame is not None:
                break
        page.gl.update()
        pump(0.4)

    t1 = time.perf_counter()
    settle()
    rep["first_frame_s"] = round(time.perf_counter() - t1, 3)
    for name, year, week, path, dist, spin, panel in (SHOTS_OFF if a.off else SHOTS_FALLBACK if hidden else SHOTS_ON):
        ses.refresh(week=week, start_year=year)
        page.reset_preview()
        ses.reset_path([View(BODY, k) for k in path])
        if dist is not None:
            v = ses.nav.current
            r = ses.scene.bodies[v.focus].radius_m
            ses.nav.set_orbit(OrbitState(30.0, 28.0, r * dist, 40.0), ses.t_s)
        page.btn_spin.setChecked(spin)
        page._set_spin(spin)
        page.btn_sky.setChecked(panel)
        page._toggle_panel(panel)
        page._rebuild_bar()
        settle()
        if panel:  # show the satellite part of the date panel
            bar = page.sky_panel.verticalScrollBar()
            line = next(i for i, x in enumerate(page.sky_panel.toPlainText().splitlines()) if x.startswith("위성 19개"))
            bar.setValue(max(0, line - 1))  # a plain text edit scrolls by lines
            pump(0.2)
        fr = page.gl.last_frame
        drawn = sorted(b.id for b in fr.bodies if b.id in D.SATELLITES)
        file = out / f"{name}.png"
        page.grab().save(str(file))
        rep["shots"].append({"name": name, "date": ses.date_line(), "drawn_moons": drawn,
                             "markers": [m.label for m in fr.markers], "paths": len(fr.guide_lines),
                             "facts": ses.facts(), "file": file.name})
        if a.off:
            check(f"{name}_no_moons", not drawn and len(ses.unsupported()) == 32, drawn=drawn)
        else:
            want = {k for k in D.SATELLITES if ses.scene.bodies[k].orbit_parent == (path[0] if path else None)} - hidden
            if path and len(path) == 1:
                check(f"{name}_moons_and_paths", set(drawn) >= want and not (set(drawn) & hidden)
                      and len(fr.guide_lines) == len(want), drawn=drawn, want=sorted(want), paths=len(fr.guide_lines))
                gone = {k for k in hidden if ses.scene.bodies[k].orbit_parent == path[0]}
                if gone:
                    check(f"{name}_says_why", any(f.startswith(f"위성 {len(gone)}개 그리지 않음") for f in ses.facts())
                          and not {m.view.focus for m in fr.markers} & gone, facts=ses.facts())
            if not path:
                check(f"{name}_system_moons", set(drawn) == set(D.SATELLITES) - hidden, drawn=drawn)
            if len(path) == 2 and path[1] not in hidden:
                check(f"{name}_labels", any(f.startswith("위치 출처:") for f in ses.facts()), facts=ses.facts())
    cpu = sorted(page.gl.cpu_ms[-120:])
    rep["frame_cpu_ms_median"] = round(cpu[len(cpu) // 2], 2) if cpu else None
    rep["rss_mb_start"], rep["rss_mb_peak"] = round(rss0, 1), round(rss_mb(), 1)
    rep["panel"] = ses.sky_report().splitlines()
    page.release()
    page.deleteLater()
    pump(0.2)
    D.release_source(src)
    rep["finished"] = True
    return rep


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernels", required=True)
    ap.add_argument("--satellites")
    ap.add_argument("--out", required=True)
    ap.add_argument("--off", action="store_true")
    ap.add_argument("--expect-hidden", default="")
    a = ap.parse_args()
    if not a.off and not a.satellites:
        ap.error("--satellites is needed unless --off")
    rep = run(a)
    Path(a.out, "satellites_capture.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n",
                                                      encoding="utf-8")
    bad = {k: v["detail"] for k, v in rep["checks"].items() if not v["ok"]}
    print(json.dumps({k: rep[k] for k in ("switch", "open_s", "first_frame_s", "frame_cpu_ms_median", "rss_mb_start",
                                          "rss_mb_peak")}, ensure_ascii=False), "failed:", bad)
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
