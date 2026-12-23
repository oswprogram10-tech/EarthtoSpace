"""First opening of the explore page with the satellites on: where the time goes, before and after S32 cold open R1.

    python tools/m5d_s32_cold_open.py make --out FIXTURE                    synthetic satellite files, official sizes
    python tools/m5d_s32_cold_open.py run --base OLD_TREE --kernels BASE (--synthetic FIXTURE | --satellites DIR) --out OUT

``run`` starts a new process per sample, the two source trees in turn (AB, BA, ...). A process has a QApplication and a
small window with the hooks of the game's, installs the tree's own controller, and opens the page through its menu
entry inside the real event loop:
  cold    opened once; ``--drop`` also throws the files out of the disk cache first (Linux)
  warm    closed and opened again in the same process
  cancel  the player cancels after 0.3 s (after the change only: before it, no event is handled during the check)
Recorded: the longest time the window did not answer (a 2 ms heartbeat), time to the first complete frame, time per
file (exists, hash, parse), provider, session and page, the time to close the window and, apart from it, how long the
process still lives after that, peak memory, still open mappings, and a SHA-256 over every body's position and
rotation at five dates, which must be the same before and after.

The base files must be the official DE440 set. FIXTURE holds SYNTHETIC satellite files (made-up circles, never real
positions): official names, sizes and pair lists, own MD5s, with a catalogue and manifest copy that names them. They
measure reading, hashing and program time only. ``--satellites`` takes the official files instead. Nothing is
downloaded; --out must be outside the repository.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
YEARS = {"1836": (1836, 1), "1957": (1957, 1), "2035": (2035, 1), "2035b": (2035, 7), "2100": (2100, 12)}


# ------------------------------------------------------------------------------------------------ fixture
def make(out: Path) -> None:
    """Circles over 1835-12..2101-02 in the layout and pair list of each official file, padded to its exact size."""
    import numpy as np
    sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
    from sky_ext_synth import cheb_segment, spk_bytes

    from game.engine1.adapters import dated_sky as D
    from game.sky import ext_manifest as M
    from game.sky import source_catalog as SC

    raw = SC.CATALOG_PATH.read_bytes()
    cat, man = SC.loads(raw), M.load()
    used = {b["naif_id"]: b for b in cat["bodies"]}
    out.mkdir(parents=True, exist_ok=True)
    nodes = np.cos(np.pi * (np.arange(8) + 0.5) / 8)
    inv = np.linalg.inv(np.polynomial.chebyshev.chebvander(nodes, 7))
    lo, hi = -5.1777e9, 3.1899e9
    for name in D.SATELLITE_FILES:
        key = next(k for k, s in cat["sources"].items() if s["title"] == name)
        kernel, segs = cat["sources"][key]["kernel"], []
        for i, (t, c) in enumerate(man["files"][name]["header_pairs"]):
            b = used.get(t)
            period = 86400.0 * (360.0 / abs(b["rotation"]["prime_meridian"][1]) if b else 3.0e4)
            step = period / 4.0
            n = int((hi - lo) / step) + 1
            r = 1.2e5 + 3.0e4 * i
            mid = lo + (np.arange(n) + 0.5) * step
            w = 2 * np.pi / period
            ph = (mid[:, None] + nodes[None, :] * step / 2) * w + i
            val = np.stack([r * np.cos(ph), r * np.sin(ph), 0.05 * r * np.sin(ph)], 1)  # (n, 3, 8)
            segs.append(cheb_segment(t, c, val @ inv.T, lo, step))
        body = spk_bytes(segs, "SYNTHETIC timing fixture, not an ephemeris")
        size = kernel["bytes"]
        if len(body) > size:
            raise SystemExit(f"{name}: {len(body)} bytes of segments do not fit into {size}")
        h, block = hashlib.md5(body), os.urandom(1 << 22)
        with (out / name).open("wb") as f:
            f.write(body)
            left = size - len(body)
            while left:
                part = block[:min(left, len(block))]
                f.write(part)
                h.update(part)
                left -= len(part)
        kernel["md5"] = man["files"][name]["md5"] = h.hexdigest()
        print(name, size, f"{len(segs)} segments, {len(body)} bytes of them", flush=True)
    text = json.dumps(cat, ensure_ascii=False, indent=1).encode("utf-8")
    man["catalogue"]["sha256"] = hashlib.sha256(text).hexdigest()
    (out / "catalog.json").write_bytes(text)
    (out / "manifest.json").write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")


def use_fixture(folder: Path) -> None:
    from game.sky import ext_manifest as M
    from game.sky import source_catalog as SC

    SC.CATALOG_PATH = folder / "catalog.json"
    man = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    M.load = lambda *a, **k: man


# ------------------------------------------------------------------------------------------------ one process
def mapped(folder: Path) -> int | None:
    p = Path("/proc/self/maps")
    return sum(str(folder) + "/" in x for x in p.read_text().splitlines()) if p.exists() else None


def child(a: dict) -> dict:
    os.environ["EARTHTOSPACE_ENGINE1"] = "1"
    os.environ["EARTHTOSPACE_SKY_KERNEL_DIR"] = a["kernels"]
    os.environ["EARTHTOSPACE_SKY_SATELLITES"] = "1"
    sat = Path(a["satellites"])
    os.environ["EARTHTOSPACE_SKY_SATELLITE_DIR"] = str(sat)
    if a["synthetic"]:
        use_fixture(sat)
    import threading

    from PySide6.QtCore import QEvent, QObject, QTimer, Signal
    from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QStackedWidget, QWidget

    import game.engine1 as E
    from game.engine1.adapters import dated_sky as D

    marks: list = []  # (step, file, ms) taken the same way in both trees: around the functions both have
    from game.sky import ext_provider as X
    from game.sky import provider as P

    def around(owner, name, step, label=lambda *x: ""):
        real = getattr(owner, name)

        def timed(*x, **k):
            t = time.perf_counter()
            try:
                return real(*x, **k)
            finally:
                marks.append((step, label(*x), (time.perf_counter() - t) * 1000.0))
        setattr(owner, name, timed)

    around(P, "resolve_kernel_dir", "exists")
    file = lambda *x: Path(x[0]).name  # noqa: E731
    if hasattr(X, "_md5"):  # before the change
        around(P, "_sha256", "hash", file)
        around(X, "_md5", "hash", file)
    else:
        around(P, "hash_file", "hash", file)
        around(X, "hash_file", "hash", file)
    around(P, "SpkKernel", "parse", file)
    around(P, "BinaryPck", "parse", file)
    around(X, "SpkFile", "parse", file)
    around(D, "open_sky", "provider", lambda *x: "base")
    around(D, "open_satellites", "provider", lambda *x: "satellites")

    from game.engine1.widget import Engine1GL

    painted: list = []
    paint = Engine1GL.paintGL

    def paint_and_note(self):
        paint(self)
        if self.last_frame is not None:
            painted.append(time.perf_counter())
    Engine1GL.paintGL = paint_and_note
    app = QApplication([])

    class Worker(QObject):
        load_finished = Signal(object)

        def read_snapshot(self):
            return None

    class Win(QMainWindow):
        def __init__(self):
            super().__init__()
            self._view_stack = QStackedWidget()
            self._view_stack.addWidget(QWidget())
            self.setCentralWidget(self._view_stack)
            self._lbl_status = QLabel()
            self.worker = Worker()
            self.scenario_meta = type("M", (), {"start_year": 2035})()
            self.current_diff = type("D", (), {"render_frame": type("F", (), {"week": 0})()})()
            self.resize(1280, 720)

        def layer_unlocked(self, _layer):
            return True

    win = Win()
    ctl = E.install(win)
    win.show()
    gaps: list = []
    checking: list = []  # the same, while the background check runs
    last = [time.perf_counter()]
    beat = QTimer()
    beat.setInterval(2)

    def on_beat():
        now = time.perf_counter()
        gaps.append((now - last[0]) * 1000.0)
        if getattr(ctl, "load", None) is not None:
            checking.append(gaps[-1])
        last[0] = now
    beat.timeout.connect(on_beat)
    beat.start()

    def pump(cond, limit: float) -> bool:
        end = time.perf_counter() + limit
        while not cond():
            if time.perf_counter() > end:
                return False
            app.processEvents()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            time.sleep(0.0005)
        return True

    pump(lambda: len(gaps) > 100, 5)
    rep: dict = {"module": str(Path(D.__file__).resolve()), "threads_start": threading.active_count()}

    def opened(key: str) -> None:
        gaps.clear()
        checking.clear()
        last[0] = t = time.perf_counter()
        QTimer.singleShot(0, ctl.action.trigger)  # inside the event loop, like a key press
        painted.clear()

        def drawn():  # the page's first complete frame, however the event loop groups making and painting it
            return bool(painted) and ctl.page is not None
        if not pump(drawn, 60):
            raise RuntimeError(f"no frame: {win._lbl_status.text()} {ctl.last_error}")
        pump(lambda n=len(gaps): len(gaps) > n + 5, 5)  # the beat after the frame counts the work before it
        rep[key] = {"first_frame_ms": (painted[0] - t) * 1000.0, "longest_block_ms": max(gaps),
                    "block_while_checking_ms": max(checking, default=0.0),
                    "blocks_over_50ms": sorted((round(g, 1) for g in gaps if g > 50.0), reverse=True)[:6]}

    if a["mode"] == "open":
        opened("cold")
        rep["marks"] = [m for m in marks]
        rep["report"] = {k: v for k, v in getattr(ctl, "open_report", {}).items() if k != "files"}
        ses = ctl.session
        rep["bodies"] = {"dated": bool(ses.dated), "drawn": len(ses.scene.sky(ses.t_s).pos)}
        rep["mapped_open"] = mapped(sat)
        ctl.close()
        pump(lambda n=len(gaps): len(gaps) > n + 5, 5)
        marks.clear()
        opened("warm")
        rep["warm_hashes"] = sum(m[0] == "hash" for m in marks)
        h = hashlib.sha256()
        for y, mo in YEARS.values():
            ses.scene.set_start_year(y)
            inst = ses.scene.sky((mo - 1) * 30.0 * 86400.0)
            for k in sorted(inst.pos):
                h.update(k.encode() + inst.pos[k].tobytes() + (inst.rot[k].tobytes() if k in inst.rot else b"-"))
        h.update(repr([(n, f.status, f.check, f.detail) for n, f in sorted(ctl.source.satellites.sky.files.items())]).encode())
        rep["values_sha256"] = h.hexdigest()
    else:
        out: dict = {}
        t0 = time.perf_counter()
        QTimer.singleShot(0, ctl.action.trigger)

        def cancel():
            out["handled_ms"] = (time.perf_counter() - t0) * 1000.0
            load = getattr(ctl, "load", None)
            if load is None:
                return
            t = time.perf_counter()
            ctl.cancel_load()
            out["cancel_call_ms"] = (time.perf_counter() - t) * 1000.0
            while not load.join(0):  # measured without the window's help
                time.sleep(0.0002)
            out["thread_ended_ms"] = (time.perf_counter() - t) * 1000.0
            out["mapped_after"] = mapped(sat)
            out["threads_after"] = threading.active_count()
        QTimer.singleShot(300, cancel)
        pump(lambda: "handled_ms" in out, 300)
        pump(lambda n=len(gaps): len(gaps) > n + 20, 5)
        out["page_after"] = ctl.page is not None
        out["back_on_first_view"] = win._view_stack.currentIndex() == 0
        rep["cancel"] = out
        if ctl.page is not None:  # before the change: the cancel came too late, the page is open
            ctl.close()
        opened("reopened")
    t = time.perf_counter()
    win.close()
    rep["close_ms"] = (time.perf_counter() - t) * 1000.0
    rep["dispose_errors"], rep["mapped_end"], rep["threads_end"] = ctl.dispose_errors, mapped(sat), threading.active_count()
    sys.path.insert(0, str(ROOT / "tools"))
    from proc_memory import measure
    rep["memory"] = measure()
    rep["ended_at"] = time.time()  # the window is gone; sample() measures how long the process outlives it
    return rep


# ------------------------------------------------------------------------------------------------ comparison
def drop_cache(folders) -> None:
    for d in folders:
        for f in Path(d).glob("*.b*"):
            fd = os.open(f, os.O_RDONLY)
            try:
                os.fsync(fd)
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(fd)


def sample(tree: Path, a: dict, drop: bool) -> dict:
    if drop:
        drop_cache((a["kernels"], a["satellites"]))
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import importlib.util as u; "
            "s = u.spec_from_file_location('co', sys.argv[2]); m = u.module_from_spec(s); s.loader.exec_module(m); "
            "print('RESULT' + json.dumps(m.child(json.loads(sys.argv[3]))))")
    env = {**os.environ, "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, "-c", code, str(tree), str(Path(__file__).resolve()), json.dumps(a)], cwd=tree,
                       env=env, capture_output=True, text=True, encoding="utf-8", timeout=900)
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT")), None)
    if line is None:
        raise RuntimeError(f"{tree}: exit {p.returncode}\n{p.stdout[-500:]}\n{p.stderr[-3000:]}")
    rep = json.loads(line[6:])
    if not Path(rep["module"]).is_relative_to(tree):
        raise RuntimeError(f"measured {rep['module']}, not {tree}")
    rep["process_exit"] = p.returncode
    rep["process_end_ms"] = (time.time() - rep["ended_at"]) * 1000.0
    return rep


def run(a) -> int:
    import numpy as np
    trees = {"before": a.base.resolve(), "after": ROOT}
    sat = (a.synthetic or a.satellites).resolve()
    arg = {"kernels": str(a.kernels.resolve()), "satellites": str(sat), "synthetic": a.synthetic is not None}
    raw: dict = {"before": [], "after": [], "cancel_before": [], "cancel_after": []}
    for i in range(a.samples):
        for side in (("before", "after"), ("after", "before"))[i % 2]:
            raw[side].append(sample(trees[side], {**arg, "mode": "open"}, a.drop))
    for side, n in (("before", min(1, a.cancels)), ("after", a.cancels)):
        for _ in range(n):
            raw[f"cancel_{side}"].append(sample(trees[side], {**arg, "mode": "cancel"}, a.drop))

    def stat(v):
        return {"median": round(float(np.median(v)), 1), "max": round(float(max(v)), 1), "n": len(v)}

    rep: dict = {"os": platform.platform(), "python": platform.python_version(), "cpus": os.cpu_count(),
                 "satellites": "SYNTHETIC" if a.synthetic else "official", "disk_cache_dropped": a.drop, "ms": {}}
    for side in trees:
        r = raw[side]
        d = rep["ms"][side] = {}
        for w in ("cold", "warm"):
            for k in ("first_frame_ms", "longest_block_ms"):
                d[f"{w}.{k}"] = stat([x[w][k] for x in r])
        for step in ("exists", "hash", "parse", "provider"):
            for name in sorted({m[1] for m in r[0]["marks"] if m[0] == step}):
                d[f"{step} {name}".strip()] = stat([sum(m[2] for m in x["marks"] if m[:2] == [step, name]) for x in r])
        d["window_close_ms"] = stat([x["close_ms"] for x in r])
        d["process_end_after_close_ms"] = stat([x["process_end_ms"] for x in r])
        d["memory_peak_mib"] = stat([x["memory"].get("peak_mib", 0.0) for x in r])
    rep["ms"]["after"]["cold.block_while_checking_ms"] = stat([x["cold"]["block_while_checking_ms"] for x in raw["after"]])
    for k in ("check_ms", "session_ms", "page_ms"):
        rep["ms"]["after"][k] = stat([x["report"][k] for x in raw["after"]])
    c = [x["cancel"] for x in raw["cancel_after"]]
    if c:
        rep["cancel_after"] = {k: stat([x[k] for x in c]) for k in ("handled_ms", "cancel_call_ms", "thread_ended_ms")}
    if raw["cancel_before"]:
        rep["cancel_before"] = {"handled_ms": raw["cancel_before"][0]["cancel"]["handled_ms"]}
    every = [x for v in raw.values() for x in v]
    linux = mapped(sat) is not None
    checks = {
        "same_values": len({x["values_sha256"] for s in trees for x in raw[s]}) == 1,
        "29_bodies": all(x["bodies"] == {"dated": True, "drawn": 29} for s in trees for x in raw[s]),
        "warm_reads_no_file": all(x["warm_hashes"] == 0 for s in trees for x in raw[s]),
        "nothing_mapped_at_the_end": all(x["mapped_end"] == (0 if linux else None) for x in every),
        "clean_exit": all(x["process_exit"] == 0 and x["dispose_errors"] == [] and x["threads_end"] <= x["threads_start"]
                          for x in every),
        "cancel_leaves_nothing": all(x["mapped_after"] == (0 if linux else None) and not x["page_after"]
                                     and x["back_on_first_view"] and x["threads_after"] <= y["threads_start"]
                                     for x, y in zip(c, raw["cancel_after"]))}
    rep["checks"], rep["ok"], rep["raw"] = checks, all(checks.values()), raw
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "cold_open.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    keys = [*rep["ms"]["before"], *(k for k in rep["ms"]["after"] if k not in rep["ms"]["before"])]
    print(f"{'ms, median / max':34s}{'before':>20s}{'after':>20s}")
    for k in keys:
        cell = lambda s: (f"{rep['ms'][s][k]['median']:.1f} / {rep['ms'][s][k]['max']:.1f}" if k in rep["ms"][s] else "-")  # noqa: E731
        print(f"{k:34s}{cell('before'):>20s}{cell('after'):>20s}")
    print("cancel before", rep.get("cancel_before"), "\ncancel after", rep.get("cancel_after"), "\nchecks", checks)
    return 0 if rep["ok"] else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--out", required=True, type=Path)
    r = sub.add_parser("run")
    r.add_argument("--base", required=True, type=Path)
    r.add_argument("--kernels", required=True, type=Path)
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--synthetic", type=Path)
    g.add_argument("--satellites", type=Path)
    r.add_argument("--samples", type=int, default=3)
    r.add_argument("--cancels", type=int, default=3)
    r.add_argument("--drop", action="store_true")
    r.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    out = a.out.resolve()
    if out == ROOT or ROOT in out.parents:
        ap.error("--out must be outside the repository")
    if a.cmd == "make":
        make(out)
        return 0
    return run(a)


if __name__ == "__main__":
    raise SystemExit(main())
