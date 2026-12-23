"""CI hardening: the Windows job uploads its reports only when the artifact guard passed (and never after a cancel).

The workflow files are plain data, so the conditions are checked here by parsing them; the real Actions behaviour (healthy, earlier failure,
binary decoy, oversize decoy, cancel) is shown by .github/workflows/installer-report-guard-selftest.yml with harmless decoys."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
REAL = yaml.safe_load((ROOT / ".github/workflows/installer-foundation.yml").read_text(encoding="utf-8"))
SELF = yaml.safe_load((ROOT / ".github/workflows/installer-report-guard-selftest.yml").read_text(encoding="utf-8"))
UPLOAD_IF = "${{ !cancelled() && steps.report_guard.outcome == 'success' }}"
GUARD_IF = "${{ !cancelled() }}"


def _steps(wf, job):
    return wf["jobs"][job]["steps"]


def _real_windows():
    return _steps(REAL, "foundation-windows")


def _index(steps, pred):
    return next(i for i, s in enumerate(steps) if pred(s))


def test_guard_step_has_the_id_and_runs_after_failures_but_not_after_a_cancel():
    guard = next(s for s in _real_windows() if s.get("id") == "report_guard")
    assert guard["if"] == GUARD_IF
    assert "continue-on-error" not in guard  # a failing guard must fail the job
    assert "binary or a very large file" in guard["run"]  # the previous safety conditions are still in the script
    for ext in (".exe", ".dll", ".pyd", ".msi", ".zip", ".glb", ".bsp"):
        assert f"'{ext}'" in guard["run"]
    assert "20MB" in guard["run"]


def test_upload_condition_is_exactly_not_cancelled_and_guard_succeeded_and_nothing_else_changed():
    steps = _real_windows()
    gi = _index(steps, lambda s: s.get("id") == "report_guard")
    up = steps[gi + 1]
    assert up["uses"] == "actions/upload-artifact@v4" and up["if"] == UPLOAD_IF  # directly after the guard
    assert up["with"] == {"name": "installer-foundation-windows", "path": "reports/", "if-no-files-found": "warn"}
    assert "always()" not in str(up["if"])
    assert gi + 2 == len(steps)  # nothing runs between or after that could change reports/ before the upload


def test_no_step_of_the_windows_job_uploads_reports_unconditionally():
    for s in _real_windows():
        if str(s.get("uses", "")).startswith("actions/upload-artifact"):
            assert "report_guard" in str(s.get("if")) and "always()" not in str(s.get("if"))


def _would_upload(cancelled: bool, guard_outcome: str) -> bool:
    """The upload condition, evaluated the way Actions does (outcome is 'skipped' when the guard step did not run)."""
    return (not cancelled) and guard_outcome == "success"


@pytest.mark.parametrize("cancelled,guard,expected,why", [
    (False, "success", True, "healthy run"),
    (False, "success", True, "an earlier step failed but the reports are clean: failure evidence is kept"),
    (False, "failure", False, "the guard found a binary or an oversized file"),
    (False, "skipped", False, "the guard did not run"),
    (False, "cancelled", False, "the guard itself was cancelled"),
    (True, "success", False, "the run was cancelled"),
    (True, "skipped", False, "cancelled before the guard"),
])
def test_truth_table_of_the_upload_condition(cancelled, guard, expected, why):
    assert _would_upload(cancelled, guard) is expected, why


def test_the_selftest_workflow_uses_the_same_guard_script_and_the_same_upload_condition():
    real_guard = next(s for s in _real_windows() if s.get("id") == "report_guard")
    steps = _steps(SELF, "guard-selftest")
    guard = next(s for s in steps if s.get("id") == "report_guard")
    assert guard["run"] == real_guard["run"] and guard["if"] == real_guard["if"]
    assert guard["continue-on-error"] is True  # only so the selftest can go on and verify that nothing was uploaded
    up = next(s for s in steps if s.get("id") == "upload")
    assert up["if"] == UPLOAD_IF
    assert next(s for s in steps if s.get("name", "").startswith("Verify"))["if"] == "always()"


def test_selftest_decoys_are_harmless_text_and_never_a_real_binary_or_a_secret():
    text = (ROOT / ".github/workflows/installer-report-guard-selftest.yml").read_text(encoding="utf-8")
    assert "decoy: harmless text, not a program" in text and "SetLength(21MB)" in text
    for forbidden in ("EarthtoSpace_Setup", "STAGE_MANIFEST", "dist\\", "secrets.", "TOKEN="):
        assert forbidden not in text.replace("GH_TOKEN: ${{ github.token }}", "")


def test_selftest_expectations_cover_every_case():
    verify = next(s for s in _steps(SELF, "guard-selftest") if s.get("name", "").startswith("Verify"))["run"]
    for case, outcomes in {"healthy": "'success','success','success'", "earlier-failure": "'failure','success','success'", "decoy-binary": "'success','failure','skipped'",
                           "oversize": "'success','failure','skipped'", "cancel": "'success','skipped','skipped'"}.items():
        assert f"'{case}'" in verify and outcomes in verify


def test_pyyaml_is_a_dev_only_dependency_so_a_fresh_developer_environment_can_collect_this_file():
    """This file imports yaml. It must come with `pip install -e .[dev]` (the CI installs exactly that), and must never become a runtime
    or bundled dependency."""
    import tomllib

    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = [d.lower().replace("_", "-") for d in meta["project"]["optional-dependencies"]["dev"]]
    assert any(d.startswith("pyyaml>=") for d in dev)
    runtime = " ".join(meta["project"].get("dependencies", [])).lower()
    assert "yaml" not in runtime
    hidden = [ln for ln in (ROOT / "build" / "build_windows.ps1").read_text(encoding="utf-8").splitlines() if "hidden-import" in ln]
    assert hidden and not any("yaml" in ln.lower() for ln in hidden)  # not added to the packaged program
    assert "yaml" not in (ROOT / "build" / "installer_stable1.iss").read_text(encoding="utf-8").lower()
