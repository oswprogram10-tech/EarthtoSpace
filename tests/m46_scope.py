"""Scope shared by the two M4-6 review suites. Their historical BASE is independent of this comparison."""

from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
PR29 = "d16833a640f0805ba192788cd2a063088c80b523"
PR30 = "4299b291c502cba532d5a10e51f64fe24ccab716"
# Latest main merged into the PR 32 head by a normal merge (user-approved). Once it is in HEAD it is the comparison base,
# so the runtime delta checked below is still only the R2-23 closeout.
MAIN_6F5 = "6f5098c598bf4a41bd21c3d615c6f10996149698"
# What main gained after 6f5098c, one entry per user-approved merge into this head: commit, tree, pull requests since the
# entry before, and exactly the files they changed. When main moves on, an approved merge adds an entry here and nothing
# else changes; main work without an entry counts as this candidate's own and is refused by the two suites.
MAIN_STEPS = (
    ("8ba1a35ca2e3321f7a0bf821c50ad464af1c66e1", "521f63573a3ef87126ef4625454def5ba5789355", 2, {  # PR 37, PR 38
        "docs/HANDOFF.md",
        "docs/m5b_arcadia_settlement_flow_r1_report.md",
        "docs/m5d_sky_kernel_sources.md",
        "docs/m5d_sky_kernel_status_r1_report.md",
        "game/core/engine.py",
        "game/core/experiment_save.py",
        "game/core/loader.py",
        "game/core/persistence.py",
        "game/engine1/adapters/dated_sky.py",
        "game/engine1/session.py",
        "game/engine1/widget.py",
        "game/sky/provider.py",
        "game/sky/status.py",
        "game/space/settlement.py",
        "game/ui/country_select.py",
        "game/ui/panels/settlement_tab.py",
        "game/ui/panels/space_agency_panel.py",
        "game/ui/worker.py",
        "tests/sky_kernel_fixture.py",
        "tests/test_m5b_arcadia_passengers.py",
        "tests/test_sky_date_panel_sync.py",
        "tests/test_sky_kernel_status.py",
        "tools/m5b_arcadia_passenger_flow.py",
        "tools/m5b_settlement_app_smoke.py",
        "tools/sky_kernel_status.py",
    }),
)
C_FILES = {
    "docs/HANDOFF.md",
    "docs/m5c_regional_colony_law_r1/crisis_2035_seed42.json",
    "docs/m5c_regional_colony_law_r1/parity.json",
    "docs/m5c_regional_colony_law_r1_report.md",
    "game/ai/layers.py",
    "game/core/commands.py",
    "game/core/snapshot.py",
    "game/politics/independence.py",
    "game/politics/registry.py",
    "game/ui/panels/politics_panel.py",
    "tests/test_m5c_regional_colony_law.py",
    "tools/m5c_regional_law_check.py",
}


def _git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def _in_head(commit):
    if subprocess.run(["git", "cat-file", "-e", commit + "^{commit}"], cwd=ROOT, capture_output=True).returncode:
        return False
    found = subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=ROOT)
    assert found.returncode in (0, 1)
    return found.returncode == 0


def integration_base():
    if shutil.which("git") is None:
        pytest.skip("git ??")
    if subprocess.run(["git", "cat-file", "-e", PR29 + "^{commit}"], cwd=ROOT, capture_output=True).returncode:
        pytest.skip("PR 29 ?? ??? ? ????? ??")
    # The unmerged head is still based on PR 29. Only the pinned PR 30, then the pinned main
    # 6f5098c and then the entries of MAIN_STEPS may advance it.
    if subprocess.run(["git", "cat-file", "-e", PR30 + "^{commit}"], cwd=ROOT, capture_output=True).returncode:
        return PR29
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", PR30, "HEAD"], cwd=ROOT)
    assert ancestor.returncode in (0, 1)
    if ancestor.returncode == 1:
        return PR29
    assert _git("rev-parse", PR30 + "^1") == PR29
    assert set(_git("diff", "--name-only", PR29, PR30).splitlines()) == C_FILES
    if not _in_head(MAIN_6F5):
        return PR30
    assert subprocess.run(["git", "merge-base", "--is-ancestor", PR30, MAIN_6F5], cwd=ROOT).returncode == 0
    base = MAIN_6F5
    for commit, tree, pull_requests, files in MAIN_STEPS:
        if not _in_head(commit):
            return base
        assert _git("rev-parse", commit + "^{tree}") == tree
        assert _git("rev-parse", f"{commit}~{pull_requests}") == base  # first parents: main's own merges, nothing between
        assert set(_git("diff", "--name-only", "--no-renames", base, commit).splitlines()) == files
        base = commit
    return base


def git_diff(base, paths):
    return _git("diff", "--name-only", base, "--", *paths)


def is_stock_path(path, root=ROOT):
    root = root.resolve()
    candidate = (root / path).resolve()
    return candidate.is_relative_to(root / "data") and "review" not in candidate.relative_to(root).parts
