"""docs/design: every stored copy matches the SHA-256 in the README, and the v4.4 copy carries no private Drive link."""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / "docs" / "design"
sys.path.insert(0, str(ROOT / "tools"))

from import_design_copy import MARK, strip_private_links  # noqa: E402


def test_every_copy_matches_the_readme():
    rows = dict(re.findall(r"\| `(master_design_v[\d.]+\.md)` \|.*?`([0-9a-f]{64})` \|", (DESIGN / "README.md").read_text("utf-8")))
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in DESIGN.glob("master_design_v*.md")}
    assert rows == files


def test_the_official_copy_has_no_private_link():
    text = (DESIGN / "master_design_v4.4.md").read_text("utf-8")
    assert not re.search(r"(docs|drive)\.google\.com", text) and text.count(MARK) == 60


def test_only_private_links_and_the_approver_name_are_left_out():
    src = (r"가 [표](https://docs.google.com/spreadsheets/d/x/edit#gid=1) 나 https\://drive.google.com/file/d/y/view ; "
           r"[https\://drive.google.com/z](https://drive.google.com/z) 다 https://www.nasa.gov/a (참고) 승인권자 홍길동, 2026")
    out, n = strip_private_links(src)
    assert (out, n) == (f"가 표 {MARK} 나 {MARK} ; {MARK} 다 https://www.nasa.gov/a (참고) 승인권자, 2026", 3)
