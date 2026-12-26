"""ETS-20-E01: the contributor guide shows code that really runs."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOCKS = re.findall(r"```python\n(.*?)```", (ROOT / "docs/dev/MODULES.md").read_text(encoding="utf-8"), re.S)


def test_the_example_of_the_guide_is_the_tested_file():
    assert BLOCKS[0] == (ROOT / "tests/e01_modules/example.py").read_text(encoding="utf-8")


def test_the_first_steps_of_the_guide_work(monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    exec(compile(BLOCKS[1], "docs/dev/MODULES.md", "exec"), {})  # noqa: S102 - our own document
    assert "{'saved': {'USA': 100.0}}" in capsys.readouterr().out
