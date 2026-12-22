"""Scope shared by the two M4-6 review suites. Their historical BASE is independent of this comparison."""

from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
PR29 = "d16833a640f0805ba192788cd2a063088c80b523"
PR30 = "4299b291c502cba532d5a10e51f64fe24ccab716"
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


def integration_base():
    if shutil.which("git") is None:
        pytest.skip("git ??")
    if subprocess.run(["git", "cat-file", "-e", PR29 + "^{commit}"], cwd=ROOT, capture_output=True).returncode:
        pytest.skip("PR 29 ?? ??? ? ????? ??")
    # The unmerged head is still based on PR 29. Only the pinned PR 30 may advance the comparison.
    if subprocess.run(["git", "cat-file", "-e", PR30 + "^{commit}"], cwd=ROOT, capture_output=True).returncode:
        return PR29
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", PR30, "HEAD"], cwd=ROOT)
    assert ancestor.returncode in (0, 1)
    if ancestor.returncode == 1:
        return PR29
    assert _git("rev-parse", PR30 + "^1") == PR29
    assert set(_git("diff", "--name-only", PR29, PR30).splitlines()) == C_FILES
    return PR30


def git_diff(base, paths):
    return _git("diff", "--name-only", base, "--", *paths)


def is_stock_path(path, root=ROOT):
    root = root.resolve()
    candidate = (root / path).resolve()
    return candidate.is_relative_to(root / "data") and "review" not in candidate.relative_to(root).parts
