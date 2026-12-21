"""ETS-M46-WORLD-DATA-AUDIT-R1: one reproducible 1836 world-state join of population, resources and industry.

Standalone data checker: the game never reads anything here (no activation). It joins, keyed by the permanent 1836
state UID of the authoritative bindings (1,295 states: 178 play + 1,117 read-only; status areas are not states):

* population: recorded evidence rows (data/history/1836/world_audit/population_evidence_1836.json), the legacy
  working estimates of data/history/1836/countries.json (play states only, no per-row citation) and the simulation
  activation (scenario population units x people_per_unit), each kept apart; no evidence = null, never 0;
* resources: the 12 sourced deposit rows (data/history/1836/resource_deposits.json) by status (producing / known
  undeveloped / hidden after the start); a state without a row is unknown;
* industry: documentary / national-GDP-fallback rows (data/history/1836/world_audit/industry_evidence_1836.json:
  none were available) beside the legacy scenario building levels, legacy over-cap (> 10 per facility type) flagged
  and kept.

Each field names its source (data/history/1836/world_audit/sources.json) and the field/row inside it; the join
records the revision of every input, so a changed input makes ``--check`` fail until the join is rebuilt.

    python tools/m46_world_data_audit.py            # check: inputs sound, committed join == rebuilt join
    python tools/m46_world_data_audit.py --write    # rebuild data/history/1836/world_audit/world_state_join_1836.json
    python tools/m46_world_data_audit.py --report   # coverage tables (markdown) for the report
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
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
JOIN_PATH = AUDIT_DIR / "world_state_join_1836.json"
SOURCES_PATH = AUDIT_DIR / "sources.json"
JOIN_SCHEMA = "ets.m46.world_state_join.v1"
POP_SCHEMA = "ets.m46.world_population_evidence.v1"
IND_SCHEMA = "ets.m46.world_industry_evidence.v1"
SOURCES_SCHEMA = "ets.m46.world_audit_sources.v1"
YEAR = 1836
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


def load_inputs(root: Path = ROOT) -> dict:
    """Every input of the join, with the revision of each source (sources.json). Raises AuditError when a binding
    is not the approved one or the world layer is not the one the bindings name."""
    from game.geo import state_bindings as sb

    sources = _read_json(root, SOURCES_PATH)
    if not isinstance(sources, dict) or sources.get("schema") != SOURCES_SCHEMA:
        raise AuditError(f"{SOURCES_PATH}: schema가 {SOURCES_SCHEMA}가 아닙니다")
    reg = {s["id"]: s for s in sources.get("sources", [])}
    manifest = _read_json(root, "data/review/sb05_bindings_manifest.json")
    approved = (manifest.get("years") or {}).get(str(YEAR)) or {}
    inputs: dict = {"sources": sources, "bindings": {}, "revisions": {}}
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
    raw = (root / geo_src["path"]).read_bytes()
    geo_sha = hashlib.sha256(raw).hexdigest()
    if not world_ref or geo_sha != world_ref.get("geo_json_sha256"):
        raise AuditError(f"{geo_src['path']}: 주 편성이 가리키는 1836 세계 층이 아닙니다(바이트 해시)")
    geo = json.loads(raw)
    inputs["areas"] = {int(p["uid"]): Decimal(repr(float(p["area_km2"]))) for p in geo["provinces"]
                       if p.get("kind") == "land"}
    inputs["revisions"][geo_src["id"]] = geo_sha
    for sid, key in (("SRC-COUNTRIES", "countries"), ("SRC-SCENARIO", "scenario"), ("SRC-RESOURCES", "resources"),
                     ("SRC-POP-EVIDENCE", "population"), ("SRC-IND-EVIDENCE", "industry")):
        obj = _read_json(root, reg[sid]["path"])
        inputs[key] = obj
        inputs["revisions"][sid] = canonical_sha(obj)
    for sid, s in reg.items():
        if s.get("revision_kind") == "message":
            inputs["revisions"][sid] = s["revision"]
    return inputs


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
    """Contract of the population evidence file (empty = sound)."""
    if not isinstance(raw, dict) or raw.get("schema") != POP_SCHEMA or raw.get("year") != YEAR \
            or not isinstance(raw.get("rows"), list):
        return [f"인구 근거 파일 규격이 다릅니다(schema {POP_SCHEMA}, year {YEAR}, rows 목록)"]
    out, ids, seen = [], set(), set()
    allowed = {"row_id", "state_uid", "state_code", "kind", "value", "unit", "date", "scope", "estimator", "evidence"}
    for n, r in enumerate(raw["rows"]):
        where = f"인구 행 {r.get('row_id', n) if isinstance(r, dict) else n}"
        if not isinstance(r, dict) or set(r) != allowed:
            out.append(f"{where}: 항목이 규격과 다릅니다({sorted(allowed)})")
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
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            out.append(f"{where}: value는 1 이상의 정수여야 합니다(모르면 행을 두지 않음: 0이나 null 금지)")
        if r["unit"] != "persons":
            out.append(f"{where}: unit은 persons여야 합니다")
        if not isinstance(r["date"], str) or not r["date"].strip():
            out.append(f"{where}: date(기준 연도 표시)가 없습니다")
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
    """Contract of the industry evidence file (empty = sound): documentary first, national-GDP fallback only for a
    state with no documentary row, 1..10 start levels per facility type existing stock included, one row per state
    and facility type (never stacked twice), no new row on a legacy over-cap pair (kept as it is, flagged)."""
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
    return out + [f"출처 {m}가 sources.json에 없습니다" for m in missing]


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
    errs = source_errors(inputs) + population_errors(inputs["population"], by_uid) \
        + resource_errors(inputs["resources"], by_uid)
    scenario = inputs["scenario"]
    legacy = legacy_levels(scenario)
    facility_keys = {k for per in legacy.values() for k in per}
    errs += industry_errors(inputs["industry"], by_uid, legacy, facility_keys)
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
    ind_rows = defaultdict(list)
    for r in inputs["industry"]["rows"]:
        ind_rows[r["state_uid"]].append(r)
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
        # population
        recorded = [r for r in pop_rows.get(uid, []) if r["kind"] == "recorded"]
        partial = [r for r in pop_rows.get(uid, []) if r["kind"] != "recorded"]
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
        rec = None
        if recorded:
            r = recorded[0]
            rec = {"value": r["value"], "date": r["date"], "ref": {"src": "SRC-POP-EVIDENCE",
                                                                    "field": f"rows[row_id={r['row_id']}]"},
                   "evidence_source": r["evidence"]["source"]}
        pop_status = ("recorded" if rec else "partial_or_estimate" if partial
                      else "legacy_estimate_only" if legacy_pop else "unknown")
        population = {
            "status": pop_status, "recorded": rec,
            "partial": [{"kind": r["kind"], "value": r["value"], "date": r["date"], "scope": r["scope"],
                         "estimator": r["estimator"],
                         "ref": {"src": "SRC-POP-EVIDENCE", "field": f"rows[row_id={r['row_id']}]"}} for r in partial],
            "legacy_estimate": legacy_pop, "sim_activation": sim_pop}
        if rec and legacy_pop:
            population["recorded_minus_legacy"] = rec["value"] - legacy_pop["value"]
        # resources
        deps = sorted(dep_rows.get(uid, []), key=lambda d: d["deposit_id"])
        res_status = "listed" if deps else "unknown"
        # industry
        lv = legacy.get(code) if s["link"] == LINK_GAME else None
        docs = sorted((r for r in ind_rows.get(uid, []) if r["kind"] == "documentary"), key=lambda r: r["facility"])
        fbs = sorted((r for r in ind_rows.get(uid, []) if r["kind"] == "gdp_fallback"), key=lambda r: r["facility"])
        ind_status = ("documented" if docs else "gdp_fallback" if fbs else "legacy_sim_only" if lv else "unknown")
        industry = {
            "status": ind_status,
            "documentary": [{"facility": r["facility"], "start_levels": r["start_levels"], "date": r["date"],
                             "ref": {"src": "SRC-IND-EVIDENCE", "field": f"rows[row_id={r['row_id']}]"}} for r in docs],
            "gdp_fallback": [{"facility": r["facility"], "start_levels": r["start_levels"], "date": r["date"],
                              "ref": {"src": "SRC-IND-EVIDENCE", "field": f"rows[row_id={r['row_id']}]"}} for r in fbs],
            "legacy_sim_levels": lv,
            "legacy_over_cap": sorted(k for k, v in (lv or {}).items() if v > FACILITY_CAP),
            "legacy_ref": ({"src": "SRC-SCENARIO", "field": f"regions[code={code}].buildings[*].level"}
                           if lv else None)}
        rows.append({"state_uid": uid, "state_code": code, "team": s["team"], "name_ko": s["name_ko"],
                     "entity_key": s["entity_key"], "link": s["link"], "pieces": len(s["piece_uids"]),
                     "land_area_km2": format(area, "f"),
                     "binding_ref": {"src": f"SRC-BIND-{s['team']}", "field": f"states[region_uid={uid}]"},
                     "population": population,
                     "resources": {"status": res_status, "deposits": deps,
                                   "activation": "opt_in_pilot_off_by_default" if deps else None},
                     "industry": industry})

    join = {"schema": JOIN_SCHEMA, "year": YEAR,
            "note": "Generated by tools/m46_world_data_audit.py --write. Do not edit by hand. Audit only: the game "
                    "does not read this file (no activation). Keyed by the permanent 1836 state UID; null = unknown, "
                    "never 0. recorded / partial / legacy_estimate / sim_activation are separate and never summed.",
            "source_revisions": dict(sorted(inputs["revisions"].items())),
            "baseline": _baseline(rows),
            "overlaps": _overlap_summary(inputs, rows),
            "coverage_by_team": coverage(rows),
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
    return {"duplicate_uids": o["duplicate_uids"], "duplicate_codes": o["duplicate_codes"],
            "pieces_total": o["pieces_total"],
            "pieces_in_more_than_one_unit": len(o["pieces_in_more_than_one_unit"]),
            "pieces_without_land_area": len(o["pieces_without_land_area"]),
            "states_with_more_than_one_deposit": multi_dep,
            "deposits_split_over_states": multi_part,
            "states_with_recorded_and_partial_population": both,
            "legacy_over_cap_pairs": sum(len(r["industry"]["legacy_over_cap"]) for r in rows)}


def coverage(rows: list[dict]) -> dict:
    """Per team: how many states have each kind of value (dated), and how many stay unknown."""
    out = {}
    for team in TEAMS + ("ALL",):
        rs = [r for r in rows if team == "ALL" or r["team"] == team]
        dep_status = Counter()
        for r in rs:
            for st in {d["status"] for d in r["resources"]["deposits"]}:
                dep_status[st] += 1
        out[team] = {
            "states": len(rs), "play": sum(r["link"] == LINK_GAME for r in rs),
            "readonly": sum(r["link"] == LINK_READONLY for r in rs),
            "pop_recorded_1836": sum(r["population"]["recorded"] is not None for r in rs),
            "pop_partial_or_estimate": sum(bool(r["population"]["partial"]) for r in rs),
            "pop_legacy_estimate_1830s_1840s": sum(r["population"]["legacy_estimate"] is not None for r in rs),
            "pop_sim_activation": sum(r["population"]["sim_activation"] is not None for r in rs),
            "pop_unknown": sum(r["population"]["status"] == "unknown" for r in rs),
            "res_producing": dep_status["producing"], "res_known_undeveloped": dep_status["known_undeveloped"],
            "res_hidden_post_start": dep_status["hidden_post_start"],
            "res_unknown": sum(r["resources"]["status"] == "unknown" for r in rs),
            "ind_documented": sum(r["industry"]["status"] == "documented" for r in rs),
            "ind_gdp_fallback": sum(bool(r["industry"]["gdp_fallback"]) for r in rs),
            "ind_legacy_sim_only": sum(r["industry"]["status"] == "legacy_sim_only" for r in rs),
            "ind_unknown": sum(r["industry"]["status"] == "unknown" for r in rs),
            "ind_legacy_over_cap_pairs": sum(len(r["industry"]["legacy_over_cap"]) for r in rs)}
    return out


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


def report(join: dict) -> str:
    """Markdown tables for the audit report."""
    cols = [("states", "주"), ("play", "플레이"), ("readonly", "읽기 전용"),
            ("pop_recorded_1836", "인구 기록(1836)"), ("pop_legacy_estimate_1830s_1840s", "인구 기존 추정(1830~40년대)"),
            ("pop_unknown", "인구 미상"), ("res_producing", "자원 생산 중"), ("res_known_undeveloped", "자원 알려짐·미개발"),
            ("res_hidden_post_start", "자원 시작 후 발견"), ("res_unknown", "자원 미상"),
            ("ind_documented", "산업 문헌"), ("ind_gdp_fallback", "산업 GDP 대체"),
            ("ind_legacy_sim_only", "산업 기존 시나리오만"), ("ind_unknown", "산업 미상"),
            ("ind_legacy_over_cap_pairs", "상한 초과 기존 쌍")]
    cov = join["coverage_by_team"]
    lines = ["| 지역 | " + " | ".join(c[1] for c in cols) + " |", "|---|" + "---:|" * len(cols)]
    for team in TEAMS + ("ALL",):
        lines.append(f"| {team} | " + " | ".join(str(cov[team][c[0]]) for c in cols) + " |")
    o = join["overlaps"]
    lines += ["", f"- 기준: 1836 주 {join['baseline']['states']}개 = 플레이 {join['baseline']['play_states']} + "
                  f"읽기 전용 {join['baseline']['readonly_states']}",
              f"- 중복 UID {len(o['duplicate_uids'])}, 중복 코드 {len(o['duplicate_codes'])}, "
              f"두 단위에 걸친 조각 {o['pieces_in_more_than_one_unit']} / {o['pieces_total']}, "
              f"면적 없는 조각 {o['pieces_without_land_area']}",
              f"- 광상이 둘 이상인 주: {o['states_with_more_than_one_deposit'] or '없음'}; "
              f"여러 주로 나뉜 광상: {o['deposits_split_over_states'] or '없음'}",
              f"- 기록과 부분 인구가 함께 있는 주: {o['states_with_recorded_and_partial_population'] or '없음'}",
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
