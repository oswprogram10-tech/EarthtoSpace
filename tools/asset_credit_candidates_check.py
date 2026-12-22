"""Read-only checker for the 1.0 body-asset credit candidates (research/m5d-asset-credits-r1).

    python tools/asset_credit_candidates_check.py check [--file docs/m5d_asset_credits_r1_candidates.json]
    python tools/asset_credit_candidates_check.py compare --sums <input_sha256.json> [--file ...]

``check`` verifies that the candidate document stays a research record: every row names a real body ID, a candidate
carries license, credit, attribution and change wording plus an official link, a HOLD row says why, nothing is marked
approved or confirmed, no private Drive link is present, every DAMIT row cites Ďurech et al. (2010) A&A 513 A46 and the
model's own paper (or lists it as missing), Triton has an author citation, and the Pluto/Charon identifier mismatch is
kept unresolved. It also checks the expected split: 18 existing rows (13 candidates, 5 HOLD), 4 new USGS candidates,
17 PD/CC candidates in all.

``compare`` takes a JSON file the reviewer writes from the real downloaded inputs:
    {"<row id>": {"file": "<name>", "sha256": "<64 hex>"}, ...}
and reports, for every candidate row, MATCH_REPO_RECORD (same hash as the file this repository already credits),
DIFFERS_FROM_REPO_RECORD, NO_REPO_RECORD (a hash was given, there is nothing to compare it with) or MISSING. Exit code 1
while any of the 17 candidates is MISSING or has a malformed hash. It never writes, downloads or approves anything.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILE = ROOT / "docs" / "m5d_asset_credits_r1_candidates.json"
IDS_FILE = ROOT / "assets" / "bodies" / "body_asset_ids.json"

SCHEMA = "ets.asset_credits.candidates/1"
STATUSES = {"CANDIDATE", "HOLD"}
SETS = {"existing18", "new_usgs4", "unresolved"}
EXPECTED = {("existing18", "CANDIDATE"): 13, ("existing18", "HOLD"): 5, ("new_usgs4", "CANDIDATE"): 4,
            ("unresolved", "HOLD"): 2}
PD_CC_LICENSES = {"CC-BY-4.0", "US-PUBLIC-DOMAIN-USGS"}
EVIDENCE_KINDS = {"SOURCE_GROUP", "REPO_RECORD", "OFFICIAL_PAGE", "WEB_SEARCH_SUMMARY", "NOT_REACHABLE", "USER_BRIEF"}
PRIVATE_LINK = re.compile(r"drive\.google\.com|docs\.google\.com|googledrive://|drive\.usercontent\.google", re.I)
APPROVAL_WORDS = re.compile(r"^(CONFIRMED|APPROVED|ACTIVE|ON)$", re.I)
SHA = re.compile(r"^[0-9a-f]{64}$")
DAMIT_CORE = ("Ďurech", "2010", "513", "A46")
CANDIDATE_FIELDS = ("license_candidate", "credit_candidate", "attribution_template", "modification_template")


def _strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)


def body_ids() -> set[str]:
    return {b["body_id"] for b in json.loads(IDS_FILE.read_text(encoding="utf-8"))["bodies"]}


def check(doc: dict, known_bodies: set[str] | None = None) -> list[str]:
    """Problems found; an empty list means the document is a well-formed research record."""
    known_bodies = body_ids() if known_bodies is None else known_bodies
    p: list[str] = []
    if doc.get("schema") != SCHEMA:
        p.append(f"schema is not {SCHEMA}")
    for s in _strings(doc):
        if PRIVATE_LINK.search(s):
            p.append(f"private Drive link present: {s[:80]}")
    sources = doc.get("sources") or {}
    rows = doc.get("rows") or []
    seen, counts = set(), {}
    for r in rows:
        rid = r.get("id") or "?"
        if rid in seen:
            p.append(f"{rid}: duplicate id")
        seen.add(rid)
        if r.get("body_id") not in known_bodies:
            p.append(f"{rid}: body_id {r.get('body_id')!r} is not in body_asset_ids.json")
        if r.get("set") not in SETS:
            p.append(f"{rid}: set {r.get('set')!r}")
        st = r.get("status")
        if st not in STATUSES:
            p.append(f"{rid}: status {st!r} (only CANDIDATE or HOLD)")
        counts[(r.get("set"), st)] = counts.get((r.get("set"), st), 0) + 1
        if r.get("approval") != "NOT_APPROVED":
            p.append(f"{rid}: approval must stay NOT_APPROVED")
        for key in ("status", "approval", "license_status"):
            if isinstance(r.get(key), str) and APPROVAL_WORDS.match(r[key]):
                p.append(f"{rid}: {key} {r[key]!r} looks like an approval")
        if r.get("source") not in sources:
            p.append(f"{rid}: source {r.get('source')!r} has no entry in sources")
        for key in ("input_sha256", "repo_recorded_source_sha256"):
            v = r.get(key)
            if v is not None and not (isinstance(v, str) and SHA.match(v)):
                p.append(f"{rid}: {key} is not a 64-hex SHA-256")
        ev = r.get("evidence") or []
        if not ev:
            p.append(f"{rid}: no evidence")
        for e in ev:
            if e.get("kind") not in EVIDENCE_KINDS:
                p.append(f"{rid}: evidence kind {e.get('kind')!r}")
        if st == "CANDIDATE":
            for key in CANDIDATE_FIELDS:
                if not r.get(key):
                    p.append(f"{rid}: candidate without {key}")
            if r.get("license_candidate") not in PD_CC_LICENSES:
                p.append(f"{rid}: candidate license {r.get('license_candidate')!r} is not PD/CC")
            if not r.get("official_source_urls"):
                p.append(f"{rid}: candidate without an official source link")
            if not r.get("open_items"):
                p.append(f"{rid}: candidate lists no remaining checks")
            if r.get("hold_reason"):
                p.append(f"{rid}: candidate carries a hold_reason")
        if st == "HOLD":
            if not r.get("hold_reason"):
                p.append(f"{rid}: HOLD without hold_reason")
            if r.get("license_candidate"):
                p.append(f"{rid}: HOLD row names a license")
        if r.get("source") == "DAMIT":
            cites = r.get("required_citations") or []
            if not any(all(t in c for t in DAMIT_CORE) for c in cites):
                p.append(f"{rid}: DAMIT row without Ďurech et al. (2010) A&A 513 A46")
            own = [c for c in cites if not all(t in c for t in DAMIT_CORE)]
            if not own:
                p.append(f"{rid}: DAMIT row without the model's own paper (or an open item naming it)")
            elif any(c.startswith("{") for c in own) and not any("paper" in i for i in r.get("open_items") or []):
                p.append(f"{rid}: model paper is a placeholder but no open item asks for it")
        if r.get("body_id") == "triton" and not r.get("required_citations"):
            p.append(f"{rid}: Triton needs an author citation")
        if r.get("body_id") in ("pluto", "charon"):
            ic = r.get("identifier_check") or {}
            if st != "HOLD" or ic.get("credited_doi") != "10.26007/qc8b-6p65" \
                    or ic.get("credited_doi_kind") != "geophysics" or ic.get("result") != "MISMATCH_UNRESOLVED":
                p.append(f"{rid}: Pluto/Charon DOI mismatch must stay HOLD and MISMATCH_UNRESOLVED")
    for key, n in EXPECTED.items():
        if counts.get(key, 0) != n:
            p.append(f"expected {n} rows {key}, found {counts.get(key, 0)}")
    extra = set(counts) - set(EXPECTED)
    if extra:
        p.append(f"unexpected set/status pairs: {sorted(map(str, extra))}")
    pd_cc = sum(1 for r in rows if r.get("status") == "CANDIDATE")
    if pd_cc != 17:
        p.append(f"expected 17 PD/CC candidates, found {pd_cc}")
    return p


def compare(doc: dict, sums: dict) -> tuple[list[dict], bool]:
    """Per-candidate comparison of reviewer-supplied input hashes; ok is False while any candidate is unresolved."""
    out, ok = [], True
    for r in doc.get("rows") or []:
        if r.get("status") != "CANDIDATE":
            continue
        rid = r["id"]
        given = sums.get(rid) or {}
        sha = given.get("sha256")
        rec = r.get("repo_recorded_source_sha256")
        if sha is None:
            result, ok = "MISSING", False
        elif not (isinstance(sha, str) and SHA.match(sha)):
            result, ok = "BAD_HASH", False
        elif rec is None:
            result = "NO_REPO_RECORD"
        elif sha == rec:
            result = "MATCH_REPO_RECORD"
        else:
            result = "DIFFERS_FROM_REPO_RECORD"
        out.append({"id": rid, "file": given.get("file"), "result": result})
    for rid in sorted(set(sums) - {r["id"] for r in doc.get("rows") or []}):
        out.append({"id": rid, "file": sums[rid].get("file"), "result": "UNKNOWN_ID"})
        ok = False
    return out, ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--file", default=str(DEFAULT_FILE))
    m = sub.add_parser("compare")
    m.add_argument("--file", default=str(DEFAULT_FILE))
    m.add_argument("--sums", required=True)
    a = ap.parse_args(argv)
    doc = json.loads(Path(a.file).read_text(encoding="utf-8"))
    if a.cmd == "check":
        problems = check(doc)
        for line in problems:
            print("PROBLEM", line)
        rows = doc.get("rows") or []
        print(f"rows {len(rows)}, candidates {sum(r.get('status') == 'CANDIDATE' for r in rows)}, "
              f"hold {sum(r.get('status') == 'HOLD' for r in rows)}, problems {len(problems)}")
        return 1 if problems else 0
    sums = json.loads(Path(a.sums).read_text(encoding="utf-8"))
    report, ok = compare(doc, sums)
    for item in report:
        print(f"{item['result']:<26} {item['id']:<18} {item['file'] or ''}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
