"""Run one CI partition from the repository root with JUnit/environment verification."""

from __future__ import annotations

import argparse
import importlib.metadata as importlib_metadata
import json
import os
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Keep mixed Qt/worker modules together so the headless job needs no display.
UI = (
    "b2_fix02_cargo",
    "b2_fix03_cargo_ids",
    "b2_validation02_load_atomicity",
    "d02_save_load",
    "d04_gpu_renderer",
    "globe_gpu",
    "globe_widget",
    "m2_playable",
    "m3_ui",
    "m4_1_globe_ui",
    "m4_2_fix_load_meta",
    "m4_2_fix_save_politics",
    "m4_2_fix_ui_width",
    "m4_2_ui_1836",
    "map_zoom_pan",
)
UI_FILES = [f"tests/test_{name}.py" for name in UI]
SUITES = {
    "headless": ["-m", "not slow", "tests", *(f"--ignore={path}" for path in UI_FILES)],
    "ui": ["-m", "not slow", *UI_FILES],
    "slow": ["-m", "slow", "tests"],
    "windows": [
        "tests/test_build_m1_app.py",
        "tests/test_m2_playable.py::test_m2_packaging_artifacts",
    ],
    "windows-gpu": [
        "tests/test_d04_gpu_renderer.py::test_d04_real_window_uses_gpu_path",
        "tests/test_globe_widget.py::test_real_window_globe_image_and_picking_agree",
        # Skips on the Linux offscreen ui job (no GL) and the ui suite never runs on Windows (BE01-N01).
        "tests/test_m4_2_ui_1836.py::test_markers_are_painted_on_the_globe",
    ],
}

TRACKED_PACKAGES = (
    "numpy",
    "numba",
    "PySide6",
    "moderngl",
    "msgpack",
    "zstandard",
    "Pillow",
    "pytest",
    "pytest-benchmark",
    "pyshp",
)

EXIT_NO_PASSED = 6


def write_step_summary(payload: dict, path: str | None) -> None:
    """Append verdict, counts and every skipped/xfailed node to the GitHub job summary (BE01-N01).

    A PASS_WITH_SKIPS job is green; without this the skips are visible only inside the artifact."""
    if not path:
        return
    c = payload["counts"]
    lines = [f"### ci_tests `{payload['suite']}`: **{payload['verdict']}** (exit {payload['exit_code']})", "",
             "| total | passed | failed | errors | skipped | xfailed |", "|---|---|---|---|---|---|",
             f"| {c['total']} | {c['passed']} | {c['failed']} | {c['errors']} | {c['skipped']} | {c['xfailed']} |", ""]
    for key, title in (("skipped_tests", "Skipped (not verified in this job)"), ("xfailed_tests", "Expected failures"),
                       ("failed_tests", "Failed"), ("error_tests", "Errors")):
        if payload[key]:
            lines.append(f"**{title}**")
            lines += [f"- `{t['node']}`: {t['message']}" for t in payload[key]]
            lines.append("")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def collect_environment(root: Path = ROOT) -> dict:
    """Record Python, OS, git SHA, and installed dependency versions."""
    packages: dict[str, str] = {}
    for pkg in TRACKED_PACKAGES:
        try:
            packages[pkg] = importlib_metadata.version(pkg)
        except importlib_metadata.PackageNotFoundError:
            packages[pkg] = "not_installed"
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, stderr=subprocess.DEVNULL, text=True
        ).strip()
        dirty = bool(
            subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=no"],
                cwd=root,
                stderr=subprocess.DEVNULL,
                text=True,
            ).strip()
        )
    except (OSError, subprocess.CalledProcessError):
        commit, dirty = "unknown", True
    return {
        "python": platform.python_version(),
        "python_full": sys.version.splitlines()[0],
        "platform": platform.platform(),
        "sys_platform": sys.platform,
        "machine": platform.machine(),
        "git_commit": commit,
        "git_dirty": dirty,
        "packages": packages,
    }


def summarize_junit(junit_path: Path) -> dict:
    """Parse JUnit XML into explicit passed/failed/errors/skipped/xfailed counts."""
    if not junit_path.is_file():
        return {
            "junit_exists": False,
            "total": 0,
            "passed": 0,
            "failed": 0,
            "errors": 0,
            "skipped": 0,
            "xfailed": 0,
            "duplicate_tests": [],
            "skipped_tests": [],
            "xfailed_tests": [],
            "failed_tests": [],
            "error_tests": [],
        }
    try:
        root = ET.parse(junit_path).getroot()
    except ET.ParseError as exc:
        return {
            "junit_exists": True,
            "parse_error": str(exc),
            "total": 0,
            "passed": 0,
            "failed": 0,
            "errors": 1,
            "skipped": 0,
            "xfailed": 0,
            "duplicate_tests": [],
            "skipped_tests": [],
            "xfailed_tests": [],
            "failed_tests": [],
            "error_tests": [{"node": str(junit_path), "message": f"XML parse error: {exc}"}],
        }

    cases = list(root.iter("testcase"))
    passed = failed = errors = skipped = xfailed = 0
    seen: Counter[str] = Counter()
    skipped_tests: list[dict] = []
    xfailed_tests: list[dict] = []
    failed_tests: list[dict] = []
    error_tests: list[dict] = []

    for case in cases:
        classname = case.attrib.get("classname", "")
        name = case.attrib.get("name", "")
        node = f"{classname}::{name}" if classname else name
        seen[node] += 1
        err_el = case.find("error")
        fail_el = case.find("failure")
        skip_el = case.find("skipped")
        if err_el is not None:
            errors += 1
            error_tests.append({"node": node, "message": err_el.attrib.get("message", "")})
        elif fail_el is not None:
            failed += 1
            failed_tests.append({"node": node, "message": fail_el.attrib.get("message", "")})
        elif skip_el is not None:
            if skip_el.attrib.get("type") == "pytest.xfail":
                xfailed += 1
                xfailed_tests.append({"node": node, "message": skip_el.attrib.get("message", "")})
            else:
                skipped += 1
                skipped_tests.append({"node": node, "message": skip_el.attrib.get("message", "")})
        else:
            passed += 1

    duplicates = sorted(node for node, count in seen.items() if count > 1)
    return {
        "junit_exists": True,
        "total": len(cases),
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "skipped": skipped,
        "xfailed": xfailed,
        "duplicate_tests": duplicates,
        "skipped_tests": skipped_tests,
        "xfailed_tests": xfailed_tests,
        "failed_tests": failed_tests,
        "error_tests": error_tests,
    }


def evaluate_suite_result(pytest_rc: int, summary: dict) -> tuple[str, int]:
    """Determine authoritative verdict and exit code; SKIP/XFAIL/NOT_RUN never pass as 0 when passed == 0."""
    if pytest_rc == 5:
        return "NOT_RUN", 5
    if not summary.get("junit_exists"):
        return "ERROR", pytest_rc if pytest_rc != 0 else 2
    if summary.get("duplicate_tests"):
        return "ERROR", pytest_rc if pytest_rc != 0 else 2
    if summary.get("errors", 0) > 0 or pytest_rc in (2, 3, 4):
        return "ERROR", pytest_rc if pytest_rc != 0 else 2
    if summary.get("failed", 0) > 0 or pytest_rc == 1:
        return "FAIL", pytest_rc if pytest_rc != 0 else 1
    if summary.get("total", 0) == 0 or summary.get("passed", 0) == 0:
        return "NOT_RUN", EXIT_NO_PASSED
    if pytest_rc != 0:
        return "FAIL", pytest_rc
    if summary.get("skipped", 0) > 0 or summary.get("xfailed", 0) > 0:
        return "PASS_WITH_SKIPS", 0
    return "PASS", 0


def _collect_nodes(args: list[str], root: Path = ROOT) -> tuple[int, list[str]]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-o", "addopts=", "--collect-only", "-q", *args],
        cwd=root,
        capture_output=True,
        text=True,
    )
    nodes = [
        line.strip()
        for line in proc.stdout.splitlines()
        if "::" in line and not line.startswith((" ", "=", "-"))
    ]
    return proc.returncode, nodes


def verify_partitions(root: Path = ROOT) -> tuple[bool, dict]:
    """Confirm headless and ui form an exact disjoint partition of all 'not slow' tests."""
    missing_ui_files = [path for path in UI_FILES if not (root / path).is_file()]
    rc_all, all_nodes = _collect_nodes(["-m", "not slow", "tests"], root=root)
    rc_h, h_nodes = _collect_nodes(SUITES["headless"], root=root)
    rc_u, u_nodes = _collect_nodes(SUITES["ui"], root=root)

    s_all, s_h, s_u = set(all_nodes), set(h_nodes), set(u_nodes)
    overlap = sorted(s_h & s_u)
    missing = sorted(s_all - (s_h | s_u))
    extra = sorted((s_h | s_u) - s_all)
    ok = (
        not missing_ui_files
        and rc_all == 0
        and rc_h == 0
        and rc_u == 0
        and len(s_h) > 0
        and len(s_u) > 0
        and not overlap
        and not missing
        and not extra
    )
    report = {
        "ok": ok,
        "missing_ui_files": missing_ui_files,
        "counts": {"all_not_slow": len(s_all), "headless": len(s_h), "ui": len(s_u)},
        "return_codes": {"all_not_slow": rc_all, "headless": rc_h, "ui": rc_u},
        "overlap": overlap,
        "missing_from_partitions": missing,
        "extra_in_partitions": extra,
    }
    return ok, report


def run_suite(suite: str, root: Path = ROOT, step_summary: str | None = None) -> int:
    """Execute one CI suite, validate JUnit XML, write summary+environment JSON, and return verdict exit code."""
    reports_dir = root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    junit_path = reports_dir / f"{suite}-junit.xml"
    summary_path = reports_dir / f"{suite}-summary.json"
    junit_path.unlink(missing_ok=True)
    summary_path.unlink(missing_ok=True)

    env = collect_environment(root)
    print(f"[ci_tests] suite={suite} environment={json.dumps(env, ensure_ascii=False)}", flush=True)

    pytest_rc = subprocess.call(
        [sys.executable, "-m", "pytest", "-ra", f"--junitxml={junit_path}", *SUITES[suite]],
        cwd=root,
    )
    summary = summarize_junit(junit_path)
    verdict, final_rc = evaluate_suite_result(pytest_rc, summary)
    payload = {
        "suite": suite,
        "verdict": verdict,
        "pytest_exit_code": pytest_rc,
        "exit_code": final_rc,
        "environment": env,
        "counts": {
            "total": summary["total"],
            "passed": summary["passed"],
            "failed": summary["failed"],
            "errors": summary["errors"],
            "skipped": summary["skipped"],
            "xfailed": summary["xfailed"],
        },
        "junit_exists": summary["junit_exists"],
        "duplicate_tests": summary["duplicate_tests"],
        "skipped_tests": summary["skipped_tests"],
        "xfailed_tests": summary["xfailed_tests"],
        "failed_tests": summary["failed_tests"],
        "error_tests": summary["error_tests"],
    }
    summary_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    write_step_summary(payload, step_summary)
    print(
        f"[ci_tests] suite={suite} verdict={verdict} exit={final_rc} pytest_rc={pytest_rc} "
        f"counts={json.dumps(payload['counts'])}",
        flush=True,
    )
    return final_rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", nargs="?", choices=SUITES)
    parser.add_argument(
        "--verify-partitions",
        action="store_true",
        help="Verify headless and ui suites exactly partition all 'not slow' tests",
    )
    args = parser.parse_args(argv)
    if args.verify_partitions:
        if args.suite is not None:
            parser.error("--verify-partitions cannot be combined with a suite name")
        ok, report = verify_partitions(ROOT)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if ok else 1
    if args.suite is None:
        parser.error("suite is required unless --verify-partitions is specified")
    if args.suite.startswith("windows") and sys.platform != "win32":
        parser.error("Windows required (NOT_RUN)")
    # Only the real CI run writes the job summary; run_suite() calls from tests (temporary roots) never do.
    return run_suite(args.suite, ROOT, step_summary=os.environ.get("GITHUB_STEP_SUMMARY"))


if __name__ == "__main__":
    sys.exit(main())
