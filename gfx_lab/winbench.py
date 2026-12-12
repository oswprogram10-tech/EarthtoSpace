"""Run the same viewer tests in fresh processes. Results always stay local."""

import argparse, csv, hashlib, json, os, platform, shutil, subprocess, sys, time, traceback
from pathlib import Path
from datetime import datetime, timezone
import psutil

ROOT = Path(__file__).resolve().parents[1]


def verify(root=ROOT):
    total = 0
    for part in ("viewer", "assets_part01"):
        listing = root / (part + "_SHA256SUMS.txt")
        if not listing.is_file():
            if (root / "game/core/engine.py").exists() and not (
                root / "viewer_SHA256SUMS.txt"
            ).exists():
                print("Source checkout, missing ZIP checksums for", part)
                continue
            raise FileNotFoundError(listing)
        for line in listing.read_text(encoding="utf-8").splitlines():
            expected, rel = line.split("  ", 1)
            p = (root / rel).resolve()
            if (
                not p.is_relative_to(root.resolve())
                or hashlib.sha256(p.read_bytes()).hexdigest() != expected
            ):
                raise ValueError("Package mismatch: " + rel)
            total += 1
    if not (root / "gfx_assets/catalog.json").exists():
        raise FileNotFoundError("Extract assets_part01 alongside viewer")
    print("Verified package members", total)
    return total


def hardware(system, renderer):
    value = renderer.lower()
    if system != "Windows" or any(
        x in value
        for x in (
            "llvmpipe",
            "software",
            "basic render",
            "swiftshader",
            "softpipe",
            "gdi generic",
            "warp",
            "virtualbox",
            "vmware",
            "virgl",
            "remote desktop",
            "parallels",
        )
    ):
        return False
    return any(
        x in value
        for x in (
            "nvidia",
            "geforce",
            "quadro",
            "radeon",
            "amd ",
            "intel",
            "arc(tm)",
            "adreno",
        )
    )


class WindowsMemory:
    """Optional Windows WDDM process memory. Keep adapter instances separate."""

    def __init__(self):
        import ctypes as c
        from ctypes import wintypes as w

        self.dll = d = c.WinDLL("pdh")
        self.q = w.HANDLE()
        self.counters = {}
        if d.PdhOpenQueryW(None, 0, c.byref(self.q)):
            raise OSError("PdhOpenQuery")
        for name in ("Dedicated Usage", "Shared Usage"):
            h = w.HANDLE()
            key = chr(92) + "GPU Process Memory(*)" + chr(92) + name
            if not d.PdhAddEnglishCounterW(self.q, key, 0, c.byref(h)):
                self.counters[name] = h
        if not self.counters:
            self.close()
            raise OSError("GPU Process Memory counters unavailable")

    def sample(self, pids):
        import ctypes as c
        from ctypes import wintypes as w

        class Value(c.Structure):
            _fields_ = [("status", w.DWORD), ("value", c.c_longlong)]

        class Item(c.Structure):
            _fields_ = [("instance", w.LPWSTR), ("value", Value)]

        if self.dll.PdhCollectQueryData(self.q):
            return
        for key, h in self.counters.items():
            size, count = w.DWORD(), w.DWORD()
            read = self.dll.PdhGetFormattedCounterArrayW
            read(h, 0x400, c.byref(size), c.byref(count), None)
            if not size.value:
                continue
            buf = c.create_string_buffer(size.value)
            if read(h, 0x400, c.byref(size), c.byref(count), buf):
                continue
            for row in (Item * count.value).from_buffer(buf):
                parts = row.instance.lower().split("_")
                if (
                    len(parts) > 1
                    and parts[0] == "pid"
                    and parts[1].isdigit()
                    and int(parts[1]) in pids
                    and row.value.status in (0, 1)
                ):
                    yield row.instance, key, row.value.value

    def close(self):
        self.dll.PdhCloseQuery(self.q)


def run(dest, quick=False, soak=False):
    now = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%fZ")
    out = dest.resolve() / ("gfx_results_10_" + now)
    out.mkdir(parents=True)
    status = dict(
        utc=now,
        os=platform.system(),
        platform=platform.platform(),
        python=platform.python_version(),
        machine=platform.machine(),
        logical_cpus=psutil.cpu_count(),
        memory_bytes=psutil.virtual_memory().total,
        windows_gpu="NOT_RUN",
        gpu_process_memory="NOT_MEASURED",
        steps={},
        quick=quick,
    )
    counters = None

    def save():
        (out / "result.json").write_text(json.dumps(status, indent=2), encoding="utf-8")

    def step(label, module, *args):
        print("Running", label, flush=True)
        command = [
            sys.executable,
            "-m",
            "gfx_lab." + module,
            "--out",
            str(out / label),
            *args,
        ]
        env = dict(os.environ, GFX_ASSETS=str(ROOT / "gfx_assets"), PYTHONUTF8="1")
        env.pop("GFX_RESEARCH_MODELS", None)
        with (
            (out / (label + ".log")).open("wb") as log,
            (out / "process.csv").open("a", newline="") as mem,
        ):
            writer = csv.writer(mem)
            if not mem.tell():
                writer.writerow(
                    (
                        "step",
                        "elapsed_s",
                        "pid",
                        "rss_bytes",
                        "adapter_instance",
                        "counter",
                        "bytes",
                    )
                )
            begin = time.monotonic()
            with subprocess.Popen(
                command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=env
            ) as proc:
                while proc.poll() is None:
                    try:
                        p = psutil.Process(proc.pid)
                        group = [p, *p.children(recursive=True)]
                        stamp = round(time.monotonic() - begin, 4)
                        for item in group:
                            writer.writerow(
                                (
                                    label,
                                    stamp,
                                    item.pid,
                                    item.memory_info().rss,
                                    "",
                                    "",
                                    "",
                                )
                            )
                        if counters:
                            for instance, key, val in counters.sample(
                                {item.pid for item in group}
                            ):
                                writer.writerow(
                                    (label, stamp, "", "", instance, key, val)
                                )
                                status["gpu_process_memory"] = "WDDM per-instance bytes"
                    except psutil.Error:
                        pass
                    time.sleep(0.25)
            status["steps"][label] = "PASS" if proc.returncode == 0 else "FAILED"
            save()

    try:
        status["verified_files"] = verify()
        if os.name == "nt":
            try:
                counters = WindowsMemory()
            except OSError as exc:
                status["counter_note"] = str(exc)
        opts = ["--frames", "4", "--travel", "40"] if quick else []
        step("reference_01_06", "experiment", "--baseline", *opts)
        step("current_10", "experiment", *opts)
        step("direct_ui", "latency", "--cycles", "1" if quick else "3")
        step("isolated_ui", "latency", "--isolated", "--cycles", "1" if quick else "3")
        step("fragment", "fragments", "--frames", "3" if quick else "60")
        if soak:
            step("soak", "endurance", "--seconds", "1840", "--period", "92")
        gl = out / "current_10/environment.json"
        if gl.exists():
            status["gl"] = json.loads(gl.read_text())
            if hardware(status["os"], status["gl"]["GL_RENDERER"]):
                status["windows_gpu"] = (
                    "RUN_CHECK_RENDERER"
                    if status["steps"]["current_10"] == "PASS"
                    else "FAILED"
                )
        for label in ("direct_ui", "isolated_ui"):
            path = out / label / "switch.csv"
            if path.exists():
                with path.open() as f:
                    rows = [
                        r
                        for r in csv.DictReader(f)
                        if r["stage"].startswith("quality_")
                    ]
                if rows:
                    high = max(float(r["max_gap_ms"]) for r in rows)
                    status[label] = dict(
                        quality_worst_gap_ms=high, goal_50ms=high <= 50
                    )
        status["suite"] = (
            "PASS" if all(v == "PASS" for v in status["steps"].values()) else "FAILED"
        )
    except Exception:
        (out / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
        status["suite"] = "FAILED"
    finally:
        if counters:
            counters.close()
        save()
        print(json.dumps(status, indent=2))
        print("Local ZIP:", shutil.make_archive(str(out), "zip", out), flush=True)
    return int(status["suite"] != "PASS")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--verify", action="store_true")
    p.add_argument("--quick", action="store_true")
    p.add_argument("--soak", action="store_true")
    p.add_argument("--dest", type=Path, default=Path.cwd())
    args = p.parse_args()
    if args.verify:
        verify()
    else:
        sys.exit(run(args.dest, args.quick, args.soak))
