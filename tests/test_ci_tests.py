"""BE-01 regression tests: CI runner verdict integrity, environment recording, and partition checks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tools import ci_tests

ROOT = Path(__file__).resolve().parents[1]


def _run_temp_suite(tmp_path: Path, monkeypatch, suite_name: str, test_source: str, extra_args=()):
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir(exist_ok=True)
    test_file = tests_dir / "test_sample.py"
    test_file.write_text(test_source, encoding="utf-8")
    monkeypatch.setitem(ci_tests.SUITES, suite_name, [*extra_args, str(test_file)])
    rc = ci_tests.run_suite(suite_name, root=tmp_path)
    summary = json.loads((tmp_path / "reports" / f"{suite_name}-summary.json").read_text(encoding="utf-8"))
    return rc, summary


def test_ci_runner_records_python_and_dependency_versions():
    env = ci_tests.collect_environment(ROOT)
    assert env["python"]
    assert env["platform"]
    for pkg in ("numpy", "numba", "pytest", "PySide6"):
        assert pkg in env["packages"]
        assert env["packages"][pkg] != "not_installed"


def test_ci_runner_fails_on_isolated_failing_test(tmp_path, monkeypatch):
    rc, summary = _run_temp_suite(
        tmp_path,
        monkeypatch,
        "audit_fail",
        'def test_deliberate_failure():\n    assert 1 == 2, "isolated failure"\n',
    )
    assert rc == 1
    assert summary["verdict"] == "FAIL"
    assert summary["counts"]["failed"] == 1
    assert summary["counts"]["passed"] == 0


def test_ci_runner_rejects_all_skipped_suite_as_not_run(tmp_path, monkeypatch):
    rc, summary = _run_temp_suite(
        tmp_path,
        monkeypatch,
        "audit_all_skip",
        'import pytest\ndef test_skipped():\n    pytest.skip("unavailable")\n',
    )
    assert rc == ci_tests.EXIT_NO_PASSED
    assert summary["verdict"] == "NOT_RUN"
    assert summary["counts"]["passed"] == 0
    assert summary["counts"]["skipped"] == 1


def test_ci_runner_rejects_all_xfail_suite_as_not_run(tmp_path, monkeypatch):
    rc, summary = _run_temp_suite(
        tmp_path,
        monkeypatch,
        "audit_all_xfail",
        'import pytest\n@pytest.mark.xfail(reason="known")\ndef test_xf():\n    assert False\n',
    )
    assert rc == ci_tests.EXIT_NO_PASSED
    assert summary["verdict"] == "NOT_RUN"
    assert summary["counts"]["passed"] == 0
    assert summary["counts"]["xfailed"] == 1


def test_ci_runner_rejects_empty_collection(tmp_path, monkeypatch):
    rc, summary = _run_temp_suite(
        tmp_path,
        monkeypatch,
        "audit_empty",
        "def test_ok():\n    assert True\n",
        extra_args=("-k", "no_match_999"),
    )
    assert rc == 5
    assert summary["verdict"] == "NOT_RUN"
    assert summary["counts"]["total"] == 0


def test_ci_runner_cleans_stale_junit_on_collection_error(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    stale = reports / "audit_err-junit.xml"
    stale.write_text(
        '<testsuites><testsuite name="stale" tests="1"><testcase name="stale_pass"/></testsuite></testsuites>',
        encoding="utf-8",
    )
    rc, summary = _run_temp_suite(tmp_path, monkeypatch, "audit_err", "def broken(:\n    pass\n")
    assert rc == 2
    assert summary["verdict"] == "ERROR"
    assert summary["counts"]["errors"] >= 1
    assert "stale_pass" not in stale.read_text(encoding="utf-8")


def test_ci_runner_distinguishes_pass_and_pass_with_skips(tmp_path, monkeypatch):
    rc, summary = _run_temp_suite(
        tmp_path,
        monkeypatch,
        "audit_mixed",
        'import pytest\ndef test_ok():\n    assert True\ndef test_sk():\n    pytest.skip("optional")\n',
    )
    assert rc == 0
    assert summary["verdict"] == "PASS_WITH_SKIPS"
    assert summary["counts"]["passed"] == 1
    assert summary["counts"]["skipped"] == 1


def test_ci_runner_detects_duplicate_junit_entries(tmp_path):
    xml = tmp_path / "dup.xml"
    xml.write_text(
        '<testsuites><testsuite name="pytest" tests="2">'
        '<testcase classname="tests.t" name="test_dup" time="0.01"/>'
        '<testcase classname="tests.t" name="test_dup" time="0.01"/>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    summary = ci_tests.summarize_junit(xml)
    assert summary["duplicate_tests"] == ["tests.t::test_dup"]
    verdict, rc = ci_tests.evaluate_suite_result(0, summary)
    assert verdict == "ERROR" and rc != 0


def test_ci_workflow_has_no_feature_branch_hardcoded():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "astra-be-01-ci" not in workflow
    assert "--verify-partitions" in workflow
    assert "-summary.json" in workflow


def test_ci_windows_suite_blocked_on_non_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(SystemExit) as exc:
        ci_tests.main(["windows"])
    assert exc.value.code != 0


def test_ci_partitions_are_exact_and_disjoint():
    ok, report = ci_tests.verify_partitions(ROOT)
    assert ok, report
    assert report["overlap"] == []
    assert report["missing_from_partitions"] == []
    assert report["extra_in_partitions"] == []


# CLAUDE ASTRA-AUDIT-02 BE01-N01: every GL-dependent node that skips in the Linux ui job must be in a
# suite that runs on a GL desktop, and skips must reach the job summary (a green job hid them).
def test_gl_skips_in_linux_ui_job_are_covered_by_windows_gpu_suite():
    gpu = set(ci_tests.SUITES["windows-gpu"])
    for node in ("tests/test_d04_gpu_renderer.py::test_d04_real_window_uses_gpu_path",
                 "tests/test_globe_widget.py::test_real_window_globe_image_and_picking_agree",
                 "tests/test_m4_2_ui_1836.py::test_markers_are_painted_on_the_globe"):
        assert node in gpu
        assert (ROOT / node.split("::")[0]).is_file()
        assert f"def {node.split('::')[1]}(" in (ROOT / node.split("::")[0]).read_text(encoding="utf-8")


def test_step_summary_lists_skipped_nodes(tmp_path, monkeypatch):
    summary = tmp_path / "step.md"
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    test_file = tests_dir / "test_sample.py"
    test_file.write_text('import pytest\ndef test_ok():\n    pass\ndef test_gl():\n    pytest.skip("no GL")\n', encoding="utf-8")
    monkeypatch.setitem(ci_tests.SUITES, "audit_summary", [str(test_file)])
    rc = ci_tests.run_suite("audit_summary", root=tmp_path, step_summary=str(summary))
    text = summary.read_text(encoding="utf-8")
    assert rc == 0 and "PASS_WITH_SKIPS" in text and "test_gl" in text and "no GL" in text


def test_run_suite_ignores_the_job_summary_of_the_surrounding_ci_job(tmp_path, monkeypatch):
    """The headless job runs these tests with GITHUB_STEP_SUMMARY set: their temporary suites (including
    deliberate failures) must not appear in the real job summary."""
    summary = tmp_path / "job-summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    rc, _ = _run_temp_suite(tmp_path, monkeypatch, "audit_fail_isolated", "def test_bad():\n    assert 1 == 2\n")
    assert rc == 1
    assert not summary.exists()
