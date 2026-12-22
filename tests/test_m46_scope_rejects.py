"""The M4-6 scope checks refuse what they are there to refuse, and nothing that is not PR 32's: the two real tests run in a
throwaway clone, on the frozen PR 32 head (still a candidate there) and on its real merge (landed), once as it is and once
per change. The repository itself is never touched."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

import m46_scope
from m46_scope import FROZEN_HEAD, FROZEN_MERGE, FROZEN_TREE, MAIN_STEPS, ROOT, frozen_subject, integration_base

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
    starts = {}
    for commit in (FROZEN_HEAD, FROZEN_MERGE):
        _git(repo, "checkout", "-q", "--detach", commit)
        for rel in SUITES:
            shutil.copyfile(ROOT / rel, repo / rel)
        _git(repo, "add", "tests")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "the suites under test")
        starts[commit] = _git(repo, "rev-parse", "HEAD")
    return repo, starts


def _at(clone, commit):
    path, starts = clone
    _git(path, "checkout", "-q", "--force", "--detach", starts[commit])
    _git(path, "clean", "-fdq")
    return path


@pytest.fixture
def repo(clone):
    """PR 32 as a candidate: its frozen head, not merged yet. The working tree is what is checked."""
    return _at(clone, FROZEN_HEAD)


@pytest.fixture
def landed(clone):
    """Any later main or branch: it has the real PR 32 merge in its history."""
    return _at(clone, FROZEN_MERGE)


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


# --- after the merge: later work is not PR 32's

@pytest.mark.parametrize("rel", [
    "game/economy/market.py",
    "game/ui/wrap_fit.py",  # PR 32 made it, but a later edit is not PR 32's
    "assets/manifest/later_work.json",
    "data/scenario_1836.json",
    ".github/workflows/ci.yml",
])
def test_later_work_is_allowed_once_the_real_merge_is_in_history(landed, rel):
    _edit(landed, rel)
    assert _failed(landed) == set()  # not committed yet (a new file is untracked)
    _git(landed, "add", rel)
    _git(landed, "commit", "-q", "-m", "later work")
    assert _failed(landed) == set()


def test_a_later_branch_from_before_the_merge_is_allowed_when_it_is_brought_together(landed):
    """As with PR 42: the branch began on the main before PR 32, and the two are merged."""
    now = _git(landed, "rev-parse", "HEAD")
    _git(landed, "checkout", "-q", "--detach", MAIN_STEPS[-1][0])
    _edit(landed, "game/economy/market.py")
    _git(landed, "commit", "-qam", "a branch from before")
    branch = _git(landed, "rev-parse", "HEAD")
    _git(landed, "checkout", "-q", "--detach", now)
    _git(landed, "merge", "-q", "--no-ff", "-m", "merge the branch", branch)
    assert _failed(landed) == set()


# --- a look-alike of the merge, or other pins, do not open that door

def _look_alike(repo, head, *edits):
    """A merge of `head` into the right main that also changes `edits`; HEAD is then that merge with the suites."""
    _git(repo, "checkout", "-q", "--detach", MAIN_STEPS[-1][0])
    _git(repo, "merge", "-q", "--no-ff", "--no-commit", head)
    for rel in edits:
        _edit(repo, rel)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Merge pull request #32")
    fake = _git(repo, "rev-parse", "HEAD")
    for rel in SUITES:
        shutil.copyfile(ROOT / rel, repo / rel)
    return fake


def _repin(repo, **pins):
    path = repo / "tests" / "m46_scope.py"
    text = path.read_text(encoding="utf-8")
    for name, new in pins.items():
        old = f'{name} = "{getattr(m46_scope, name)}"'
        assert text.count(old) == 1
        text = text.replace(old, f'{name} = "{new}"')
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("rel", ["game/economy/market.py", "data/scenario_1836.json"])
def test_another_merge_of_the_same_head_is_still_a_candidate(repo, rel):
    fake = _look_alike(repo, FROZEN_HEAD, rel)
    assert _failed(repo) == {CLOSEOUT, POPULATION}
    _repin(repo, FROZEN_MERGE=fake)  # its tree is not the reviewed one
    assert _failed(repo) == {CLOSEOUT, POPULATION}
    _repin(repo, FROZEN_TREE=_git(repo, "rev-parse", fake + "^{tree}"))  # nor is the head's
    assert _failed(repo) == {CLOSEOUT, POPULATION}


@pytest.mark.parametrize("rel, refused", [
    ("game/economy/market.py", {CLOSEOUT, POPULATION}),  # not one of the three files
    ("game/ui/wrap_fit.py", {POPULATION}),  # one of them, with another blob
])
def test_a_changed_pr_32_is_refused_even_with_every_pin_rewritten(repo, rel, refused):
    _git(repo, "checkout", "-q", "--detach", FROZEN_HEAD)
    _edit(repo, rel)
    _git(repo, "commit", "-qam", "one more change inside PR 32")
    head = _git(repo, "rev-parse", "HEAD")
    fake = _look_alike(repo, head)
    _repin(repo, FROZEN_HEAD=head, FROZEN_MERGE=fake, FROZEN_TREE=_git(repo, "rev-parse", fake + "^{tree}"))
    assert _failed(repo) == refused


@pytest.mark.parametrize("name, value", [
    ("FROZEN_HEAD", m46_scope.PR30),
    ("FROZEN_TREE", "0" * 40),
    ("FROZEN_MERGE", MAIN_STEPS[-1][0]),  # an ancestor, but not the merge
    ("FROZEN_MERGE", FROZEN_HEAD),
    ("FROZEN_MERGE", "0" * 40),  # unknown: the working tree is the candidate again
    ("MAIN_6F5", m46_scope.PR30),
])
def test_an_altered_pin_is_refused(landed, name, value):
    _edit(landed, "game/economy/market.py")
    _repin(landed, **{name: value})
    assert _failed(landed) == {CLOSEOUT, POPULATION}


def test_a_later_main_is_no_step_of_pr_32(landed):
    """MAIN_STEPS is closed: the frozen merge itself is not a base to compare from."""
    path = landed / "tests" / "m46_scope.py"
    text = path.read_text(encoding="utf-8")
    files = set(_git(landed, "diff", "--name-only", "--no-renames", MAIN_STEPS[-1][0], FROZEN_MERGE).splitlines())
    assert text.count("\n)\nC_FILES = {") == 1
    entry = f'\n    ("{FROZEN_MERGE}", "{FROZEN_TREE}", 1, {files!r}),\n)\nC_FILES = {{'
    path.write_text(text.replace("\n)\nC_FILES = {", entry), encoding="utf-8")
    assert _failed(landed) == {CLOSEOUT, POPULATION}


def test_a_replace_ref_does_not_make_the_merge_an_ancestor(repo):
    """git replace can put the real merge into a candidate's history as this machine reads it. It is still a candidate."""
    before = _git(repo, "rev-parse", "HEAD")
    _edit(repo, "game/economy/market.py")
    _git(repo, "commit", "-qam", "one more change inside PR 32")
    _git(repo, "replace", before, _git(repo, "commit-tree", before + "^{tree}", "-p", FROZEN_MERGE, "-m", "stand-in"))
    try:
        _git(repo, "merge-base", "--is-ancestor", FROZEN_MERGE, "HEAD")  # so it reads, unless replace refs are ignored
        assert _failed(repo) == {CLOSEOUT, POPULATION}
    finally:
        _git(repo, "replace", "-d", before)


def test_the_frozen_merge_is_what_is_checked_here():
    base = integration_base()
    if not m46_scope._in_head(FROZEN_MERGE):
        pytest.skip("PR 32 is not merged into this HEAD")
    assert base == MAIN_STEPS[-1][0] and frozen_subject(base) == FROZEN_MERGE
    assert m46_scope._git("rev-parse", FROZEN_MERGE + "^{tree}") == FROZEN_TREE
