"""The M4-6 scope checks refuse what they are there to refuse: the two real tests run in a throwaway clone of HEAD, once as
it is and once per forbidden change. The repository itself is never touched."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

import m46_scope
from m46_scope import MAIN_STEPS, ROOT, integration_base

CLOSEOUT = "tests/test_m46_1836_closeout.py::test_defaults_1957_2035_belgium_and_engine_are_mains"
POPULATION = "tests/test_m46_1836_pop_candidate.py::test_runtime_defaults_saves_belgium_and_bindings_are_mains"
SUITES = ("tests/m46_scope.py", "tests/test_m46_1836_closeout.py", "tests/test_m46_1836_pop_candidate.py")


def _git(repo, *args):
    who = ["-c", "user.name=scope test", "-c", "user.email=scope@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *who, *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(scope="module")
def clone(tmp_path_factory):
    integration_base()  # skips where git or the pinned history is missing (a shallow checkout)
    repo = tmp_path_factory.mktemp("m46_scope") / "repo"
    _git(ROOT, "clone", "-q", "--shared", "--no-checkout", str(ROOT), str(repo))
    _git(repo, "checkout", "-q", "--detach", _git(ROOT, "rev-parse", "HEAD"))
    for rel in SUITES:
        shutil.copyfile(ROOT / rel, repo / rel)
    _git(repo, "add", "tests")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "the suites under test")
    return repo, _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(clone):
    path, start = clone
    yield path
    _git(path, "checkout", "-q", "--force", "--detach", start)
    _git(path, "clean", "-fdq")


def _failed(repo) -> set[str]:
    env = dict(os.environ, PYTHONPATH=str(repo), PYTHONDONTWRITEBYTECODE="1")
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rf", "-p", "no:cacheprovider", CLOSEOUT, POPULATION],
                         cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    failed = {t for t in (CLOSEOUT, POPULATION) if f"FAILED {t}" in out.stdout}
    summary = out.stdout.strip().splitlines()[-1]
    wanted = [f"{n} {word}" for n, word in ((len(failed), "failed"), (2 - len(failed), "passed")) if n]
    assert all(w in summary for w in wanted) and "error" not in summary, out.stdout[-3000:] + out.stderr[-1000:]
    return failed


def _edit(repo, rel):
    with open(repo / rel, "ab") as f:
        f.write(b"\n# tampered\n" if rel.endswith(".py") else b"\n")


def test_the_candidate_itself_passes(repo):
    assert _failed(repo) == set()


@pytest.mark.parametrize("rel", [
    "game/economy/market.py",  # never changed by anybody here
    "game/core/engine.py",  # approved in main's version only: a further edit is not
    "data/scenario_1836.json",
    "build/build_windows.ps1",
])
def test_an_edit_outside_the_three_files_is_refused(repo, rel):
    _edit(repo, rel)
    assert _failed(repo) == {CLOSEOUT, POPULATION}


def test_an_edit_inside_an_allowed_file_is_refused_by_its_blob(repo):
    _edit(repo, "game/ui/wrap_fit.py")
    assert _failed(repo) == {POPULATION}


def test_a_new_game_file_is_refused(repo):
    (repo / "game" / "extra_rule.py").write_text("X = 1\n", encoding="utf-8")
    assert CLOSEOUT in _failed(repo)
    _git(repo, "add", "game/extra_rule.py")
    _git(repo, "commit", "-q", "-m", "committed")
    assert _failed(repo) == {CLOSEOUT, POPULATION}


def test_later_main_work_without_an_entry_is_refused(repo):
    """An ordinary merge of a main that went on after the last entry, as it would arrive here."""
    candidate = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "--detach", MAIN_STEPS[-1][0])
    _edit(repo, "game/economy/market.py")
    _git(repo, "commit", "-qam", "a later main")
    later = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "--detach", candidate)
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge the later main", later)
    assert _failed(repo) == {CLOSEOUT, POPULATION}


@pytest.mark.parametrize("change", ["tree", "count", "missing", "extra"])
def test_an_entry_that_is_not_exactly_mains_step_is_refused(monkeypatch, change):
    integration_base()
    commit, tree, n, files = MAIN_STEPS[-1]
    entry = {"tree": (commit, "0" * 40, n, files), "count": (commit, tree, n + 1, files),
             "missing": (commit, tree, n, files - {"game/core/engine.py"}),
             "extra": (commit, tree, n, files | {"game/economy/market.py"})}[change]
    monkeypatch.setattr(m46_scope, "MAIN_STEPS", (*MAIN_STEPS[:-1], entry))
    with pytest.raises(AssertionError):
        integration_base()
