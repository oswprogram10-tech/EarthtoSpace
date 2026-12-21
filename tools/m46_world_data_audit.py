"""ETS-M46-WORLD-DATA-AUDIT-R2: one reproducible 1836 world-state join of population, resources and industry.

Standalone data checker: the game never reads anything here (no activation). It joins, keyed by the permanent 1836
state UID of the authoritative bindings (1,295 states: 178 play + 1,117 read-only; status areas are not states),
the four evidence packages handed over for R2 (data/history/1836/world_audit/inputs, byte-pinned by
inputs/archives.json) with the repository files:

* population: the population R3 candidate of every state (1,253 values, 42 holds) by class - record dated 1 January
  1836, record for the year 1836, approved year-end proxy (Bourbon 108538 on 1836-12-31), record of another date,
  partial estimate, grid estimate, evidenced zero (none), hold/unknown; beside it, each kept apart and never summed:
  the recorded evidence rows of this audit (population_evidence_1836.json), the legacy working estimate
  (countries.json), the simulation activation (scenario_1836.json) and, for the 8 Belgian UIDs, the opt-in pilot's
  own value and pilot simulation value;
* resources: the 12 sourced deposit rows by status (producing / known undeveloped / hidden after the start; a state
  without a row is unknown), cross-checked against the R2 input; splits by transferred land area, conserved;
* industry: the industry R2 evidence rows (471 rows on 315 states: documentary 1836 classes apart from indirect
  ones; evidenced specific zeros apart) and the facilities R3 candidates per state x facility key (7,770 rows; R2
  candidate + R3 delta, the 49 R3 delta rows never added twice). A new level counts as a candidate only on a
  documentary or national-GDP basis and only when existing stock + new <= 10; the 169 legacy over-cap pairs are
  flagged and kept, never reduced.

Each field names its source (data/history/1836/world_audit/sources.json) and the row/field inside it; the join
records the revision of every input, so a changed input makes ``--check`` fail until the join is rebuilt.

    python tools/m46_world_data_audit.py            # check: inputs sound, committed join == rebuilt join
    python tools/m46_world_data_audit.py --write    # rebuild data/history/1836/world_audit/world_state_join_1836.json
    python tools/m46_world_data_audit.py --report   # coverage tables (markdown) for the report
"""

from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import io
import json
import math
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

AUDIT_DIR = Path("data/history/1836/world_audit")
INPUTS_DIR = AUDIT_DIR / "inputs"
JOIN_PATH = AUDIT_DIR / "world_state_join_1836.json"
SOURCES_PATH = AUDIT_DIR / "sources.json"
JOIN_SCHEMA = "ets.m46.world_state_join.v2"
POP_SCHEMA = "ets.m46.world_population_evidence.v1"
IND_SCHEMA = "ets.m46.world_industry_evidence.v1"
SOURCES_SCHEMA = "ets.m46.world_audit_sources.v1"
ARCHIVES_SCHEMA = "ets.m46.world_audit_archives.v1"
YEAR = 1836
START_DATE = "1836-01-01"
TEAMS = ("EUR", "ASI", "AFR", "SAM", "NAO")
LINK_GAME, LINK_READONLY = "game", "readonly"
CODE_PREFIX = "hist1836."
FACILITY_CAP = 10  # start levels per facility type per state, existing stock included
LEGACY_POP_DATE = "1830s-1840s"
SIM_DATE = "1836 game start (week 0)"

POP_KINDS = ("recorded", "partial_count", "estimate")
POP_SCOPES = ("whole_state", "part_of_people", "part_of_land")
POP_EVIDENCE = ("sourced", "producer_approved")
IND_KINDS = ("documentary", "gdp_fallback")

# population R3 coverage_status -> audit class (record / partial / grid / zero / hold kept apart)
POP_CLASS = {
    "dated_admin_total": "record_start_date",       # a count dated 1 January 1836
    "year_proxy": "record_1836_year",               # a count for the year 1836 (day not given)
    "approved_year_proxy": "approved_year_end_proxy",  # Bourbon 1836-12-31, producer-approved stand-in
    "window_proxy": "off_date_record_proxy",        # a record of another date carried to 1836
    "earlier_proxy": "off_date_record_proxy",
    "later_proxy": "off_date_record_proxy",
    "interpolated_proxy": "off_date_record_proxy",
    "partial_estimate": "partial_estimate",          # part counts + stated estimator
    "partial_prior": "partial_estimate",
    "grid_proxy": "grid_estimate",                   # later reconstruction grid (HYDE), no direct count
    "unstable_hold": "hold_unknown",
    "unknown": "hold_unknown",
    "settlement_unconfirmed": "hold_unknown",
}
POP_BUCKETS = ("record_start_date", "record_1836_year", "approved_year_end_proxy", "off_date_record_proxy",
               "partial_estimate", "grid_estimate", "evidenced_zero", "hold_unknown")
POP_DECISIONS = ("retain", "replace", "fill", "hold")
ZERO_ESTABLISHED = "established"
# R3 confidence vocabulary (exact, lower case): value rows use the graded ones, holds may also be unknown / n/a
POP_CONFIDENCE = ("very_low", "low", "medium", "high")
POP_HOLD_CONFIDENCE = POP_CONFIDENCE + ("unknown", "n/a")
# an explicit 0 is accepted only as one dated whole-state record, with a human-registered evidence row
# (ZERO_EVIDENCE_PATH) that pins the table/page, the date, the whole-state total, the UID and the recorded 0.
# Free text in the R3 row (source_geography, notes) never approves a zero on its own. Per class, the single ISO
# observation date must lie in this window (audit rule: the start day, the start year, the R3 window 1835-1837,
# or ten years before / after the start); holds, partial counts, grid models, interpolations and approved
# year-end proxies cannot carry a zero.
ZERO_CLASS_WINDOWS = {
    "dated_admin_total": ("1836-01-01", "1836-01-01"),
    "year_proxy": ("1836-01-01", "1836-12-31"),
    "window_proxy": ("1835-01-01", "1837-12-31"),
    "earlier_proxy": ("1826-01-01", "1835-12-31"),
    "later_proxy": ("1836-01-02", "1846-12-31"),
}
ZERO_RECORD_CLASSES = tuple(ZERO_CLASS_WINDOWS)
ZERO_DECISIONS = ("retain", "replace", "fill")
ZERO_CONFIDENCE = ("low", "medium", "high")
ZERO_EVIDENCE_PATH = AUDIT_DIR / "population_zero_evidence_1836.json"
ZERO_EVIDENCE_SCHEMA = "ets.m46.world_population_zero_evidence.v1"
ZERO_EVIDENCE_SRC = "SRC-ZERO-EVIDENCE"
ZERO_SCOPE = "whole_state_total"
ZERO_CHECKS = ("table_page", "date", "whole_state_total", "uid", "value_zero")
# scope words that mark part of a state; a zero row's R3 scope text must name the state and carry none of them
ZERO_PART_WORDS = re.compile(r"\b(only|part|parts|partial|household|households|family|village|town|city|parish|"
                             r"district|quarter|excluding|except|sample)\b|일부|마을|가구", re.IGNORECASE)
EMPTY_ZERO_EVIDENCE = {"schema": ZERO_EVIDENCE_SCHEMA, "year": YEAR, "rows": []}

# industry R2 coverage classes: documentary for 1836 vs indirect (another date, context, lead or inference only)
IND_DOC_CLASSES = ("JAN_USE", "JAN_STOCK", "YEAR_LINK", "WINDOW", "POST_MONTH")
IND_INDIRECT_CLASSES = ("NEAR_INFERENCE", "BROAD_CONTEXT", "LEAD_ONLY", "LATER_ONLY", "POST_START")
IND_ZERO = ("not_zero_claim", "observed_specific_only", "reported_inactive_specific_only")
IND_SPECIFIC_ZERO = "reported_inactive_specific_only"

# facilities R3 budget methods: national GDP (Maddison 1836 or nearest year) vs population / land models
FAC_GDP_METHODS = ("MPD_1836", "MPD_NEAR")
FAC_METHODS = FAC_GDP_METHODS + ("POP_ALTERNATIVE", "POP_UID_SUBSET", "POP_HISTORICAL_KINGDOM", "HOLD")
FAC_LEGACY_CLASSES = ("EMPTY", "POSITIVE", "EQ10", "GT10")
FAC_DECISIONS = ("gdp_fallback_candidate", "hold_documentary_first", "hold_no_document_or_gdp", "refuse_over_cap")

BELGIUM_MIXED_BASES = (278, 282, 283, 285, 287, 2304, 2962)

# sources.json id -> key in the loaded inputs
JSON_INPUTS = {"SRC-COUNTRIES": "countries", "SRC-SCENARIO": "scenario", "SRC-RESOURCES": "resources",
               "SRC-POP-EVIDENCE": "population", "SRC-IND-EVIDENCE": "industry", "SRC-ARCHIVES": "archives",
               "SRC-BELGIUM-PILOT": "belgium", "SRC-BELGIUM-SCENARIO": "belgium_scenario"}
TSV_INPUTS = {"SRC-POP-R3": "pop_r3", "SRC-POP-R3-CHANGES": "pop_r3_changes", "SRC-POP-R3-BINDINGS": "pop_r3_bindings",
              "SRC-IND-R2-EVIDENCE": "ind_evidence", "SRC-IND-R2-MANIFEST": "ind_manifest",
              "SRC-FAC-R3-KEYAUDIT": "fac_keys", "SRC-FAC-R3-STATES": "fac_states", "SRC-FAC-R3-BUDGET": "fac_budget",
              "SRC-FAC-R3-DELTA": "fac_delta", "SRC-FAC-R3-LEGACY": "fac_legacy"}
RAW_JSON_INPUTS = {"SRC-RES-R2-INPUT": "res_r2"}

_URL = re.compile(r"https?://[^\s|,\"'\]]+")


class AuditError(Exception):
    """An input is missing, damaged or not the approved one."""


# ------------------------------------------------------------------------------------------------ hashing / io
def canonical_sha(obj: Any) -> str:
    """SHA-256 of the JSON value re-serialised with sorted keys: whitespace and line endings do not matter."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def _read_json(root: Path, rel: str | Path) -> Any:
    p = root / rel
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AuditError(f"{rel}: 읽을 수 없습니다({exc})") from exc


def _read_bytes(root: Path, rel: str | Path) -> bytes:
    try:
        return (root / rel).read_bytes()
    except OSError as exc:
        raise AuditError(f"{rel}: 읽을 수 없습니다({exc})") from exc


def parse_tsv(raw: bytes) -> list[dict]:
    """Tab-separated table (UTF-8, optional BOM) -> rows; each row carries ``_line``, its physical line number."""
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter="\t")
    rows = []
    for r in reader:
        if None in r or any(v is None for v in r.values()):
            raise AuditError(f"줄 {reader.line_num}: 열 수가 머리줄과 다릅니다")
        r["_line"] = reader.line_num
        rows.append(r)
    return rows


def archive_errors(archives: Any, committed_sha: dict[str, str]) -> list[str]:
    """``archives.json`` against the committed input tables: every committed table is a ZIP member, byte for byte."""
    if not isinstance(archives, dict) or archives.get("schema") != ARCHIVES_SCHEMA \
            or not isinstance(archives.get("packages"), list):
        return [f"inputs/archives.json 규격이 다릅니다(schema {ARCHIVES_SCHEMA}, packages 목록)"]
    out, listed = [], set()
    for pkg in archives["packages"]:
        pid = pkg.get("id")
        if not re.fullmatch(r"[0-9a-f]{64}", str(pkg.get("zip_sha256", ""))):
            out.append(f"묶음 {pid}: zip_sha256가 없습니다")
        members = pkg.get("members") or {}
        for fn, c in (pkg.get("committed") or {}).items():
            rel = f"{INPUTS_DIR.as_posix()}/{pid}/{fn}"
            listed.add(rel)
            if members.get(c.get("member")) != c.get("sha256"):
                out.append(f"{rel}: ZIP 구성 파일 {c.get('member')}의 해시와 다르게 적혀 있습니다")
            got = committed_sha.get(rel)
            if got is None:
                out.append(f"{rel}: 저장소에 없거나 sources.json이 가리키지 않습니다")
            elif got != c.get("sha256"):
                out.append(f"{rel}: 커밋된 파일이 ZIP 구성 파일과 바이트가 다릅니다")
    for rel in sorted(set(committed_sha) - listed):
        out.append(f"{rel}: archives.json에 없는 입력 파일입니다")
    return out


def load_inputs(root: Path = ROOT) -> dict:
    """Every input of the join, with the revision of each source (sources.json). Raises AuditError when a binding
    is not the approved one, the world layer is not the one the bindings name, or a committed input table is not
    byte for byte the ZIP member that archives.json names."""
    from game.geo import state_bindings as sb

    sources = _read_json(root, SOURCES_PATH)
    if not isinstance(sources, dict) or sources.get("schema") != SOURCES_SCHEMA:
        raise AuditError(f"{SOURCES_PATH}: schema가 {SOURCES_SCHEMA}가 아닙니다")
    reg = {s["id"]: s for s in sources.get("sources", [])}
    manifest = _read_json(root, "data/review/sb05_bindings_manifest.json")
    approved = (manifest.get("years") or {}).get(str(YEAR)) or {}
    inputs: dict = {"sources": sources, "bindings": {}, "revisions": {}, "approved_bindings": dict(approved)}
    world_ref = None
    for team in TEAMS:
        src = reg[f"SRC-BIND-{team}"]
        doc = _read_json(root, src["path"])
        if doc.get("schema") != sb.SCHEMA or doc.get("year") != YEAR or doc.get("team") != team \
                or sb.content_sha(doc) != doc.get("content_sha256") or doc.get("content_sha256") != approved.get(team):
            raise AuditError(f"{src['path']}: 승인된 1836 주 편성이 아닙니다(내용 해시)")
        if world_ref is None:
            world_ref = doc.get("world_layer")
        elif doc.get("world_layer") != world_ref:
            raise AuditError("다섯 주 편성 파일이 서로 다른 1836 세계 층을 가리킵니다")
        inputs["bindings"][team] = doc
        inputs["revisions"][src["id"]] = doc["content_sha256"]
    geo_src = reg["SRC-WORLD-GEO"]
    raw = _read_bytes(root, geo_src["path"])
    geo_sha = hashlib.sha256(raw).hexdigest()
    if not world_ref or geo_sha != world_ref.get("geo_json_sha256"):
        raise AuditError(f"{geo_src['path']}: 주 편성이 가리키는 1836 세계 층이 아닙니다(바이트 해시)")
    geo = json.loads(raw)
    land = [p for p in geo["provinces"] if p.get("kind") == "land"]
    inputs["areas"] = {int(p["uid"]): Decimal(repr(float(p["area_km2"]))) for p in land}
    inputs["parent"] = {int(p["uid"]): int(p["parent_uid"]) for p in land if p.get("parent_uid") is not None}
    inputs["revisions"][geo_src["id"]] = geo_sha
    for sid, key in JSON_INPUTS.items():
        obj = _read_json(root, reg[sid]["path"])
        inputs[key] = obj
        inputs["revisions"][sid] = canonical_sha(obj)
    committed_sha = {}
    for sid, key in list(TSV_INPUTS.items()) + list(RAW_JSON_INPUTS.items()):
        src = reg[sid]
        if src.get("revision_kind") != "raw_sha256":
            raise AuditError(f"{sid}: 입력 표는 바이트 해시(raw_sha256)로 고정해야 합니다")
        b = _read_bytes(root, src["path"])
        sha = hashlib.sha256(b).hexdigest()
        committed_sha[Path(src["path"]).as_posix()] = sha
        inputs["revisions"][sid] = sha
        try:
            inputs[key] = parse_tsv(b) if sid in TSV_INPUTS else json.loads(b.decode("utf-8"))
        except (AuditError, ValueError) as exc:
            raise AuditError(f"{src['path']}: {exc}") from exc
    errs = archive_errors(inputs["archives"], committed_sha)
    if errs:
        raise AuditError("; ".join(errs))
    for sid, s in reg.items():
        if s.get("revision_kind") == "message":
            inputs["revisions"][sid] = s["revision"]
    # human-registered zero evidence: optional (no real zero exists; nothing is registered in the canon)
    inputs["zero_evidence"] = EMPTY_ZERO_EVIDENCE
    if (root / ZERO_EVIDENCE_PATH).exists():
        ze = _read_json(root, ZERO_EVIDENCE_PATH)
        inputs["zero_evidence"] = ze
        inputs["revisions"][ZERO_EVIDENCE_SRC] = canonical_sha(ze)
    return inputs


def iso_date(s: Any) -> datetime.date | None:
    """A real calendar day written YYYY-MM-DD (1836-02-31, 1836-1-5 or '1836' are not)."""
    if not isinstance(s, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------------ states / areas
def state_table(inputs: dict) -> list[dict]:
    """The 1,295 authoritative 1836 states (status areas excluded), sorted by permanent UID."""
    rows = []
    for team in TEAMS:
        for s in inputs["bindings"][team]["states"]:
            rows.append({"state_uid": int(s["region_uid"]), "state_code": str(s["code"]), "team": team,
                         "name_ko": str(s.get("name_ko", "")), "entity_key": str(s.get("entity_key", "")),
                         "link": str(s["link"]), "piece_uids": [int(p) for p in s["piece_uids"]]})
    rows.sort(key=lambda r: r["state_uid"])
    return rows


def _unit_of_piece(inputs: dict) -> dict[int, str]:
    out = {}
    for team in TEAMS:
        doc = inputs["bindings"][team]
        for kind in ("states", "areas"):
            for s in doc.get(kind, []):
                for p in s["piece_uids"]:
                    out[int(p)] = str(s["code"])
    return out


def overlaps(inputs: dict) -> dict:
    """Duplicate UIDs / codes and pieces claimed by more than one state or status area."""
    uid_n, code_n, piece_owner = Counter(), Counter(), defaultdict(list)
    for team in TEAMS:
        doc = inputs["bindings"][team]
        for kind in ("states", "areas"):
            for s in doc.get(kind, []):
                uid_n[int(s["region_uid"])] += 1
                code_n[str(s["code"])] += 1
                for p in s["piece_uids"]:
                    piece_owner[int(p)].append(str(s["code"]))
    no_area = sorted(p for p in piece_owner if p not in inputs["areas"])
    return {"duplicate_uids": sorted(u for u, n in uid_n.items() if n > 1),
            "duplicate_codes": sorted(c for c, n in code_n.items() if n > 1),
            "pieces_in_more_than_one_unit": sorted(p for p, o in piece_owner.items() if len(o) > 1),
            "pieces_without_land_area": no_area,
            "pieces_total": len(piece_owner)}


def land_area(piece_uids: list[int], areas: dict[int, Decimal]) -> Decimal:
    """Exact decimal sum of the pieces' land areas (km2, as the world layer records them)."""
    total = Decimal(0)
    for p in piece_uids:
        if p not in areas:
            raise AuditError(f"조각 {p}의 육지 면적이 1836 세계 층에 없습니다")
        total += areas[p]
    return total


def split_by_land_area(amount: int | None, parts: list[tuple[int, Any]]) -> list[int | None]:
    """Split a whole quantity over parts in proportion to the land area each part receives (``(state_uid, area)``,
    area > 0), not by equal counts of parts or provinces. Exact rational arithmetic, conserved: every part gets
    floor(amount * area / total), the remainder goes one by one to the largest fractional parts, ties by state UID.
    The same parts in any order get the same quantities. Unknown amount -> unknown for every part (never 0)."""
    if amount is None:
        return [None] * len(parts)
    if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
        raise ValueError("amount must be a whole number >= 0 or None")
    if not parts:
        raise ValueError("no parts")
    uids = [int(u) for u, _ in parts]
    if len(set(uids)) != len(uids):
        raise ValueError("a state appears twice among the parts")
    areas = [Fraction(str(a)) if not isinstance(a, Fraction) else a for _, a in parts]
    if any(a <= 0 for a in areas):
        raise ValueError("every part needs a land area > 0")
    total = sum(areas, Fraction(0))
    quota = [amount * a / total for a in areas]
    base = [math.floor(q) for q in quota]
    rest = amount - sum(base)
    order = sorted(range(len(parts)), key=lambda i: (-(quota[i] - base[i]), uids[i]))
    for i in order[:rest]:
        base[i] += 1
    return base


def transferred_area(state_pieces: list[int], transferred: list[int], areas: dict[int, Decimal]) -> Decimal:
    """Land area a state hands over when ``transferred`` pieces (all of them its own) change hands."""
    own = set(state_pieces)
    stray = [p for p in transferred if p not in own]
    if stray:
        raise ValueError(f"pieces {stray[:5]} are not this state's")
    if len(set(transferred)) != len(transferred):
        raise ValueError("a piece is transferred twice")
    return land_area(transferred, areas)


# ------------------------------------------------------------------------------------------------ contracts
def population_errors(raw: Any, states_by_uid: dict[int, dict]) -> list[str]:
    """Contract of the population evidence file (empty = sound). Optional fields: ``proxy_for_start`` (true when
    the date is a 1836 day other than the 1 January start), ``components`` (printed parts that add up to value),
    ``scope_constraint`` (what the count may leave out)."""
    if not isinstance(raw, dict) or raw.get("schema") != POP_SCHEMA or raw.get("year") != YEAR \
            or not isinstance(raw.get("rows"), list):
        return [f"인구 근거 파일 규격이 다릅니다(schema {POP_SCHEMA}, year {YEAR}, rows 목록)"]
    out, ids, seen = [], set(), set()
    required = {"row_id", "state_uid", "state_code", "kind", "value", "unit", "date", "scope", "estimator", "evidence"}
    optional = {"proxy_for_start", "components", "scope_constraint"}
    for n, r in enumerate(raw["rows"]):
        where = f"인구 행 {r.get('row_id', n) if isinstance(r, dict) else n}"
        if not isinstance(r, dict) or not required <= set(r) or not set(r) <= required | optional:
            out.append(f"{where}: 항목이 규격과 다릅니다(필수 {sorted(required)}, 선택 {sorted(optional)})")
            continue
        if not isinstance(r["row_id"], str) or not r["row_id"] or r["row_id"] in ids:
            out.append(f"{where}: row_id가 없거나 중복됩니다")
        ids.add(r["row_id"])
        st = states_by_uid.get(r["state_uid"]) if isinstance(r["state_uid"], int) else None
        if st is None or st["state_code"] != r["state_code"]:
            out.append(f"{where}: 1836 승인 주 UID·코드가 아닙니다({r['state_uid']}, {r['state_code']})")
        if r["kind"] not in POP_KINDS:
            out.append(f"{where}: kind는 {POP_KINDS} 중 하나여야 합니다")
            continue
        v = r["value"]
        v_ok = isinstance(v, int) and not isinstance(v, bool) and v >= 1
        if not v_ok:
            out.append(f"{where}: value는 1 이상의 정수여야 합니다(모르면 행을 두지 않음: 0이나 null 금지)")
        if r["unit"] != "persons":
            out.append(f"{where}: unit은 persons여야 합니다")
        date = r["date"]
        if not isinstance(date, str) or not date.strip():
            out.append(f"{where}: date(기준 연도 표시)가 없습니다")
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and iso_date(date) is None:
            out.append(f"{where}: date {date}는 실제 달력 날짜가 아닙니다")
        elif date.startswith(f"{YEAR}-") and date != START_DATE and r.get("proxy_for_start") is not True:
            out.append(f"{where}: 시작일({START_DATE})이 아닌 {date} 값은 proxy_for_start=true로 대용치임을 밝혀야 합니다")
        if "proxy_for_start" in r and not isinstance(r["proxy_for_start"], bool):
            out.append(f"{where}: proxy_for_start는 true/false여야 합니다")
        if "components" in r:
            c = r["components"]
            if not isinstance(c, list) or not c or any(not isinstance(x, int) or isinstance(x, bool) or x < 0
                                                       for x in c):
                out.append(f"{where}: components는 0 이상의 정수 목록이어야 합니다")
            elif v_ok and sum(c) != v:
                out.append(f"{where}: components 합 {sum(c)}가 value {v}와 다릅니다")
        if "scope_constraint" in r and (not isinstance(r["scope_constraint"], str)
                                        or not r["scope_constraint"].strip()):
            out.append(f"{where}: scope_constraint가 비어 있습니다")
        if r["scope"] not in POP_SCOPES:
            out.append(f"{where}: scope는 {POP_SCOPES} 중 하나여야 합니다")
        if r["kind"] == "recorded":
            if r["scope"] != "whole_state" or r["estimator"] is not None:
                out.append(f"{where}: recorded는 주 전체(whole_state)이고 estimator가 null이어야 합니다")
        elif not isinstance(r["estimator"], str) or not r["estimator"].strip():
            out.append(f"{where}: {r['kind']}는 estimator(추정 방법)를 밝혀야 합니다")
        ev = r["evidence"]
        if not isinstance(ev, dict) or ev.get("status") not in POP_EVIDENCE or not ev.get("source") \
                or not ev.get("field"):
            out.append(f"{where}: evidence에 status({POP_EVIDENCE})·source·field가 있어야 합니다")
        key = (r["state_uid"], r["kind"], r["scope"], r["date"])
        if key in seen:
            out.append(f"{where}: 같은 주·종류·범위·날짜의 행이 중복됩니다")
        seen.add(key)
    return out


def legacy_levels(scenario: dict) -> dict[str, dict[str, int]]:
    """Play-state code -> canonical building key -> total legacy start level (simulation activation)."""
    from game.core.buildings import canonical_building_key

    out: dict[str, dict[str, int]] = {}
    for r in scenario["regions"]:
        per: dict[str, int] = defaultdict(int)
        for b in r.get("buildings", []):
            per[canonical_building_key(str(b["key"]))] += int(b["level"])
        out[str(r["code"])] = dict(sorted(per.items()))
    return out


def industry_errors(raw: Any, states_by_uid: dict[int, dict], legacy: dict[str, dict[str, int]],
                    facility_keys: set[str]) -> list[str]:
    """Contract of the accepted industry rows file (empty = sound): documentary first, national-GDP fallback only
    for a state with no documentary row, 1..10 start levels per facility type existing stock included, one row per
    state and facility type (never stacked twice), no new row on a legacy over-cap pair (kept as it is, flagged)."""
    if not isinstance(raw, dict) or raw.get("schema") != IND_SCHEMA or raw.get("year") != YEAR \
            or raw.get("cap_per_facility_type") != FACILITY_CAP or not isinstance(raw.get("rows"), list):
        return [f"산업 근거 파일 규격이 다릅니다(schema {IND_SCHEMA}, year {YEAR}, "
                f"cap_per_facility_type {FACILITY_CAP}, rows 목록)"]
    from game.core.buildings import canonical_building_key

    allowed = {"row_id", "state_uid", "state_code", "facility", "kind", "start_levels", "date", "evidence"}
    out, ids, pairs = [], set(), set()
    documented_states = {r.get("state_uid") for r in raw["rows"]
                         if isinstance(r, dict) and r.get("kind") == "documentary"}
    for n, r in enumerate(raw["rows"]):
        where = f"산업 행 {r.get('row_id', n) if isinstance(r, dict) else n}"
        if not isinstance(r, dict) or set(r) != allowed:
            out.append(f"{where}: 항목이 규격과 다릅니다({sorted(allowed)})")
            continue
        if not isinstance(r["row_id"], str) or not r["row_id"] or r["row_id"] in ids:
            out.append(f"{where}: row_id가 없거나 중복됩니다")
        ids.add(r["row_id"])
        st = states_by_uid.get(r["state_uid"]) if isinstance(r["state_uid"], int) else None
        if st is None or st["state_code"] != r["state_code"]:
            out.append(f"{where}: 1836 승인 주 UID·코드가 아닙니다({r['state_uid']}, {r['state_code']})")
            continue
        fac = r["facility"]
        if not isinstance(fac, str) or canonical_building_key(fac) != fac or fac not in facility_keys:
            out.append(f"{where}: facility는 1836 시설 종류의 정식 building.* 키여야 합니다({sorted(facility_keys)})")
            continue
        lv = r["start_levels"]
        if not isinstance(lv, int) or isinstance(lv, bool) or not 1 <= lv <= FACILITY_CAP:
            out.append(f"{where}: start_levels는 기존 시설 포함 1~{FACILITY_CAP}이어야 합니다")
        if not isinstance(r["date"], str) or not r["date"].strip():
            out.append(f"{where}: date가 없습니다")
        if (r["state_uid"], fac) in pairs:
            out.append(f"{where}: 같은 주·시설 종류에 두 번 쌓을 수 없습니다")
        pairs.add((r["state_uid"], fac))
        old = legacy.get(st["state_code"], {}).get(fac, 0)
        if old > FACILITY_CAP:
            out.append(f"{where}: 기존 시나리오 단계 {old}가 이미 상한 {FACILITY_CAP}을 넘습니다(그대로 두고 표시만 함)")
        ev = r["evidence"]
        if r["kind"] == "documentary":
            if not isinstance(ev, dict) or ev.get("status") != "sourced" or not ev.get("source") or not ev.get("field"):
                out.append(f"{where}: documentary는 evidence(status sourced, source, field)가 있어야 합니다")
        elif r["kind"] == "gdp_fallback":
            if r["state_uid"] in documented_states:
                out.append(f"{where}: 문헌 근거가 있는 주에는 GDP 대체 단계를 둘 수 없습니다")
            if not isinstance(ev, dict) or ev.get("status") != "national_gdp_fallback" \
                    or not ev.get("national_gdp_source") or not ev.get("national_gdp_field") or not ev.get("method"):
                out.append(f"{where}: gdp_fallback은 evidence(status national_gdp_fallback, national_gdp_source, "
                           f"national_gdp_field, method)가 있어야 합니다")
        else:
            out.append(f"{where}: kind는 {IND_KINDS} 중 하나여야 합니다")
    return out


def resource_errors(raw: Any, states_by_uid: dict[int, dict]) -> list[str]:
    """The deposit file against the R1-R3 contract, parts named by authoritative 1836 UID + code."""
    from game.history import resource_discovery as rd

    return rd.contract_errors(raw, {u: s["state_code"] for u, s in states_by_uid.items()})


def source_errors(inputs: dict) -> list[str]:
    ids = [s.get("id") for s in inputs["sources"].get("sources", [])]
    out = [f"출처 id {i}가 중복됩니다" for i, n in Counter(ids).items() if n > 1]
    missing = sorted(set(inputs["revisions"]) - set(ids))
    unused = sorted(set(ids) - set(inputs["revisions"]))
    return out + [f"출처 {m}가 sources.json에 없습니다" for m in missing] \
        + [f"sources.json의 {u}에 판본이 기록되지 않았습니다" for u in unused]


def _int(v: str, where: str, errs: list[str], lo: int = 0) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        errs.append(f"{where}: 정수가 아닙니다({v!r})")
        return 0
    if n < lo:
        errs.append(f"{where}: {lo} 이상이어야 합니다({n})")
    return n


def uid_code_errors(rows: list[dict], by_uid: dict[int, dict], name: str,
                    link_fields: tuple[str, ...] = ("link", "binding", "binding_link")) -> list[str]:
    """Every row's state_uid is an authoritative 1836 state, with the same code (and link, when the table has one)."""
    out = []
    for r in rows:
        where = f"{name} 줄 {r['_line']}"
        try:
            uid = int(r["state_uid"])
        except (KeyError, ValueError):
            out.append(f"{where}: state_uid가 정수가 아닙니다")
            continue
        st = by_uid.get(uid)
        if st is None:
            out.append(f"{where}: 1836 승인 주 UID가 아닙니다({uid})")
            continue
        if "state_code" in r and r["state_code"] != st["state_code"]:
            out.append(f"{where}: 코드가 승인 주 편성과 다릅니다({r['state_code']} != {st['state_code']})")
        for f in link_fields:
            if r.get(f) and r[f] != st["link"]:
                out.append(f"{where}: {f}가 승인 주 편성과 다릅니다({r[f]} != {st['link']})")
        if "scenario_year" in r and r["scenario_year"] != str(YEAR):
            out.append(f"{where}: scenario_year가 {YEAR}이 아닙니다")
    return out


def _one_row_per_state(rows: list[dict], by_uid: dict[int, dict], name: str) -> list[str]:
    n = Counter(int(r["state_uid"]) for r in rows if str(r.get("state_uid", "")).isdigit())
    out = [f"{name}: 주 {u}의 행이 {k}개입니다" for u, k in sorted(n.items()) if k > 1]
    missing = sorted(set(by_uid) - set(n))
    if missing:
        out.append(f"{name}: 행이 없는 1836 주 {len(missing)}개(예: {missing[:3]})")
    return out


# ------------------------------------------------------------------------------------------------ population R3
def pop_r3_errors(inputs: dict, by_uid: dict[int, dict]) -> list[str]:
    rows, changes = inputs["pop_r3"], inputs["pop_r3_changes"]
    out = uid_code_errors(rows, by_uid, "인구 R3") + _one_row_per_state(rows, by_uid, "인구 R3")
    out += uid_code_errors(changes, by_uid, "인구 R3 변경표")
    by = {int(r["state_uid"]): r for r in rows if r["state_uid"].isdigit()}
    zev = zero_evidence_by_uid(inputs)
    out += zero_evidence_errors(inputs.get("zero_evidence", EMPTY_ZERO_EVIDENCE), by_uid)
    for r in rows:
        where = f"인구 R3 줄 {r['_line']}"
        conf = r["confidence"]
        cls = r["coverage_status"]
        v = r["start_population_persons"].strip()
        zero_flag = r["historical_zero"] == ZERO_ESTABLISHED
        if cls not in POP_CLASS:
            out.append(f"{where}: 알 수 없는 분류 {cls}")
            continue
        if v == "":
            if POP_CLASS[cls] != "hold_unknown" or r["decision"] != "hold":
                out.append(f"{where}: 값이 비면 보류 분류(decision hold)여야 합니다({cls}, {r['decision']})")
            if zero_flag:
                out.append(f"{where}: 보류·미상 행에 historical_zero={ZERO_ESTABLISHED}가 있습니다(보류를 0으로 바꾸지 않음)")
            if conf not in POP_HOLD_CONFIDENCE:
                out.append(f"{where}: 신뢰도 {conf!r}가 허용 목록 {POP_HOLD_CONFIDENCE}에 없습니다")
            if r["state_uid"].isdigit() and int(r["state_uid"]) in zev:
                out.append(f"{where}: 보류·미상 행에 0 증거가 등록되어 있습니다(보류를 0으로 바꾸지 않음)")
            continue
        n = _int(v, where, out)
        if n == 0:
            ev = zev.get(int(r["state_uid"])) if r["state_uid"].isdigit() else None
            st = by_uid.get(int(r["state_uid"])) if r["state_uid"].isdigit() else None
            out += [f"{where}: {e}" for e in pop_zero_errors(r, ev, st)]
            continue
        if conf not in POP_CONFIDENCE:
            out.append(f"{where}: 신뢰도 {conf!r}가 허용 목록 {POP_CONFIDENCE}에 없습니다")
        if r["state_uid"].isdigit() and int(r["state_uid"]) in zev:
            out.append(f"{where}: 양수 {n}인데 0 증거가 등록되어 있습니다(증거·값 불일치)")
        if zero_flag:
            out.append(f"{where}: 양수 {n}인데 historical_zero={ZERO_ESTABLISHED}입니다(양수를 0으로 바꾸지 않음)")
        if POP_CLASS[cls] == "hold_unknown":
            out.append(f"{where}: 값이 있는데 분류 {cls}가 알려진 수치 분류가 아닙니다")
        if r["decision"] not in POP_DECISIONS or r["decision"] == "hold":
            out.append(f"{where}: decision {r['decision']}이 수치 행에 맞지 않습니다")
        if not _URL.search(r["source_url"]):
            out.append(f"{where}: 출처 URL이 없습니다")
    for c in changes:
        s = by.get(int(c["state_uid"])) if c["state_uid"].isdigit() else None
        if s is None:
            continue
        for f in ("start_population_persons", "coverage_status", "observation_date", "decision", "value_basis"):
            if c[f] != s[f]:
                out.append(f"인구 R3 변경표 줄 {c['_line']}: {f}가 본표와 다릅니다({c[f]!r} != {s[f]!r})")
    approved = inputs["approved_bindings"]
    teams = {r["team"]: r for r in inputs["pop_r3_bindings"]}
    for team in TEAMS:
        if teams.get(team, {}).get("content_sha256") != approved.get(team):
            out.append(f"인구 R3 묶음의 {team} 주 편성 해시가 승인값과 다릅니다")
    return out


def zero_evidence_by_uid(inputs: dict) -> dict[int, dict]:
    rows = (inputs.get("zero_evidence") or EMPTY_ZERO_EVIDENCE).get("rows") or []
    return {r["state_uid"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("state_uid"), int)}


def zero_evidence_errors(raw: Any, by_uid: dict[int, dict]) -> list[str]:
    """Contract of the human-registered zero evidence (empty = sound). One row per state: the authoritative UID and
    code, the recorded value 0, the real ISO date, the whole-state total scope, the R3 source_geography text it
    vouches for, the source (URL, title, table, page), who registered it and when, and the five checks done by hand
    (table/page, date, whole-state total, UID, value 0) all true."""
    if not isinstance(raw, dict) or raw.get("schema") != ZERO_EVIDENCE_SCHEMA or raw.get("year") != YEAR \
            or not isinstance(raw.get("rows"), list):
        return [f"0 증거 파일 규격이 다릅니다(schema {ZERO_EVIDENCE_SCHEMA}, year {YEAR}, rows 목록)"]
    allowed = {"row_id", "state_uid", "state_code", "value", "date", "scope", "r3_source_geography", "source",
               "registered_by", "registered_on", "checked"}
    out, ids, uids = [], set(), set()
    for n, r in enumerate(raw["rows"]):
        where = f"0 증거 {r.get('row_id', n) if isinstance(r, dict) else n}"
        if not isinstance(r, dict) or set(r) != allowed:
            out.append(f"{where}: 항목이 규격과 다릅니다({sorted(allowed)})")
            continue
        if not isinstance(r["row_id"], str) or not r["row_id"] or r["row_id"] in ids:
            out.append(f"{where}: row_id가 없거나 중복됩니다")
        ids.add(r["row_id"])
        st = by_uid.get(r["state_uid"]) if isinstance(r["state_uid"], int) and not isinstance(r["state_uid"], bool) \
            else None
        if st is None or st["state_code"] != r["state_code"]:
            out.append(f"{where}: 1836 정본 영구 UID·코드가 아닙니다({r['state_uid']}, {r['state_code']})")
        if r["state_uid"] in uids:
            out.append(f"{where}: 같은 주의 0 증거가 두 번 있습니다")
        uids.add(r["state_uid"])
        if r["value"] != 0 or isinstance(r["value"], bool) or not isinstance(r["value"], int):
            out.append(f"{where}: 기록값 value는 정수 0이어야 합니다({r['value']!r})")
        if iso_date(r["date"]) is None:
            out.append(f"{where}: date {r['date']!r}가 실제 달력 날짜(YYYY-MM-DD)가 아닙니다")
        if r["scope"] != ZERO_SCOPE:
            out.append(f"{where}: scope는 주 전체 집계({ZERO_SCOPE})여야 합니다({r['scope']!r})")
        if not isinstance(r["r3_source_geography"], str) or not r["r3_source_geography"].strip():
            out.append(f"{where}: r3_source_geography(대조한 R3 범위 표기)가 없습니다")
        src = r["source"]
        if not isinstance(src, dict) or set(src) != {"url", "title", "table", "page"} \
                or not isinstance(src.get("url"), str) or not re.fullmatch(r"https?://\S+", src["url"]) \
                or any(not isinstance(src.get(k), str) or not src[k].strip() for k in ("title", "table", "page")):
            out.append(f"{where}: source에 url(http/https)·title·table·page가 모두 있어야 합니다")
        if not isinstance(r["registered_by"], str) or not r["registered_by"].strip():
            out.append(f"{where}: registered_by(대조·등록한 사람)가 없습니다")
        if iso_date(r["registered_on"]) is None:
            out.append(f"{where}: registered_on이 실제 달력 날짜가 아닙니다")
        chk = r["checked"]
        if not isinstance(chk, dict) or set(chk) != set(ZERO_CHECKS) or any(chk[k] is not True for k in ZERO_CHECKS):
            out.append(f"{where}: checked에 {list(ZERO_CHECKS)} 다섯 항목이 모두 true여야 합니다")
    return out


def _state_keys(code: str, name_ko: str = "") -> list[str]:
    """Ways an R3 scope text may name a state: its code, the code key after the owner prefix (underscores as
    spaces), its Korean binding name."""
    body = code[len(CODE_PREFIX):] if code.startswith(CODE_PREFIX) else code
    if body[:4] in {f"{t}." for t in TEAMS}:
        body = body[4:]
    key = body.partition("_")[2] or body
    keys = [code.casefold(), key.replace("_", " ").casefold()]
    if name_ko.strip():
        keys.append(name_ko.strip().casefold())
    return keys


def zero_scope_errors(text: str, code: str, name_ko: str = "") -> list[str]:
    """Conservative guard on the R3 scope text of a zero row (never an approval by itself): it must name the state
    and carry no part-of-state word. It may refuse a sound zero; it never accepts one without registered evidence."""
    norm = text.replace("_", " ").casefold()
    out = []
    if not any(k and re.search(rf"(?<![0-9a-z]){re.escape(k)}(?![0-9a-z])", norm) for k in _state_keys(code, name_ko)):
        out.append(f"0의 범위 표기 {text!r}가 주 {code}를 가리키지 않습니다(주 전체 범위 확인 불가)")
    if ZERO_PART_WORDS.search(text):
        out.append(f"0의 범위 표기 {text!r}에 주 일부를 뜻하는 말이 있습니다(주 전체 범위 아님)")
    return out


def pop_zero_errors(r: dict, evidence: dict | None = None, state: dict | None = None) -> list[str]:
    """Why a population R3 row with value 0 is not a verified explicit zero (empty = it is one). The R3 row needs:
    the evidence flag (historical_zero = established), a source URL, a whole-state dated record class whose single
    real ISO date lies in the class window (ZERO_CLASS_WINDOWS), a confidence from ZERO_CONFIDENCE and a numeric
    decision (not hold). And a human-registered evidence row (zero_evidence_errors) must match it exactly: same UID
    and code, value 0, same date, the same R3 source_geography text, and its source URL among the R3 row's URLs.
    Free text alone (source_geography, notes) never approves a zero."""
    out = []
    if r["historical_zero"] != ZERO_ESTABLISHED:
        out.append(f"0은 근거 있는 0(historical_zero={ZERO_ESTABLISHED})일 때만 허용합니다({r['historical_zero']})")
    urls = set(_URL.findall(r["source_url"]))
    if not urls:
        out.append("0의 출처 URL이 없습니다")
    cls = r["coverage_status"]
    date = r["observation_date"].strip()
    d = iso_date(date)
    if cls not in ZERO_RECORD_CLASSES:
        out.append(f"0은 주 전체 범위의 날짜 있는 기록 분류여야 합니다({cls}: 보류·부분·격자·보간·승인 대용 불가)")
    if not date:
        out.append("0의 시점(observation_date)이 없습니다")
    elif d is None:
        out.append(f"0의 시점 {date!r}가 실제 달력 날짜(YYYY-MM-DD 하나)가 아닙니다")
    elif cls in ZERO_CLASS_WINDOWS:
        lo, hi = ZERO_CLASS_WINDOWS[cls]
        if not iso_date(lo) <= d <= iso_date(hi):
            out.append(f"0의 시점 {date}가 분류 {cls}의 시간 범위 {lo}~{hi}와 맞지 않습니다")
    if not r["source_geography"].strip():
        out.append("0의 대상 범위(source_geography)가 없습니다")
    else:
        out += zero_scope_errors(r["source_geography"], r["state_code"], (state or {}).get("name_ko", ""))
    if r["confidence"] not in ZERO_CONFIDENCE:
        out.append(f"0의 신뢰도 {r['confidence']!r}가 허용 목록 {ZERO_CONFIDENCE}에 없습니다")
    if r["decision"] not in ZERO_DECISIONS:
        out.append(f"0의 판정 decision이 {ZERO_DECISIONS} 중 하나가 아닙니다({r['decision']})")
    if evidence is None:
        out.append("0을 대조·등록한 명시 증거(원문 표/쪽·날짜·주 전체 집계·UID·기록값 0)가 없습니다")
        return out
    uid = int(r["state_uid"]) if r["state_uid"].isdigit() else None
    if evidence.get("state_uid") != uid or evidence.get("state_code") != r["state_code"]:
        out.append("0 증거의 UID·코드가 R3 행과 다릅니다")
    if evidence.get("value") != 0 or r["start_population_persons"].strip() != "0":
        out.append("0 증거의 기록값과 R3 값이 0으로 일치하지 않습니다")
    if evidence.get("date") != date:
        out.append(f"0 증거의 날짜 {evidence.get('date')!r}가 R3 시점 {date!r}와 다릅니다")
    if evidence.get("scope") != ZERO_SCOPE:
        out.append("0 증거가 주 전체 집계가 아닙니다")
    if evidence.get("r3_source_geography") != r["source_geography"]:
        out.append("0 증거가 대조한 범위 표기가 R3 source_geography와 다릅니다")
    if (evidence.get("source") or {}).get("url") not in urls:
        out.append("0 증거의 원문 URL이 R3 source_url에 없습니다")
    return out


def _pop_bucket(r: dict, evidence: dict | None = None, state: dict | None = None) -> str:
    """Audit class of a population R3 row. A hold stays a hold and a positive value stays its class; 0 becomes
    evidenced_zero only when it passes pop_zero_errors with its registered evidence (otherwise the join is refused,
    never relabelled)."""
    v = r["start_population_persons"].strip()
    if v == "":
        return "hold_unknown"
    if int(v) == 0:
        errs = pop_zero_errors(r, evidence, state)
        if errs:
            raise AuditError(f"인구 R3 줄 {r['_line']}: 검증되지 않은 0입니다({'; '.join(errs)})")
        return "evidenced_zero"
    return POP_CLASS[r["coverage_status"]]


def bourbon_errors(inputs: dict, by_uid: dict[int, dict]) -> list[str]:
    """The approved year-end proxy: the population evidence row and the R3 row agree, parts add up, approval named."""
    reg = {s["id"]: s for s in inputs["sources"]["sources"]}
    rows = [r for r in inputs["population"]["rows"] if r.get("proxy_for_start")]
    r3 = [r for r in inputs["pop_r3"] if r["coverage_status"] == "approved_year_proxy"]
    out = []
    if len(r3) != 1 or len(rows) != 1:
        return [f"승인된 연말 대용치는 정확히 1행이어야 합니다(R3 {len(r3)}, 근거 파일 {len(rows)})"]
    e, p = rows[0], r3[0]
    if int(p["state_uid"]) != e["state_uid"] or p["start_population_persons"] != str(e["value"]) \
            or p["observation_date"] != e["date"]:
        out.append("부르봉: 인구 근거 행과 R3 행의 UID·값·날짜가 다릅니다")
    if sum(e.get("components") or []) != e["value"]:
        out.append("부르봉: 구성 합이 총계와 다릅니다")
    appr = reg.get(e["evidence"].get("approval") or "")
    if not appr or appr.get("kind") != "producer_decision":
        out.append("부르봉: 사용 승인 출처가 sources.json에 없습니다")
    if e["evidence"].get("source") not in reg:
        out.append("부르봉: 원문 출처가 sources.json에 없습니다")
    return out


# ------------------------------------------------------------------------------------------------ industry R2
def _evidence_ids(s: str) -> list[str]:
    return [x.strip() for x in re.split(r"[,|;]", s) if x.strip()]


def ind_r2_errors(inputs: dict, by_uid: dict[int, dict]) -> list[str]:
    ev, mf = inputs["ind_evidence"], inputs["ind_manifest"]
    out = uid_code_errors(ev, by_uid, "산업 R2 근거표") + uid_code_errors(mf, by_uid, "산업 R2 목록")
    out += _one_row_per_state(mf, by_uid, "산업 R2 목록")
    ids = Counter(r["evidence_id"] for r in ev)
    out += [f"산업 R2 근거표: evidence_id {i}가 {n}번 나옵니다" for i, n in sorted(ids.items()) if n > 1]
    by_state = defaultdict(set)
    evid = {}
    for r in ev:
        where = f"산업 R2 근거표 줄 {r['_line']}"
        if r["coverage_status"] not in IND_DOC_CLASSES + IND_INDIRECT_CLASSES:
            out.append(f"{where}: 알 수 없는 분류 {r['coverage_status']}")
        if r["zero_status"] not in IND_ZERO:
            out.append(f"{where}: 알 수 없는 zero_status {r['zero_status']}")
        if not _URL.search(r["source_url"]):
            out.append(f"{where}: 출처 URL이 없습니다")
        by_state[r["state_uid"]].add(r["evidence_id"])
        evid[r["evidence_id"]] = r
    for m in mf:
        where = f"산업 R2 목록 줄 {m['_line']}"
        listed = set(_evidence_ids(m["evidence_ids"]))
        own = by_state.get(m["state_uid"], set())
        if listed != own:
            out.append(f"{where}: evidence_ids가 근거표의 이 주 행과 다릅니다")
        if m["evidence_count"] != str(len(own)):
            out.append(f"{where}: evidence_count {m['evidence_count']} != {len(own)}")
        if own:
            p = evid.get(m["primary_evidence"])
            if p is None or m["primary_evidence"] not in own:
                out.append(f"{where}: primary_evidence {m['primary_evidence']}가 이 주의 근거가 아닙니다")
            elif p["coverage_status"] != m["coverage_status"]:
                out.append(f"{where}: 대표 분류 {m['coverage_status']}가 대표 근거의 분류와 다릅니다")
        elif m["coverage_status"] != "UNKNOWN" or m["primary_evidence"]:
            out.append(f"{where}: 근거가 없는 주는 UNKNOWN이어야 합니다")
    return out


# ------------------------------------------------------------------------------------------------ facilities R3
def fac_r3_errors(inputs: dict, by_uid: dict[int, dict], legacy: dict[str, dict[str, int]],
                  facility_keys: set[str]) -> list[str]:
    """KeyAudit arithmetic (room = max(0, 10 - legacy - candidate)), legacy class == scenario levels, R3 delta rows
    == KeyAudit r3_delta (one count, never two), per-state sums, budget scope/method, 169 legacy exceptions."""
    keys, states, delta = inputs["fac_keys"], inputs["fac_states"], inputs["fac_delta"]
    budget, legacy_ix = inputs["fac_budget"], inputs["fac_legacy"]
    out = uid_code_errors(keys, by_uid, "시설 R3 KeyAudit") + uid_code_errors(states, by_uid, "시설 R3 States")
    out += uid_code_errors(delta, by_uid, "시설 R3 Delta") + uid_code_errors(legacy_ix, by_uid, "시설 R3 예외표")
    out += _one_row_per_state(states, by_uid, "시설 R3 States")
    if out:
        return out
    pairs = Counter((int(r["state_uid"]), r["building_key"]) for r in keys)
    out += [f"시설 R3 KeyAudit: {p} 행이 {n}개" for p, n in sorted(pairs.items()) if n > 1]
    if {k for _, k in pairs} != facility_keys:
        out.append(f"시설 R3 KeyAudit 시설 키 {sorted({k for _, k in pairs})}가 1836 시나리오 키와 다릅니다")
    if len(pairs) != len(by_uid) * len(facility_keys):
        out.append(f"시설 R3 KeyAudit: 주 x 시설 키 {len(by_uid) * len(facility_keys)}쌍이 모두 있지 않습니다")
    ka = {}
    r2_sum, r3_sum = Counter(), Counter()
    for r in keys:
        where = f"시설 R3 KeyAudit 줄 {r['_line']}"
        uid, k = int(r["state_uid"]), r["building_key"]
        old = legacy.get(by_uid[uid]["state_code"], {}).get(k, 0) if by_uid[uid]["link"] == LINK_GAME else 0
        cls = "EMPTY" if old == 0 else "GT10" if old > FACILITY_CAP else "EQ10" if old == FACILITY_CAP \
            else "POSITIVE"
        if r["legacy_class"] != cls:
            out.append(f"{where}: legacy_class {r['legacy_class']}가 시나리오 단계 {old}({cls})와 다릅니다")
        r2 = _int(r["r2_candidate"], where, out)
        r3 = _int(r["r3_delta"], where, out)
        cum = _int(r["cumulative_candidate"], where, out)
        if cum != r2 + r3:
            out.append(f"{where}: cumulative {cum} != R2 {r2} + R3 {r3}")
        if _int(r["room_pre_delta"], where, out) != max(0, FACILITY_CAP - old - r2):
            out.append(f"{where}: room_pre_delta 산술이 맞지 않습니다")
        if _int(r["room_after"], where, out) != max(0, FACILITY_CAP - old - cum):
            out.append(f"{where}: room_after 산술이 맞지 않습니다")
        if r["new_breach"] != "0":
            out.append(f"{where}: new_breach가 0이 아닙니다")
        if cum and old + cum > FACILITY_CAP:
            out.append(f"{where}: 기존 {old} + 신규 {cum}가 상한 {FACILITY_CAP}을 넘습니다")
        if cum and old >= FACILITY_CAP:
            out.append(f"{where}: 기존이 이미 상한인 쌍에 신규 후보가 있습니다")
        ka[(uid, k)] = {"legacy": old, "legacy_class": cls, "r2": r2, "r3": r3, "line": r["_line"]}
        r2_sum[uid] += r2
        r3_sum[uid] += r3
    dpairs = Counter((int(r["state_uid"]), r["building_key"]) for r in delta)
    out += [f"시설 R3 Delta: {p} 행이 {n}개" for p, n in sorted(dpairs.items()) if n > 1]
    st_by = {int(r["state_uid"]): r for r in states}
    for r in delta:
        where = f"시설 R3 Delta 줄 {r['_line']}"
        a = ka.get((int(r["state_uid"]), r["building_key"]))
        if a is None:
            out.append(f"{where}: KeyAudit에 없는 쌍입니다")
            continue
        add = _int(r["add_level"], where, out, 1)
        if add != a["r3"] or _int(r["legacy_pair"], where, out) != a["legacy"] \
                or _int(r["r2_pair"], where, out) != a["r2"]:
            out.append(f"{where}: KeyAudit(legacy/R2/R3)와 다릅니다(R3 추가는 KeyAudit r3_delta에 이미 들어 있음)")
        if _int(r["result_pair"], where, out) != a["legacy"] + a["r2"] + add:
            out.append(f"{where}: result_pair 산술이 맞지 않습니다")
        if r["budget_method"] != st_by[int(r["state_uid"])]["budget_method"]:
            out.append(f"{where}: budget_method가 States와 다릅니다")
    r3_pairs = {p for p, a in ka.items() if a["r3"]}
    if r3_pairs != set(dpairs):
        out.append(f"시설 R3: R3 추가 쌍 {len(r3_pairs)}개와 Delta 행 {len(dpairs)}개가 다릅니다")
    scopes = {r["scope"]: r for r in budget}
    for r in states:
        where = f"시설 R3 States 줄 {r['_line']}"
        uid = int(r["state_uid"])
        if r["budget_method"] not in FAC_METHODS:
            out.append(f"{where}: 알 수 없는 budget_method {r['budget_method']}")
        sc = scopes.get(r["scope"])
        if sc is None or sc["method"] != r["budget_method"]:
            out.append(f"{where}: 예산 범위 {r['scope']}가 BudgetScopes에 없거나 방법이 다릅니다")
        elif r["budget_method"] in FAC_GDP_METHODS and not (sc["gdp_year"].isdigit() and sc["iso"]):
            out.append(f"{where}: GDP 방법인데 예산 범위에 국가·GDP 연도가 없습니다")
        r2a = _int(r["r2_add"] or "0", where, out)
        d = _int(r["delta"] or "0", where, out)
        if r2a != r2_sum[uid] or d != r3_sum[uid] or r["net_proposed"] != str(r2a + d):
            out.append(f"{where}: r2_add/delta/net_proposed가 KeyAudit 합과 다릅니다")
    gt10 = {p for p, a in ka.items() if a["legacy_class"] == "GT10"}
    ix = {(int(r["state_uid"]), r["building_key"]) for r in legacy_ix}
    if ix != gt10 or len(legacy_ix) != len(ix):
        out.append(f"시설 R3 예외표 {len(legacy_ix)}행이 KeyAudit 상한 초과 {len(gt10)}쌍과 다릅니다")
    if any(r["new_added"] != "0" or r["legacy_class"] != "GT10" for r in legacy_ix):
        out.append("시설 R3 예외표: 상한 초과 쌍에 신규가 더해졌습니다")
    inputs["_fac_keyaudit"] = ka
    return out


def facility_decision(legacy: int, new: int, method: str, documentary_state: bool) -> str | None:
    """Rule for a new start level (R2 candidate + R3 delta) on one state x facility key: a candidate only on a
    national-GDP basis for a state with no documentary 1836 evidence (documentary first) and only within the cap
    (existing stock included). Population/land models alone are not a documentary or GDP basis: held."""
    if new <= 0:
        return None
    if legacy + new > FACILITY_CAP:
        return "refuse_over_cap"
    if method in FAC_GDP_METHODS:
        return "hold_documentary_first" if documentary_state else "gdp_fallback_candidate"
    return "hold_no_document_or_gdp"


# ------------------------------------------------------------------------------------------------ resources R2
def _urls(ref: Any) -> set[str]:
    if isinstance(ref, list):
        ref = " ".join(str(x) for x in ref)
    return set(_URL.findall(str(ref or "")))


def resource_r2_errors(official: dict, r2: Any) -> list[str]:
    """The official deposit file against the R2 input: same rows, status, resource, parts (UID, code, share) and
    amounts; every official URL is one the input cites (the official file keeps a subset)."""
    if not isinstance(r2, dict) or not isinstance(r2.get("deposits"), list):
        return ["자원 R2 입력에 deposits 목록이 없습니다"]
    a = {d["deposit_id"]: d for d in official["deposits"]}
    b = {d.get("deposit_id"): d for d in r2["deposits"]}
    out = []
    if set(a) != set(b) or len(b) != len(r2["deposits"]):
        out.append(f"자원: 공식 파일 {sorted(a)}와 R2 입력 {sorted(b)}의 광상이 다릅니다")
    for did in sorted(set(a) & set(b)):
        for f in ("status", "resource", "parts", "amount", "amount_unit"):
            if a[did].get(f) != b[did].get(f):
                out.append(f"자원 {did}: {f}가 R2 입력과 다릅니다")
        if not _urls(a[did]["evidence"].get("ref")) <= _urls(b[did].get("evidence", {}).get("ref")):
            out.append(f"자원 {did}: 공식 파일의 출처 URL이 R2 입력에 없습니다")
    return out


# ------------------------------------------------------------------------------------------------ Belgium
def belgium_parents(inputs: dict, states: list[dict]) -> list[dict]:
    """Every base province under the Belgian pilot states, with each unit's pieces and land area on it."""
    unit_of = _unit_of_piece(inputs)
    codes = {s["code"] for s in inputs["belgium"]["states"]}
    bases = {inputs["parent"][p] for s in states if s["state_code"] in codes for p in s["piece_uids"]}
    by_base = defaultdict(lambda: defaultdict(list))
    for p, base in inputs["parent"].items():
        if base in bases and p in unit_of:
            by_base[base][unit_of[p]].append(p)
    out = []
    for base in sorted(bases):
        units = {c: {"pieces": len(ps), "land_area_km2": format(land_area(sorted(ps), inputs["areas"]), "f")}
                 for c, ps in sorted(by_base[base].items())}
        out.append({"base_uid": base, "mixed": len(units) > 1, "units": units})
    return out


def belgium_errors(inputs: dict, by_uid: dict[int, dict], parents: list[dict]) -> list[str]:
    """Pilot values are the pilot's own (not the read-only canon); no mixed parent is given whole to any region."""
    bel, scen = inputs["belgium"], inputs["belgium_scenario"]
    out = []
    mixed = {p["base_uid"] for p in parents if p["mixed"]}
    whole = {p["base_uid"] for p in parents if not p["mixed"]}
    if tuple(sorted(mixed)) != BELGIUM_MIXED_BASES:
        out.append(f"벨기에: 혼합 부모 {sorted(mixed)}가 승인된 7개 {list(BELGIUM_MIXED_BASES)}와 다릅니다")
    rp = scen.get("geography", {}).get("region_provinces", {})
    regions = {str(r["code"]): r for r in scen["regions"]}
    claimed = {b: c for c, bs in rp.items() for b in bs if b in mixed}
    for b, c in sorted(claimed.items()):
        out.append(f"벨기에 시범 시나리오: 혼합 부모 {b}를 {c}가 통째로 가집니다(금지)")
    for s in bel["states"]:
        uid, code = s.get("region_uid"), s.get("code")
        st = by_uid.get(uid)
        if st is None or st["state_code"] != code:
            out.append(f"벨기에 시범 {code}: 1836 승인 주 UID·코드가 아닙니다")
            continue
        own = {inputs["parent"][p] for p in st["piece_uids"]}
        sim = set(s.get("sim_base_uids") or [])
        if sim & mixed or not sim <= own & whole:
            out.append(f"벨기에 시범 {code}: sim_base_uids {sorted(sim)}에 혼합 부모나 남의 부모가 있습니다")
        if set(rp.get(code, [])) != sim:
            out.append(f"벨기에 시범 시나리오 {code}: region_provinces가 sim_base_uids와 다릅니다")
        if code not in regions:
            out.append(f"벨기에 시범 시나리오에 {code} 지역이 없습니다")
        pv = (s.get("population") or {}).get("value")
        if not isinstance(pv, int) or pv < 1:
            out.append(f"벨기에 시범 {code}: 인구 값이 없습니다")
    return out


# ------------------------------------------------------------------------------------------------ join
def _legacy_key(code: str) -> tuple[str, str]:
    body = code[len(CODE_PREFIX):] if code.startswith(CODE_PREFIX) else code
    owner, _, key = body.partition("_")
    return owner, key


def build_join(inputs: dict) -> dict:
    """The 1836 world-state join (dict). Raises AuditError when an input breaks its contract."""
    from game.history import resource_discovery as rd

    states = state_table(inputs)
    by_uid = {s["state_uid"]: s for s in states}
    scenario = inputs["scenario"]
    legacy = legacy_levels(scenario)
    facility_keys = {k for per in legacy.values() for k in per}
    parents = belgium_parents(inputs, states)
    errs = source_errors(inputs) + population_errors(inputs["population"], by_uid) \
        + resource_errors(inputs["resources"], by_uid) \
        + industry_errors(inputs["industry"], by_uid, legacy, facility_keys) \
        + pop_r3_errors(inputs, by_uid) + ind_r2_errors(inputs, by_uid) \
        + fac_r3_errors(inputs, by_uid, legacy, facility_keys) \
        + resource_r2_errors(inputs["resources"], inputs["res_r2"]) + belgium_errors(inputs, by_uid, parents)
    if not errs:
        errs += bourbon_errors(inputs, by_uid)
    sim_regions = {str(r["code"]): r for r in scenario["regions"]}
    game_codes = {s["state_code"] for s in states if s["link"] == LINK_GAME}
    if game_codes != set(sim_regions):
        errs.append(f"플레이 주 {len(game_codes)}개와 1836 시나리오 지역 {len(sim_regions)}개가 다릅니다")
    if errs:
        raise AuditError("; ".join(errs))

    countries = inputs["countries"]
    ppu = int(countries["people_per_unit"])
    pop_rows = defaultdict(list)
    for r in inputs["population"]["rows"]:
        pop_rows[r["state_uid"]].append(r)
    r3 = {int(r["state_uid"]): r for r in inputs["pop_r3"]}
    zev = zero_evidence_by_uid(inputs)
    changed = {int(r["state_uid"]): r["_line"] for r in inputs["pop_r3_changes"]}
    ind_rows = defaultdict(list)
    for r in inputs["industry"]["rows"]:
        ind_rows[r["state_uid"]].append(r)
    ev_rows = defaultdict(list)
    for r in inputs["ind_evidence"]:
        ev_rows[int(r["state_uid"])].append(r)
    manifest = {int(r["state_uid"]): r for r in inputs["ind_manifest"]}
    fac_states = {int(r["state_uid"]): r for r in inputs["fac_states"]}
    scopes = {r["scope"]: r for r in inputs["fac_budget"]}
    ka = inputs["_fac_keyaudit"]
    bel = {int(s["region_uid"]): s for s in inputs["belgium"]["states"]}
    bel_regions = {str(r["code"]): r for r in inputs["belgium_scenario"]["regions"]}
    dep_rows = defaultdict(list)
    for d in inputs["resources"]["deposits"]:
        qty = rd.split_amount(d.get("amount"), d["parts"])
        for p, q in zip(d["parts"], qty, strict=True):
            dep_rows[int(p["state_uid"])].append({
                "deposit_id": d["deposit_id"], "status": d["status"], "resource": d["resource"],
                "share": p["share"], "amount": q, "amount_unit": d.get("amount_unit"),
                "start_output": "producing" if d["status"] == rd.PRODUCING else "none",
                "ref": {"src": "SRC-RESOURCES", "field": f"deposits[deposit_id={d['deposit_id']}]"}})

    rows = []
    for s in states:
        code, uid = s["state_code"], s["state_uid"]
        area = land_area(s["piece_uids"], inputs["areas"])
        # ---- population: candidate (R3), recorded rows, legacy estimate, simulation, Belgian pilot - never summed
        c = r3[uid]
        bucket = _pop_bucket(c, zev.get(uid), s)
        v = c["start_population_persons"].strip()
        candidate = {
            "value": int(v) if v else None, "coverage_status": c["coverage_status"],
            "date": c["observation_date"], "confidence": c["confidence"], "decision": c["decision"],
            "value_basis": c["value_basis"], "screen_fail": c["screen_fail"] == "1",
            "historical_zero": c["historical_zero"],
            "ref": {"src": "SRC-POP-R3", "line": c["_line"], "field": "start_population_persons"}}
        if uid in changed:
            candidate["change_ref"] = {"src": "SRC-POP-R3-CHANGES", "line": changed[uid]}
        if bucket == "evidenced_zero":
            if ZERO_EVIDENCE_SRC not in inputs["revisions"]:
                raise AuditError(f"{code}: 0 증거 파일 판본({ZERO_EVIDENCE_SRC})이 기록되지 않았습니다")
            candidate["zero_evidence_ref"] = {"src": ZERO_EVIDENCE_SRC,
                                              "field": f"rows[row_id={zev[uid]['row_id']}]"}
        recorded = [r for r in pop_rows.get(uid, []) if r["kind"] == "recorded"]
        partial = [r for r in pop_rows.get(uid, []) if r["kind"] != "recorded"]
        rec = None
        if recorded:
            r = recorded[0]
            rec = {"value": r["value"], "date": r["date"], "proxy_for_start": bool(r.get("proxy_for_start")),
                   "components": r.get("components"), "scope_constraint": r.get("scope_constraint"),
                   "ref": {"src": "SRC-POP-EVIDENCE", "field": f"rows[row_id={r['row_id']}]"},
                   "evidence_source": r["evidence"]["source"], "approval": r["evidence"].get("approval")}
        legacy_pop = sim_pop = None
        if s["link"] == LINK_GAME:
            owner, key = _legacy_key(code)
            region = sim_regions[code]
            pk = countries["countries"].get(region["owner_country"], {}).get("population_k", {})
            if owner == region["owner_country"] and key in pk:
                legacy_pop = {"value": int(pk[key]) * 1000, "date": LEGACY_POP_DATE,
                              "estimator": "SRC-COUNTRIES note (working estimate, TODO(balance)); no per-row citation",
                              "ref": {"src": "SRC-COUNTRIES", "field": f"countries.{owner}.population_k.{key}"}}
            units = sum(int(p["size"]) for p in region.get("pops", []))
            sim_pop = {"people": units * ppu, "units": units, "date": SIM_DATE,
                       "ref": {"src": "SRC-SCENARIO", "field": f"regions[code={code}].pops[*].size"}}
        pilot = None
        if uid in bel:
            b = bel[uid]
            breg = bel_regions[code]
            units = sum(int(p["size"]) for p in breg.get("pops", []))
            pilot = {"value": b["population"]["value"], "date": b["population"]["date"],
                     "status": b["population"]["status"],
                     "ref": {"src": "SRC-BELGIUM-PILOT", "field": f"states[region_uid={uid}].population"},
                     "sim_people": units * ppu, "sim_units": units,
                     "sim_ref": {"src": "SRC-BELGIUM-SCENARIO", "field": f"regions[code={code}].pops[*].size"},
                     "sim_base_uids": list(b["sim_base_uids"]), "activation": "opt_in_pilot_off_by_default",
                     "equals_candidate": candidate["value"] == b["population"]["value"]}
        population = {
            "status": bucket, "candidate": candidate, "recorded": rec,
            "partial": [{"kind": r["kind"], "value": r["value"], "date": r["date"], "scope": r["scope"],
                         "estimator": r["estimator"],
                         "ref": {"src": "SRC-POP-EVIDENCE", "field": f"rows[row_id={r['row_id']}]"}} for r in partial],
            "legacy_estimate": legacy_pop, "sim_activation": sim_pop, "belgium_pilot": pilot}
        if rec and legacy_pop:
            population["recorded_minus_legacy"] = rec["value"] - legacy_pop["value"]
        # ---- resources
        deps = sorted(dep_rows.get(uid, []), key=lambda d: d["deposit_id"])
        # ---- industry evidence (R2), accepted rows (none), facility candidates (R3)
        evs = sorted(ev_rows.get(uid, []), key=lambda r: r["evidence_id"])
        doc_state = any(r["coverage_status"] in IND_DOC_CLASSES for r in evs)
        ev_status = "documentary_1836" if doc_state else "indirect_only" if evs else "unknown_hold"
        m = manifest[uid]
        lv = legacy.get(code) if s["link"] == LINK_GAME else None
        docs = sorted((r for r in ind_rows.get(uid, []) if r["kind"] == "documentary"), key=lambda r: r["facility"])
        fbs = sorted((r for r in ind_rows.get(uid, []) if r["kind"] == "gdp_fallback"), key=lambda r: r["facility"])
        fs = fac_states[uid]
        sc = scopes[fs["scope"]]
        fac_keys = []
        for k in sorted(facility_keys):
            a = ka[(uid, k)]
            new = a["r2"] + a["r3"]
            if not (a["legacy"] or new):
                continue
            fac_keys.append({"key": k, "legacy": a["legacy"], "legacy_class": a["legacy_class"],
                             "r2": a["r2"], "r3": a["r3"], "new": new,
                             "decision": facility_decision(a["legacy"], new, fs["budget_method"], doc_state),
                             "legacy_over_cap_flag": a["legacy"] > FACILITY_CAP,
                             "ref": {"src": "SRC-FAC-R3-KEYAUDIT", "line": a["line"]}})
        industry = {
            "status": ev_status,
            "evidence": [{"id": r["evidence_id"], "class": r["coverage_status"], "date": r["observation_date"],
                          "confidence": r["confidence"], "access": r["source_access"],
                          "scope": r["crosswalk_scope"], "zero_status": r["zero_status"],
                          "ref": {"src": "SRC-IND-R2-EVIDENCE", "line": r["_line"]}} for r in evs],
            "primary": {"class": m["coverage_status"], "evidence_id": m["primary_evidence"] or None,
                        "ref": {"src": "SRC-IND-R2-MANIFEST", "line": m["_line"]}},
            "specific_zero": [r["evidence_id"] for r in evs if r["zero_status"] == IND_SPECIFIC_ZERO],
            "documentary": [{"facility": r["facility"], "start_levels": r["start_levels"], "date": r["date"],
                             "ref": {"src": "SRC-IND-EVIDENCE", "field": f"rows[row_id={r['row_id']}]"}} for r in docs],
            "gdp_fallback": [{"facility": r["facility"], "start_levels": r["start_levels"], "date": r["date"],
                              "ref": {"src": "SRC-IND-EVIDENCE", "field": f"rows[row_id={r['row_id']}]"}} for r in fbs],
            "legacy_sim_levels": lv,
            "legacy_over_cap": sorted(k for k, v in (lv or {}).items() if v > FACILITY_CAP),
            "legacy_ref": ({"src": "SRC-SCENARIO", "field": f"regions[code={code}].buildings[*].level"}
                           if lv else None),
            "facilities": {"method": fs["budget_method"], "scope": fs["scope"],
                           "gdp_year": int(sc["gdp_year"]) if sc["gdp_year"].isdigit() else None,
                           "ref": {"src": "SRC-FAC-R3-STATES", "line": fs["_line"]},
                           "keys": fac_keys}}
        rows.append({"state_uid": uid, "state_code": code, "team": s["team"], "name_ko": s["name_ko"],
                     "entity_key": s["entity_key"], "link": s["link"], "pieces": len(s["piece_uids"]),
                     "land_area_km2": format(area, "f"),
                     "binding_ref": {"src": f"SRC-BIND-{s['team']}", "field": f"states[region_uid={uid}]"},
                     "population": population,
                     "resources": {"status": "listed" if deps else "unknown", "deposits": deps,
                                   "activation": "opt_in_pilot_off_by_default" if deps else None},
                     "industry": industry})

    join = {"schema": JOIN_SCHEMA, "year": YEAR,
            "note": "Generated by tools/m46_world_data_audit.py --write. Do not edit by hand. Audit only: the game "
                    "does not read this file (no activation). Keyed by the permanent 1836 state UID; null = unknown, "
                    "never 0. candidate / recorded / partial / legacy_estimate / sim_activation / belgium_pilot are "
                    "separate and never summed. Facility decisions are candidates for review, not start levels.",
            "source_revisions": dict(sorted(inputs["revisions"].items())),
            "baseline": _baseline(rows),
            "overlaps": _overlap_summary(inputs, rows),
            "belgium_parents": parents,
            "facility_totals": facility_totals(rows),
            "coverage_by_team": coverage(rows),
            "source_quality": source_quality(inputs, rows),
            "rows": rows}
    join["join_sha256"] = canonical_sha({k: v for k, v in join.items() if k != "join_sha256"})
    return join


def _baseline(rows: list[dict]) -> dict:
    n = Counter(r["link"] for r in rows)
    return {"states": len(rows), "play_states": n[LINK_GAME], "readonly_states": n[LINK_READONLY],
            "note": "178 play states are the simulated part of the 1,295-state 1836 world, not the whole world"}


def _overlap_summary(inputs: dict, rows: list[dict]) -> dict:
    o = overlaps(inputs)
    multi_dep = sorted(r["state_code"] for r in rows if len(r["resources"]["deposits"]) > 1)
    multi_part = sorted(d["deposit_id"] for d in inputs["resources"]["deposits"] if len(d["parts"]) > 1)
    both = sorted(r["state_code"] for r in rows if r["population"]["recorded"] and r["population"]["partial"])
    rec_and_cand = sorted(r["state_code"] for r in rows
                          if r["population"]["recorded"] and r["population"]["candidate"]["value"] is not None)
    return {"duplicate_uids": o["duplicate_uids"], "duplicate_codes": o["duplicate_codes"],
            "pieces_total": o["pieces_total"],
            "pieces_in_more_than_one_unit": len(o["pieces_in_more_than_one_unit"]),
            "pieces_without_land_area": len(o["pieces_without_land_area"]),
            "states_with_more_than_one_deposit": multi_dep,
            "deposits_split_over_states": multi_part,
            "states_with_recorded_and_partial_population": both,
            "states_with_recorded_row_and_r3_candidate": rec_and_cand,
            "belgium_pilot_and_r3_candidate": sorted(r["state_code"] for r in rows if r["population"]["belgium_pilot"]),
            "r3_delta_rows_inside_keyaudit": len(inputs["fac_delta"]),
            "legacy_over_cap_pairs": sum(len(r["industry"]["legacy_over_cap"]) for r in rows)}


def facility_totals(rows: list[dict]) -> dict:
    """Levels and pairs by decision; R2 + R3 counted once (KeyAudit), legacy over-cap pairs flagged, not reduced."""
    pairs, levels = Counter(), Counter()
    r2 = r3 = 0
    over = over_levels = 0
    for r in rows:
        for k in r["industry"]["facilities"]["keys"]:
            r2 += k["r2"]
            r3 += k["r3"]
            if k["decision"]:
                pairs[k["decision"]] += 1
                levels[k["decision"]] += k["new"]
            if k["legacy_over_cap_flag"]:
                over += 1
                over_levels += k["legacy"]
    return {"r2_levels": r2, "r3_levels": r3, "new_levels": r2 + r3,
            "pairs_by_decision": {d: pairs[d] for d in FAC_DECISIONS},
            "levels_by_decision": {d: levels[d] for d in FAC_DECISIONS},
            "legacy_over_cap_pairs": over, "legacy_over_cap_levels_kept": over_levels,
            "documentary_facility_levels": 0,
            "note": "No supplied table gives a facility level from a document: documentary_facility_levels is 0. "
                    "The R2 FacilityLedger named by KeyAudit r2_lookup was not supplied; R2 candidates are taken "
                    "from KeyAudit r2_candidate."}


def coverage(rows: list[dict]) -> dict:
    """Per team: joined / held / unknown counts per domain (states, not summed values)."""
    out = {}
    for team in TEAMS + ("ALL",):
        rs = [r for r in rows if team == "ALL" or r["team"] == team]
        dep_status = Counter()
        for r in rs:
            for st in {d["status"] for d in r["resources"]["deposits"]}:
                dep_status[st] += 1
        pop = Counter(r["population"]["status"] for r in rs)
        ind = Counter(r["industry"]["status"] for r in rs)
        fac = Counter()
        for r in rs:
            ds = {k["decision"] for k in r["industry"]["facilities"]["keys"] if k["decision"]}
            for d in ds:
                fac[d] += 1
        out[team] = {
            "states": len(rs), "play": sum(r["link"] == LINK_GAME for r in rs),
            "readonly": sum(r["link"] == LINK_READONLY for r in rs),
            **{f"pop_{b}": pop[b] for b in POP_BUCKETS},
            "pop_joined_value": sum(r["population"]["candidate"]["value"] is not None for r in rs),
            "pop_recorded_row": sum(r["population"]["recorded"] is not None for r in rs),
            "pop_legacy_estimate_1830s_1840s": sum(r["population"]["legacy_estimate"] is not None for r in rs),
            "pop_sim_activation": sum(r["population"]["sim_activation"] is not None for r in rs),
            "pop_belgium_pilot": sum(r["population"]["belgium_pilot"] is not None for r in rs),
            "res_producing": dep_status["producing"], "res_known_undeveloped": dep_status["known_undeveloped"],
            "res_hidden_post_start": dep_status["hidden_post_start"],
            "res_unknown": sum(r["resources"]["status"] == "unknown" for r in rs),
            "ind_documentary_1836": ind["documentary_1836"], "ind_indirect_only": ind["indirect_only"],
            "ind_unknown_hold": ind["unknown_hold"],
            "ind_evidence_rows": sum(len(r["industry"]["evidence"]) for r in rs),
            "ind_specific_zero_rows": sum(len(r["industry"]["specific_zero"]) for r in rs),
            "ind_accepted_documentary": sum(bool(r["industry"]["documentary"]) for r in rs),
            "ind_accepted_gdp_fallback": sum(bool(r["industry"]["gdp_fallback"]) for r in rs),
            "ind_legacy_over_cap_pairs": sum(len(r["industry"]["legacy_over_cap"]) for r in rs),
            **{f"fac_states_{d}": fac[d] for d in FAC_DECISIONS},
            "fac_states_no_new": sum(not any(k["decision"] for k in r["industry"]["facilities"]["keys"]) for r in rs)}
    return out


def _counts(c: Counter) -> dict:
    return {str(k): v for k, v in sorted(c.items(), key=lambda kv: (-kv[1], str(kv[0])))}


def source_quality(inputs: dict, rows: list[dict]) -> dict:
    """Row-level source quality: what kind of evidence each joined row rests on (counts of rows, not values)."""
    pop = Counter((r["population"]["status"], r["population"]["candidate"]["confidence"]) for r in rows)
    ev = inputs["ind_evidence"]
    return {
        "population_by_class_and_confidence": _counts(Counter(f"{a}|{b}" for a, b in pop.elements())),
        "population_screen_fail": sum(r["population"]["candidate"]["screen_fail"] for r in rows),
        "population_value_basis": _counts(Counter(r["value_basis"] for r in inputs["pop_r3"])),
        "industry_rows_by_class": _counts(Counter(r["coverage_status"] for r in ev)),
        "industry_rows_by_confidence": _counts(Counter(r["confidence"] for r in ev)),
        "industry_rows_by_access": _counts(Counter(r["source_access"] for r in ev)),
        "industry_rows_by_scope": _counts(Counter(r["crosswalk_scope"] for r in ev)),
        "industry_rows_by_zero_status": _counts(Counter(r["zero_status"] for r in ev)),
        "industry_rows_by_coord_check": _counts(Counter(r["coord_check"] or "not_checked" for r in ev)),
        "facility_states_by_method": _counts(Counter(r["industry"]["facilities"]["method"] for r in rows)),
        "resource_rows_by_status": _counts(Counter(d["status"] for d in inputs["resources"]["deposits"])),
        "resource_official_urls_in_r2_input": sum(
            1 for d in inputs["resources"]["deposits"] for _ in _urls(d["evidence"].get("ref")))}


# ------------------------------------------------------------------------------------------------ file form
def dumps_join(join: dict) -> str:
    """The join as text: header keys sorted, then one state row per line (diff-friendly, deterministic)."""
    head = {k: v for k, v in join.items() if k != "rows"}
    lines = ["{"]
    for k in sorted(head):
        lines.append(f"  {json.dumps(k)}: {json.dumps(head[k], sort_keys=True, ensure_ascii=False)},")
    lines.append('  "rows": [')
    body = [f"    {json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(',', ':'))}" for r in join["rows"]]
    lines.append(",\n".join(body))
    lines.append("  ]")
    lines.append("}")
    return "\n".join(lines) + "\n"


def check(root: Path = ROOT) -> list[str]:
    """Problems with the committed join (empty = it is exactly the join the current inputs build)."""
    try:
        built = build_join(load_inputs(root))
    except AuditError as exc:
        return [str(exc)]
    try:
        committed = json.loads((root / JOIN_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"{JOIN_PATH}: 읽을 수 없습니다({exc})"]
    out = []
    if committed.get("source_revisions") != built["source_revisions"]:
        changed = sorted(k for k in set(committed.get("source_revisions", {})) | set(built["source_revisions"])
                         if committed.get("source_revisions", {}).get(k) != built["source_revisions"].get(k))
        out.append(f"입력 판본이 결합 파일과 다릅니다(다시 만들어야 함): {changed}")
    if committed.get("join_sha256") != canonical_sha({k: v for k, v in committed.items() if k != "join_sha256"}):
        out.append("결합 파일의 join_sha256가 내용과 맞지 않습니다(손으로 고쳐짐)")
    if committed != built:
        out.append("커밋된 결합 파일이 지금 입력으로 다시 만든 결과와 다릅니다")
    return out


def _table(cov: dict, cols: list[tuple[str, str]]) -> list[str]:
    lines = ["| 지역 | " + " | ".join(c[1] for c in cols) + " |", "|---|" + "---:|" * len(cols)]
    for team in TEAMS + ("ALL",):
        lines.append(f"| {team} | " + " | ".join(str(cov[team][c[0]]) for c in cols) + " |")
    return lines


def report(join: dict) -> str:
    """Markdown tables for the audit report."""
    cov = join["coverage_by_team"]
    pop_cols = [("states", "주"), ("pop_joined_value", "수치 결합"), ("pop_record_start_date", "1836-01-01 기록"),
                ("pop_record_1836_year", "1836년 기록"), ("pop_approved_year_end_proxy", "승인 연말 대용"),
                ("pop_off_date_record_proxy", "다른 날짜 기록"), ("pop_partial_estimate", "부분 추정"),
                ("pop_grid_estimate", "격자 추정"), ("pop_evidenced_zero", "근거 있는 0"),
                ("pop_hold_unknown", "보류·미상"), ("pop_sim_activation", "시나리오 활성"),
                ("pop_belgium_pilot", "벨기에 시범")]
    ind_cols = [("ind_evidence_rows", "근거 행"), ("ind_documentary_1836", "1836 문헌 주"),
                ("ind_indirect_only", "간접만 주"), ("ind_unknown_hold", "미상·보류 주"),
                ("ind_specific_zero_rows", "특정 0 행"), ("fac_states_gdp_fallback_candidate", "시설 GDP 후보 주"),
                ("fac_states_hold_documentary_first", "시설 문헌 우선 보류 주"),
                ("fac_states_hold_no_document_or_gdp", "시설 근거 없음 보류 주"),
                ("fac_states_refuse_over_cap", "시설 상한 거부 주"), ("ind_legacy_over_cap_pairs", "기존 상한초과 쌍")]
    res_cols = [("res_producing", "생산 중"), ("res_known_undeveloped", "알려짐·미개발"),
                ("res_hidden_post_start", "시작 후 발견"), ("res_unknown", "미상")]
    o, f = join["overlaps"], join["facility_totals"]
    lines = ["### 인구 (주 수)", *_table(cov, pop_cols), "", "### 산업·시설 (주 수, 근거 행 수)",
             *_table(cov, ind_cols), "", "### 자원 (주 수)", *_table(cov, res_cols), "",
             f"- 기준: 1836 주 {join['baseline']['states']}개 = 플레이 {join['baseline']['play_states']} + "
             f"읽기 전용 {join['baseline']['readonly_states']}",
             f"- 중복 UID {len(o['duplicate_uids'])}, 중복 코드 {len(o['duplicate_codes'])}, "
             f"두 단위에 걸친 조각 {o['pieces_in_more_than_one_unit']} / {o['pieces_total']}, "
             f"면적 없는 조각 {o['pieces_without_land_area']}",
             f"- 시설 신규 단계: R2 {f['r2_levels']} + R3 {f['r3_levels']} = {f['new_levels']} "
             f"(R3 Delta {o['r3_delta_rows_inside_keyaudit']}행은 KeyAudit 안에 이미 포함, 한 번만 셈)",
             f"- 결정별 쌍/단계: " + ", ".join(f"{d} {f['pairs_by_decision'][d]}/{f['levels_by_decision'][d]}"
                                             for d in FAC_DECISIONS),
             f"- 기존 상한초과 {f['legacy_over_cap_pairs']}쌍(단계 {f['legacy_over_cap_levels_kept']}) 그대로 유지·표시",
             f"- 벨기에 혼합 부모: {[p['base_uid'] for p in join['belgium_parents'] if p['mixed']]}",
             f"- join_sha256: `{join['join_sha256']}`"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--write", action="store_true", help="rebuild the join file from the current inputs")
    g.add_argument("--report", action="store_true", help="print the coverage tables (markdown)")
    args = ap.parse_args(argv)
    if args.write:
        join = build_join(load_inputs(ROOT))
        (ROOT / JOIN_PATH).write_text(dumps_join(join), encoding="utf-8", newline="\n")
        print(f"wrote {JOIN_PATH} ({len(join['rows'])} states) join_sha256={join['join_sha256']}")
        return 0
    if args.report:
        print(report(build_join(load_inputs(ROOT))))
        return 0
    problems = check(ROOT)
    for p in problems:
        print(f"오류: {p}")
    if not problems:
        j = json.loads((ROOT / JOIN_PATH).read_text(encoding="utf-8"))
        print(f"OK: {len(j['rows'])} states, join_sha256={j['join_sha256']}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
