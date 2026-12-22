"""Read-only checker for the 1.0 body-asset credit candidates (m5d/asset-credit-preflight-r4).

    python tools/asset_credit_candidates_check.py check   [--file docs/m5d_asset_credits_r1_candidates.json]
    python tools/asset_credit_candidates_check.py compare --inputs <inputs.json> [--file ...]

``check`` verifies that the candidate document stays a research record (schema 3): every row names a real body ID, a
candidate carries license, credit, attribution and change wording plus an official link, a HOLD row says why, nothing is
marked approved, no private Drive link or local path is present, every DAMIT row cites Ďurech et al. (2010) A&A 513 A46
and the model's own paper (or an open item asking for it), Triton carries its author citation, the Pluto/Charon
identifier mismatch stays unresolved, and the Uranian five stay on HOLD. It also checks the per-file evidence matrix:
every candidate lists the input files it needs (Earth: day + clouds, Venus: surface + atmosphere, others one file), each
bound to its body and product and to the exact source URLs approved for that one file (an official alias only with
evidence; no URL approved for two files). A recorded reference hash always comes with evidence: the exact JSON field of a
repository record (``source.sha256``, never any other hash in that file, with the record's body and source URL checked
too), or an official download with URL, calendar date and size, plus a same-hash download for every alias.

The record is an editable file, so it is not trusted on its own (R4). ``ANCHORS`` below, in this tool's code, fixes for
every candidate row its body, its source (issuer) and its exact set of file roles, and for the six files whose source is
known (Pallas, Hygiea and the four USGS mosaics) the exact file name, source URLs (sanctioned aliases included), SHA-256,
size and, for USGS, the product page. ``check`` reports any difference between the record and the anchors, and ``compare``
judges every input against the anchors themselves, so changing a role, or swapping one body's file evidence for
another's, in both the record and the input still fails. A file whose source is unknown has no anchor: it can never be
VERIFIED, and nothing is invented for it. Adding a source means changing the record and ``ANCHORS`` together, in review.

``compare`` takes a JSON file the reviewer writes from the real input files:

    {"schema": "ets.asset_credits.inputs/1",
     "rows": {"<row id>": {"<role>": {"file": "<name>", "sha256": "<64 hex>", "bytes": <int>,
                                      "source_url": "<official URL>", "retrieved": "YYYY-MM-DD"}}}}

It fails closed. A file is VERIFIED only when its hash equals the reference hash recorded in the document, its size
equals an independently recorded size, its source URL is exactly one approved for that file, its date is a real calendar
date and its name agrees. A hash with nothing to compare against is UNVERIFIED, never a pass: a well-formed SHA-256 proves
nothing by itself. A size, or a source, that nothing records independently is UNVERIFIED too. Every result line names one of three verdicts:

    PASS        every required file of every candidate row is VERIFIED (inputs match recorded references; this is
                still not a rights approval)
    UNVERIFIED  nothing contradicts the record, but some file is missing, has no provenance, or has no reference hash,
                no recorded size or no approved source URL
    HOLD        something contradicts the record or the input is malformed: wrong hash, size, name or source (any
                URL not approved for that file, even another body's), a date that is not a calendar date, an
                unknown row or role, input for a HOLD row, the same hash for two files, duplicate JSON keys

Exit codes: 0 PASS, 1 HOLD (and any ``check`` problem), 3 UNVERIFIED. It never writes, downloads or approves anything,
and it prints file names only, never the folders they came from.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from typing import NamedTuple
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILE = ROOT / "docs" / "m5d_asset_credits_r1_candidates.json"
IDS_FILE = ROOT / "assets" / "bodies" / "body_asset_ids.json"

SCHEMA = "ets.asset_credits.candidates/3"
INPUT_SCHEMA = "ets.asset_credits.inputs/1"
STATUSES = {"CANDIDATE", "HOLD"}
SETS = {"existing18", "new_usgs4", "unresolved"}
EXPECTED = {("existing18", "CANDIDATE"): 13, ("existing18", "HOLD"): 5, ("new_usgs4", "CANDIDATE"): 4,
            ("unresolved", "HOLD"): 2}
PD_CC_LICENSES = {"CC-BY-4.0", "US-PUBLIC-DOMAIN-USGS"}
EVIDENCE_KINDS = {"SOURCE_GROUP", "REPO_RECORD", "OFFICIAL_PAGE", "WEB_SEARCH_SUMMARY", "NOT_REACHABLE", "USER_BRIEF"}
REFERENCE_KINDS = {"REPO_RECORD", "OFFICIAL_DOWNLOAD"}
URL_KINDS = {"PRIMARY", "OFFICIAL_ALIAS"}
# a repository record is read at these exact fields only: the source file it credits, never a derived output hash
REPO_PATHS = {"sha256_path": "source.sha256", "url_path": "source.url", "body_path": "body_id"}
INPUT_FIELDS = {"file", "sha256", "bytes", "source_url", "retrieved", "note"}
PRIVATE_LINK = re.compile(r"drive\.google\.com|docs\.google\.com|googledrive://|drive\.usercontent\.google", re.I)
LOCAL_PATH = re.compile(r"(?:^|[\s'\"(])(?:[A-Za-z]:[\\/]|\\\\[^\\]|/home/|/Users/|/mnt/[a-z]/|file://)")
APPROVAL_WORDS = re.compile(r"^(CONFIRMED|APPROVED|ACTIVE|ON|VERIFIED|PASS)$", re.I)
SHA = re.compile(r"^[0-9a-f]{64}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EXACT_URL = re.compile(r"^https://[a-z0-9.-]+\.[a-z]{2,}/\S+$", re.I)
DAMIT_CORE = ("Ďurech", "2010", "513", "A46")
CANDIDATE_FIELDS = ("license_candidate", "credit_candidate", "attribution_template", "modification_template")
REQUIRED_ROLES = {"sss.earth": ("day", "clouds"), "sss.venus": ("surface", "atmosphere")}
URANIAN_FIVE = ("miranda", "ariel", "umbriel", "titania", "oberon")
TRITON_AUTHORS = ("Lunar and Planetary Institute", "Paul Schenk", "PIA18668")

# Who may issue a source file, by the row's source: the hosts its file URLs may point at (R4).
ISSUER_FILE_HOSTS = MappingProxyType({
    "SSS": ("www.solarsystemscope.com",),
    "DAMIT": ("damit.cuni.cz",),
    "USGS": ("planetarymaps.usgs.gov", "asc-pds-services.s3.us-west-2.amazonaws.com"),
})
SOURCE_ROLES = MappingProxyType({"SSS": frozenset({"texture", "day", "clouds", "surface", "atmosphere"}),
                                 "DAMIT": frozenset({"shape"}), "USGS": frozenset({"texture"})})


class FileAnchor(NamedTuple):
    """The approved, immutable identity of one source file. urls[0] is the PRIMARY URL, the rest sanctioned aliases."""
    file: str
    urls: tuple
    sha256: str
    bytes: int | None  # None when no size is recorded independently (then compare says UNVERIFIED, never VERIFIED)
    page: str | None = None


class RowAnchor(NamedTuple):
    body: str
    source: str
    roles: MappingProxyType  # role -> FileAnchor, or None when the source file is not known yet


def _usgs(tif: str, sha: str, size: int, slug: str) -> FileAnchor:
    return FileAnchor(tif, (f"https://planetarymaps.usgs.gov/mosaic/{tif}",
                            f"https://asc-pds-services.s3.us-west-2.amazonaws.com/mosaic/{tif}"),
                      sha, size, f"https://astrogeology.usgs.gov/search/map/{slug}")


def _row_anchor(body: str, source: str, **roles) -> RowAnchor:
    return RowAnchor(body, source, MappingProxyType(roles))


_SSS_BODIES = ("sun", "mercury", "venus", "earth", "moon", "mars", "jupiter", "saturn", "uranus", "neptune")
_SSS_ROLES = {"earth": ("day", "clouds"), "venus": ("surface", "atmosphere")}
ANCHORS = MappingProxyType({
    **{f"sss.{b}": _row_anchor(b, "SSS", **dict.fromkeys(_SSS_ROLES.get(b, ("texture",)))) for b in _SSS_BODIES},
    "damit.psyche": _row_anchor("psyche", "DAMIT", shape=None),
    "damit.pallas": _row_anchor("pallas", "DAMIT", shape=FileAnchor(
        "shape.txt", ("https://damit.cuni.cz/projects/damit/stored_files/open/51211/shape.txt",),
        "43a882fc1ced4d291b4fc566c4a8e17531f484dedf4d8e998f0ec1899122f3a6", None)),
    "damit.hygiea": _row_anchor("hygiea", "DAMIT", shape=FileAnchor(
        "shape.txt", ("https://damit.cuni.cz/projects/damit/stored_files/open/50790/shape.txt",),
        "783fd95c7e95e46957f1603eae6cc6829b08228146d956702ff0df72324c53f2", None)),
    "usgs.io": _row_anchor("io", "USGS", texture=_usgs(
        "Io_GalileoSSI-Voyager_Global_Mosaic_ClrMerge_1km.tif",
        "135f88cb645bfdb4e045b380971ab2ba14e230590c96c9c86cfe7310fda881ac", 196637696,
        "io_galileo_ssi_voyager_color_merged_global_mosaic_1km")),
    "usgs.ganymede": _row_anchor("ganymede", "USGS", texture=_usgs(
        "Ganymede_Voyager_GalileoSSI_Global_ClrMosaic_1435m.tif",
        "da47087e75bc530456d8206d5100ad3c687706353700b0cb44a8400957005a33", 199204541,
        "ganymede_voyager_galileo_ssi_color_global_mosaic_1_4km")),
    "usgs.callisto": _row_anchor("callisto", "USGS", texture=_usgs(
        "Callisto_Voyager_GalileoSSI_global_mosaic_1km.tif",
        "e1f0bd2e0e05de605d067d6b5f5ededddaf31ca6c064562a1ca770f15a7dbaa3", 114640717,
        "callisto_galileo_voyager_global_mosaic_1km")),
    "usgs.triton": _row_anchor("triton", "USGS", texture=_usgs(
        "Triton_Voyager2_ClrMosaic_GlobalFill_600m.tif",
        "f20ed332e85df469725629b81d3a73ad026897fe561ec59d6245d249a09507db", 299994887,
        "triton_voyager_2_global_color_mosaic_600m")),
})

PASS, UNVERIFIED, HOLD = "PASS", "UNVERIFIED", "HOLD"
_RANK = {PASS: 0, UNVERIFIED: 1, HOLD: 2}
VERIFIED = "VERIFIED"
# file result -> verdict class; a file reports its worst reason
RESULTS = {
    "VERIFIED": PASS,
    "MISSING_INPUT": UNVERIFIED, "MISSING_PROVENANCE": UNVERIFIED, "NO_REFERENCE": UNVERIFIED,
    "NO_REFERENCE_SIZE": UNVERIFIED, "NO_APPROVED_SOURCE": UNVERIFIED, "NOT_ANCHORED": UNVERIFIED,
    "BAD_ENTRY": HOLD, "BAD_HASH": HOLD, "DIFFERS_FROM_REFERENCE": HOLD, "SIZE_MISMATCH": HOLD,
    "NAME_MISMATCH": HOLD, "SOURCE_NOT_OFFICIAL": HOLD, "BAD_PROVENANCE": HOLD, "MULTIPLE_FILES_FOR_ROLE": HOLD,
    "UNKNOWN_ROLE": HOLD, "UNKNOWN_ROW": HOLD, "HOLD_ROW_INPUT": HOLD, "DUPLICATE_HASH": HOLD,
    "BAD_INPUT_FORMAT": HOLD, "RECORD_PROBLEM": HOLD,
}
_ORDER = ["BAD_ENTRY", "MULTIPLE_FILES_FOR_ROLE", "BAD_HASH", "DIFFERS_FROM_REFERENCE", "SIZE_MISMATCH",
          "NAME_MISMATCH", "SOURCE_NOT_OFFICIAL", "BAD_PROVENANCE", "DUPLICATE_HASH", "MISSING_PROVENANCE",
          "NO_REFERENCE", "NOT_ANCHORED", "NO_REFERENCE_SIZE", "NO_APPROVED_SOURCE", "VERIFIED"]


class DuplicateKey(ValueError):
    pass


def _no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise DuplicateKey(f"duplicate JSON key {k!r}")
        out[k] = v
    return out


def load_json_strict(path) -> dict:
    """json.loads keeps the last of two equal keys silently; a reviewer file with two entries must not lose one."""
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)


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


def valid_date(x) -> bool:
    """YYYY-MM-DD that is a real calendar date (2026-02-30 and 2026-13-01 are not)."""
    if not (isinstance(x, str) and DATE.match(x)):
        return False
    try:
        datetime.date.fromisoformat(x)
    except ValueError:
        return False
    return True


def _positive_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x > 0


def _at(obj, path: str):
    """Value at an exact dotted path of dict keys; KeyError if any step is missing. No search, no fallback."""
    for key in path.split("."):
        if not isinstance(obj, dict) or key not in obj:
            raise KeyError(path)
        obj = obj[key]
    return obj


def approved_urls(f: dict) -> list[str]:
    return [u.get("url") for u in f.get("approved_source_urls") or [] if isinstance(u, dict)]


def _check_reference(rid: str, role: str, f: dict, p: list[str], root: Path) -> None:
    ref = f.get("reference_sha256")
    ev = f.get("reference_evidence")
    size = f.get("reference_bytes")
    approved = approved_urls(f)
    aliases = [u.get("url") for u in f.get("approved_source_urls") or []
               if isinstance(u, dict) and u.get("kind") == "OFFICIAL_ALIAS"]
    if size is not None and not _positive_int(size):
        p.append(f"{rid}/{role}: reference_bytes must be a positive integer")
    if ref is None:
        if ev is not None or size is not None:
            p.append(f"{rid}/{role}: reference evidence or size without a reference_sha256")
        if aliases:
            p.append(f"{rid}/{role}: official alias without a reference hash to vet it against")
        return
    if not (isinstance(ref, str) and SHA.match(ref)):
        p.append(f"{rid}/{role}: reference_sha256 is not a 64-hex SHA-256")
        return
    if not isinstance(ev, dict) or ev.get("kind") not in REFERENCE_KINDS:
        p.append(f"{rid}/{role}: reference_sha256 without reference_evidence of kind {sorted(REFERENCE_KINDS)}")
        return
    if ev["kind"] == "REPO_RECORD":
        target = (root / str(ev.get("file") or "")).resolve()
        if root.resolve() not in target.parents or not target.is_file():
            p.append(f"{rid}/{role}: REPO_RECORD reference names no file in this repository")
            return
        try:
            rec = load_json_strict(target)
        except (OSError, ValueError) as exc:
            p.append(f"{rid}/{role}: REPO_RECORD file {ev.get('file')} is not readable JSON ({type(exc).__name__})")
            return
        for key, fixed in REPO_PATHS.items():
            if ev.get(key) != fixed:
                p.append(f"{rid}/{role}: REPO_RECORD {key} must be exactly {fixed!r} (no derived output, no fallback)")
        for key, want, what in (("sha256_path", ref, "the reference hash"),
                                ("body_path", f.get("body_id"), "this file's body"),
                                ("url_path", None, "an approved source URL")):
            path = ev.get(key)
            if not isinstance(path, str) or not path:
                p.append(f"{rid}/{role}: REPO_RECORD without {key}")
                continue
            try:
                got = _at(rec, path)
            except KeyError:
                p.append(f"{rid}/{role}: REPO_RECORD {ev.get('file')} has no field {path}")
                continue
            ok = got in approved if want is None else got == want
            if not ok:
                p.append(f"{rid}/{role}: REPO_RECORD field {path} is not {what}")
        if key_size := ev.get("bytes_path"):
            try:
                if _at(rec, key_size) != size:
                    p.append(f"{rid}/{role}: REPO_RECORD field {key_size} is not reference_bytes")
            except KeyError:
                p.append(f"{rid}/{role}: REPO_RECORD {ev.get('file')} has no field {key_size}")
        elif size is not None:
            p.append(f"{rid}/{role}: reference_bytes without the repository field that records it (bytes_path)")
    else:  # OFFICIAL_DOWNLOAD
        if ev.get("url") not in approved:
            p.append(f"{rid}/{role}: OFFICIAL_DOWNLOAD URL is not an approved source URL of this file")
        if not valid_date(ev.get("retrieved")):
            p.append(f"{rid}/{role}: OFFICIAL_DOWNLOAD reference without a valid retrieved date")
        if size is None or ev.get("bytes") != size:
            p.append(f"{rid}/{role}: OFFICIAL_DOWNLOAD reference without a matching byte size")
        vetted = {a.get("url") for a in ev.get("alias_downloads") or [] if isinstance(a, dict)
                  and a.get("sha256") == ref and a.get("bytes") == size and valid_date(a.get("retrieved"))}
        for alias in aliases:
            if alias not in vetted:
                p.append(f"{rid}/{role}: official alias {alias} has no same-hash, same-size download recorded")


def _check_files(r: dict, p: list[str], root: Path) -> None:
    rid = r.get("id") or "?"
    files = r.get("input_files")
    if r.get("status") != "CANDIDATE":
        if files:
            p.append(f"{rid}: HOLD row lists input files")
        return
    if not isinstance(files, list) or not files:
        p.append(f"{rid}: candidate without input_files (the evidence matrix)")
        return
    roles = [f.get("role") if isinstance(f, dict) else None for f in files]
    if any(not isinstance(x, str) or not x for x in roles):
        p.append(f"{rid}: input file without a role")
    if len(set(roles)) != len(roles):
        p.append(f"{rid}: duplicate input file role")
    want = REQUIRED_ROLES.get(rid)
    if want is not None and tuple(sorted(roles, key=str)) != tuple(sorted(want)):
        p.append(f"{rid}: input files must be exactly {list(want)}, found {roles}")
    if want is None and len(files) != 1:
        p.append(f"{rid}: expected one input file, found {len(files)}")
    for f in files:
        if not isinstance(f, dict):
            continue
        role = f.get("role") or "?"
        if "provenance_prefixes" in f:
            p.append(f"{rid}/{role}: provenance_prefixes is schema 2 (broad prefixes); list exact approved_source_urls")
        if f.get("body_id") != r.get("body_id"):
            p.append(f"{rid}/{role}: input file body_id {f.get('body_id')!r} is not the row's body")
        if not isinstance(f.get("product_id"), str) or not f["product_id"]:
            p.append(f"{rid}/{role}: input file without product_id")
        urls = f.get("approved_source_urls")
        if not isinstance(urls, list):
            p.append(f"{rid}/{role}: approved_source_urls must be a list (empty when no exact URL is known)")
            urls = []
        for u in urls:
            if not isinstance(u, dict) or not (isinstance(u.get("url"), str) and EXACT_URL.match(u["url"])):
                p.append(f"{rid}/{role}: approved source URL must be an exact https URL")
            elif u.get("kind") not in URL_KINDS:
                p.append(f"{rid}/{role}: approved source URL kind {u.get('kind')!r}")
            elif u["kind"] == "OFFICIAL_ALIAS" and not u.get("evidence"):
                p.append(f"{rid}/{role}: official alias {u['url']} without evidence")
        if urls and sum(isinstance(u, dict) and u.get("kind") == "PRIMARY" for u in urls) != 1:
            p.append(f"{rid}/{role}: approved source URLs need exactly one PRIMARY")
        if len(set(approved_urls(f))) != len(approved_urls(f)):
            p.append(f"{rid}/{role}: duplicate approved source URL")
        exp = f.get("expected_file")
        if exp is not None and (not isinstance(exp, str) or not exp or _base(exp) != exp):
            p.append(f"{rid}/{role}: expected_file must be a bare file name")
        _check_reference(rid, role, f, p, root)


def _host(url) -> str:
    try:
        return (urlsplit(url).hostname or "") if isinstance(url, str) else ""
    except ValueError:
        return ""


def _check_anchors(doc: dict, anchors, p: list[str]) -> None:
    """The editable record must agree with the anchors in this code: body, issuer, roles, and known file identities."""
    rows = {r.get("id"): r for r in doc.get("rows") or [] if r.get("status") == "CANDIDATE"}
    for rid in sorted(set(rows) - set(anchors), key=str):
        p.append(f"{rid}: candidate row has no anchor in the tool (rows are fixed in ANCHORS)")
    for rid, a in anchors.items():
        r = rows.get(rid)
        if r is None:
            p.append(f"{rid}: anchored candidate row is missing or not a candidate")
            continue
        if r.get("body_id") != a.body or r.get("source") != a.source:
            p.append(f"{rid}: body/source {r.get('body_id')!r}/{r.get('source')!r} is not the anchored "
                     f"{a.body!r}/{a.source!r}")
        slots = {f.get("role"): f for f in r.get("input_files") or [] if isinstance(f, dict)}
        if set(slots) != set(a.roles):
            p.append(f"{rid}: file roles {sorted(map(str, slots))} are not the anchored {sorted(a.roles)}")
        hosts = ISSUER_FILE_HOSTS.get(a.source, ())
        for role, f in slots.items():
            if role not in SOURCE_ROLES.get(a.source, ()):
                p.append(f"{rid}/{role}: role {role!r} is not a {a.source} file role")
            if f.get("body_id") != a.body:
                p.append(f"{rid}/{role}: file body {f.get('body_id')!r} is not the anchored {a.body!r}")
            ev = f.get("reference_evidence") if isinstance(f.get("reference_evidence"), dict) else {}
            for url in approved_urls(f) + ([ev["url"]] if ev.get("url") else []) + \
                    [d.get("url") for d in ev.get("alias_downloads") or [] if isinstance(d, dict)]:
                if _host(url) not in hosts:
                    p.append(f"{rid}/{role}: {url} is not issued by {a.source} ({', '.join(hosts)})")
            fa = a.roles.get(role)
            if fa is None:
                continue  # source unknown: nothing to compare with, and compare will not verify it
            for key, got, want in (("expected_file", f.get("expected_file"), fa.file),
                                   ("approved_source_urls", tuple(approved_urls(f)), fa.urls),
                                   ("reference_sha256", f.get("reference_sha256"), fa.sha256),
                                   ("reference_bytes", f.get("reference_bytes"), fa.bytes)):
                if got != want:
                    p.append(f"{rid}/{role}: {key} is not the anchored value for {a.body} {role}")
            if fa.page and not any(e.get("kind") == "OFFICIAL_PAGE" and e.get("ref") == fa.page
                                   for e in r.get("evidence") or []):
                p.append(f"{rid}: no OFFICIAL_PAGE evidence from the anchored product page {fa.page}")


def check(doc: dict, known_bodies: set[str] | None = None, root: Path = ROOT, anchors=None) -> list[str]:
    """Problems found; an empty list means the document is a well-formed research record that agrees with ANCHORS."""
    known_bodies = body_ids() if known_bodies is None else known_bodies
    anchors = ANCHORS if anchors is None else anchors
    p: list[str] = []
    _check_anchors(doc, anchors, p)
    if doc.get("schema") != SCHEMA:
        p.append(f"schema is not {SCHEMA}")
    for s in _strings(doc):
        if PRIVATE_LINK.search(s):
            p.append(f"private Drive link present: {s[:80]}")
        if LOCAL_PATH.search(s):
            p.append(f"local path present: {s[:80]}")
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
        for key in ("input_sha256", "repo_recorded_source_sha256"):
            if key in r:
                p.append(f"{rid}: {key} is schema 1; hashes live in input_files[]")
        if r.get("source") not in sources:
            p.append(f"{rid}: source {r.get('source')!r} has no entry in sources")
        ev = r.get("evidence") or []
        if not ev:
            p.append(f"{rid}: no evidence")
        for e in ev:
            if e.get("kind") not in EVIDENCE_KINDS:
                p.append(f"{rid}: evidence kind {e.get('kind')!r}")
        _check_files(r, p, root)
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
        if r.get("source") == "SSS" and st == "CANDIDATE":
            credit = str(r.get("credit_candidate"))
            if not all(t in credit for t in ("INOVE", "NASA", "CC BY 4.0")):
                p.append(f"{rid}: Solar System Scope credit must name INOVE, NASA and CC BY 4.0")
            if "Changes:" not in str(r.get("attribution_template")):
                p.append(f"{rid}: Solar System Scope attribution without a change notice")
        if rid == "sss.earth":
            mod = str(r.get("modification_template"))
            if "screen" not in mod or "83" not in mod:
                p.append(f"{rid}: Earth change notice must state the clouds screen blend at 83 %")
        if r.get("source") == "USGS" and st == "CANDIDATE":
            pages = [e for e in ev if e.get("kind") == "OFFICIAL_PAGE"]
            if not any("access constraints: public domain" in str(e.get("quote")).lower() for e in pages):
                p.append(f"{rid}: USGS candidate without the product page's 'Access Constraints: public domain'")
        if r.get("source") == "DAMIT":
            cites = r.get("required_citations") or []
            if not any(all(t in c for t in DAMIT_CORE) for c in cites):
                p.append(f"{rid}: DAMIT row without Ďurech et al. (2010) A&A 513 A46")
            own = [c for c in cites if not all(t in c for t in DAMIT_CORE)]
            if not own:
                p.append(f"{rid}: DAMIT row without the model's own paper (or an open item naming it)")
            elif any(c.startswith("{") for c in own) and not any("paper" in i for i in r.get("open_items") or []):
                p.append(f"{rid}: model paper is a placeholder but no open item asks for it")
            if not str(r.get("exact_source_version") or "").startswith("DAMIT model "):
                p.append(f"{rid}: DAMIT row without its model number")
        if r.get("body_id") == "triton":
            text = " ".join(r.get("required_citations") or [])
            if not all(t in text for t in TRITON_AUTHORS):
                p.append(f"{rid}: Triton needs its author citation (LPI, Dr. Paul Schenk, PIA18668)")
        if r.get("body_id") in ("pluto", "charon"):
            ic = r.get("identifier_check") or {}
            if st != "HOLD" or ic.get("credited_doi") != "10.26007/qc8b-6p65" \
                    or ic.get("credited_doi_kind") != "geophysics" or ic.get("result") != "MISMATCH_UNRESOLVED":
                p.append(f"{rid}: Pluto/Charon DOI mismatch must stay HOLD and MISMATCH_UNRESOLVED")
    held = {h.get("body_id"): h for h in doc.get("held_outside_record") or []}
    for b in URANIAN_FIVE:
        if held.get(b, {}).get("status") != "HOLD" or not held.get(b, {}).get("reason"):
            p.append(f"{b}: Uranian five must stay HOLD (held_outside_record)")
    for r in rows:
        if r.get("body_id") in held and r.get("status") == "CANDIDATE":
            p.append(f"{r.get('id')}: {r.get('body_id')} is held outside the record but listed as a candidate")
    owner: dict[str, str] = {}
    for r in rows:
        for f in r.get("input_files") or []:
            if not isinstance(f, dict):
                continue
            for url in approved_urls(f):
                here = f"{r.get('id')}/{f.get('role')}"
                if url in owner and owner[url] != here:
                    p.append(f"{here}: source URL {url} is already approved for {owner[url]} (one URL, one file)")
                owner.setdefault(url, here)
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


def _base(name: str) -> str:
    """File name without folders, for Windows or POSIX paths alike, so no reviewer folder is ever printed."""
    return PureWindowsPath(str(name)).name


def _worst(results) -> str:
    return max((RESULTS[x] for x in results), key=_RANK.__getitem__, default=UNVERIFIED)


def _judge_file(slot: dict, given) -> tuple[str, list[str]]:
    """(result, reasons) for one required input file."""
    if given is None:
        return "MISSING_INPUT", ["no input given for this file"]
    if isinstance(given, list):
        return "MULTIPLE_FILES_FOR_ROLE", [f"{len(given)} files given for one role; give exactly one"]
    if not isinstance(given, dict):
        return "BAD_ENTRY", ["entry is not an object"]
    extra = sorted(set(given) - INPUT_FIELDS, key=str)
    if extra:  # e.g. an input cannot bring its own reference hash, size or approval
        return "BAD_ENTRY", [f"unknown field(s) {extra}; an input carries only {sorted(INPUT_FIELDS)}"]
    reasons: dict[str, str] = {}
    sha = given.get("sha256")
    ref = slot.get("reference_sha256")
    if not (isinstance(sha, str) and SHA.match(sha)):
        reasons["BAD_HASH"] = "sha256 is not 64 lowercase hex"
    elif ref is not None and sha != ref:
        reasons["DIFFERS_FROM_REFERENCE"] = "sha256 differs from the recorded reference"
    size = given.get("bytes")
    if size is not None and not _positive_int(size):
        reasons["BAD_PROVENANCE"] = "bytes is not a positive integer"
    elif size is not None and slot.get("reference_bytes") is not None and size != slot["reference_bytes"]:
        reasons["SIZE_MISMATCH"] = "byte size differs from the recorded reference"
    elif size is not None and slot.get("reference_bytes") is None:
        reasons["NO_REFERENCE_SIZE"] = "no independently recorded size for this file: the size cannot be checked"
    name = given.get("file")
    if isinstance(name, str) and name and slot.get("expected_file") and _base(name) != slot["expected_file"]:
        reasons["NAME_MISMATCH"] = f"file is not {slot['expected_file']}"
    url, when = given.get("source_url"), given.get("retrieved")
    missing = [k for k, v in (("file", name), ("source_url", url), ("retrieved", when), ("bytes", size))
               if v in (None, "")]
    approved = approved_urls(slot)
    if url not in (None, "") and not approved:
        reasons["NO_APPROVED_SOURCE"] = "no exact source URL is approved for this file yet: the source cannot be checked"
    elif url not in (None, "") and url not in approved:
        reasons["SOURCE_NOT_OFFICIAL"] = "source_url is not one of the exact URLs approved for this file"
    if when not in (None, "") and not valid_date(when):
        reasons["BAD_PROVENANCE"] = "retrieved is not a calendar date YYYY-MM-DD"
    if name not in (None, "") and not isinstance(name, str):
        reasons["BAD_PROVENANCE"] = "file is not a string"
    if missing:
        reasons["MISSING_PROVENANCE"] = "missing " + ", ".join(missing)
    if ref is None and "BAD_HASH" not in reasons:
        reasons["NO_REFERENCE"] = "no reference hash is recorded for this file: a hash alone proves nothing"
    if not reasons:
        return VERIFIED, ["matches the recorded reference hash, size and official source"]
    worst = min(reasons, key=_ORDER.index)
    return worst, [reasons[k] for k in sorted(reasons, key=_ORDER.index)]


def _anchored_slot(fa) -> dict:
    """What compare judges an input against: the anchor, never the editable record."""
    if fa is None:
        return {"reference_sha256": None, "reference_bytes": None, "expected_file": None, "approved_source_urls": []}
    return {"reference_sha256": fa.sha256, "reference_bytes": fa.bytes, "expected_file": fa.file,
            "approved_source_urls": [{"url": u} for u in fa.urls]}


def compare(doc: dict, inputs, anchors=None) -> tuple[list[dict], str]:
    """One item per required input file (plus one per stray input); the overall verdict is PASS, UNVERIFIED or HOLD.

    Only PASS means every required file of every anchored row matched its anchored source file, and the record agrees.
    """
    anchors = ANCHORS if anchors is None else anchors
    out: list[dict] = []
    problems = check(doc, anchors=anchors)
    if problems:
        out.append({"id": "(record)", "role": None, "file": None, "result": "RECORD_PROBLEM",
                    "reasons": problems})
    if not isinstance(inputs, dict) or inputs.get("schema") != INPUT_SCHEMA or not isinstance(inputs.get("rows"),
                                                                                                dict):
        out.append({"id": "(input)", "role": None, "file": None, "result": "BAD_INPUT_FORMAT",
                    "reasons": [f"input must be {{'schema': '{INPUT_SCHEMA}', 'rows': {{...}}}} with one entry per "
                                "row and role; the R1 flat form has no roles or provenance"]})
        given_rows: dict = {}
    else:
        given_rows = inputs["rows"]
    rows = {r.get("id"): r for r in doc.get("rows") or []}
    seen_hash: dict[str, list[int]] = {}
    for rid, a in anchors.items():
        g = given_rows.get(rid)
        if g is not None and not isinstance(g, dict):
            out.append({"id": rid, "role": None, "file": None, "result": "BAD_ENTRY",
                        "reasons": ["row entry must map roles to files"]})
            g = {}
        g = g or {}
        record = {f.get("role"): f for f in (rows.get(rid) or {}).get("input_files") or [] if isinstance(f, dict)}
        for role, fa in a.roles.items():
            given = g.get(role)
            result, reasons = _judge_file(_anchored_slot(fa), given)
            if fa is None and (record.get(role) or {}).get("reference_sha256") and given is not None:
                reasons = reasons + ["the record names a reference, but this file has no anchor in the tool: "
                                     "it is not verified"]
                if RESULTS[result] == PASS:
                    result = "NOT_ANCHORED"
            name = given.get("file") if isinstance(given, dict) else None
            out.append({"id": rid, "role": role, "file": _base(name) if isinstance(name, str) else None,
                        "result": result, "reasons": reasons})
            sha = given.get("sha256") if isinstance(given, dict) else None
            if isinstance(sha, str) and SHA.match(sha):
                seen_hash.setdefault(sha, []).append(len(out) - 1)
        for role in sorted(set(g) - set(a.roles), key=str):
            out.append({"id": rid, "role": role, "file": None, "result": "UNKNOWN_ROLE",
                        "reasons": [f"{rid} needs only {sorted(a.roles)}; this input is not compared"]})
    held = {k for k, r in rows.items() if r.get("status") != "CANDIDATE"} - set(anchors)
    for rid in sorted(set(given_rows) - set(anchors) - held, key=str):
        out.append({"id": rid, "role": None, "file": None, "result": "UNKNOWN_ROW",
                    "reasons": ["no such row; this input is not compared"]})
    for rid in sorted(set(given_rows) & held, key=str):
        out.append({"id": rid, "role": None, "file": None, "result": "HOLD_ROW_INPUT",
                    "reasons": ["this row is on HOLD and is never compared; remove the input"]})
    for sha, idx in seen_hash.items():
        if len(idx) > 1:
            for i in idx:
                out[i]["result"] = "DUPLICATE_HASH" if RESULTS[out[i]["result"]] != HOLD else out[i]["result"]
                out[i]["reasons"] = out[i]["reasons"] + [f"the same sha256 is given for {len(idx)} different files"]
    verdict = _worst(x["result"] for x in out)
    if not anchors:
        verdict = max(verdict, UNVERIFIED, key=_RANK.__getitem__)
    return out, verdict


EXIT = {PASS: 0, HOLD: 1, UNVERIFIED: 3}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--file", default=str(DEFAULT_FILE))
    m = sub.add_parser("compare")
    m.add_argument("--file", default=str(DEFAULT_FILE))
    m.add_argument("--inputs", required=True)
    a = ap.parse_args(argv)
    try:
        doc = load_json_strict(a.file)
    except (OSError, ValueError) as exc:
        print(f"HOLD record unreadable: {type(exc).__name__}: {exc}")
        return EXIT[HOLD]
    if a.cmd == "check":
        problems = check(doc)
        for line in problems:
            print("PROBLEM", line)
        rows = doc.get("rows") or []
        print(f"rows {len(rows)}, candidates {sum(r.get('status') == 'CANDIDATE' for r in rows)}, "
              f"hold {sum(r.get('status') == 'HOLD' for r in rows)}, problems {len(problems)}")
        return 1 if problems else 0
    try:
        inputs = load_json_strict(a.inputs)
    except (OSError, ValueError) as exc:
        print(f"HOLD      inputs unreadable: {type(exc).__name__}: {exc}")
        print("verdict HOLD (no input was compared)")
        return EXIT[HOLD]
    report, verdict = compare(doc, inputs)
    for item in report:
        cls = RESULTS[item["result"]]
        print(f"{cls:<10} {item['result']:<24} {item['id']:<16} {item['role'] or '':<11} {item['file'] or ''}")
        if cls != PASS:
            for why in item["reasons"]:
                print(f"{'':<12}- {why}")
    n = {k: sum(RESULTS[x["result"]] == k for x in report) for k in (PASS, UNVERIFIED, HOLD)}
    print(f"verdict {verdict}: verified {n[PASS]}, unverified {n[UNVERIFIED]}, hold {n[HOLD]}"
          + ("" if verdict == PASS else " (not a pass)") + "; not a rights approval")
    return EXIT[verdict]


if __name__ == "__main__":
    sys.exit(main())
