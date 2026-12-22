"""Make the repository copy of a master design export (docs/design/): the text as exported, private file links and the approver's personal name left out.

This repository is public and the design document links to private Google Drive / Docs files (ledgers, audit packages).
Only those links are replaced by a marker, and a name after "승인권자" is dropped; every other byte stays. The README of docs/design records both SHA-256
values (the export and the copy), so the copy can be checked against the original.

    .venv\\Scripts\\python tools/import_design_copy.py <exported.md> docs/design/master_design_v4.4.md
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

MARK = "(비공개 Drive 링크 생략)"
_URL = r"https?\\?:\\?//(?:docs|drive)\.google\.com/"
_MD_LINK = re.compile(r"\[((?:[^\[\]\\]|\\.)*)\]\(" + _URL + r"[^)\s]*\)")
_APPROVER = re.compile(r"승인권자 [가-힣]{2,4}(?=,)")
_BARE = re.compile(_URL + r"[^\s)\]>|;,]*")


def strip_private_links(text: str) -> tuple[str, int]:
    count = 0

    def link(m: re.Match) -> str:
        nonlocal count
        count += 1
        label = m.group(1)
        return MARK if re.match(_URL, label) else f"{label} {MARK}"

    def bare(_m: re.Match) -> str:
        nonlocal count
        count += 1
        return MARK

    return _APPROVER.sub("승인권자", _BARE.sub(bare, _MD_LINK.sub(link, text))), count


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    raw = Path(sys.argv[1]).read_bytes()
    text, count = strip_private_links(raw.decode("utf-8"))
    if re.search(r"(docs|drive)\.google\.com", text):
        print("비공개 링크가 남았습니다. 저장하지 않습니다.")
        return 1
    out = text.encode("utf-8")
    Path(sys.argv[2]).write_bytes(out)
    print(f"export sha256 {hashlib.sha256(raw).hexdigest()}\ncopy   sha256 {hashlib.sha256(out).hexdigest()}\n"
          f"links left out {count}, lines {len(text.splitlines())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
