"""ETS-M46-FINAL (closeout R1): the 1836 initial-data connection candidate for M4-6 (population, resources, industry).

Nothing the game reads by default changes: data/scenario_1836.json, data/history/1836/resource_deposits.json, every
game / build file, the 1957 / 2035 / M1 scenarios and the Belgium pilot stay byte for byte main's. The candidate is
a set of review files under review/m46_1836_closeout_r1/ (never bundled, never listed by the start dialog) that the
real loader reads like the stock files:

* population (evidence/population.json): only the three verified states, 108,540 / 374,100 / 73,700 people
  (Bourbon, Upper Canada, Newfoundland; the existing generator rounding), split over their existing 37 cohorts
  by the largest remainder (ids, culture, cash, jobs, stocks, owners, treasury untouched; nothing rebalanced).
  Equal byte for byte to the reviewed population candidate R1 (generator_tie, d17abc3).
* resources (evidence/resources.json): the official 12 rows of PR #19 unchanged plus two rows known at the start
  and undeveloped (South Cape coal in Van Diemen's Land, Goodna-Ipswich coal in Moreton Bay), amount unknown (null),
  location checked on the 1836 UID grid. Read through the existing opt-in (``ETS_M46_RESOURCE_DISCOVERY=1``,
  ``ETS_M46_RESOURCE_DATA=<file>``), which stays OFF by default.
* industry (evidence/industry.json): no facility is created, removed or resized; the named cases are recorded as
  no_facility / candidate_record_only / hold, and the existing 169 over-cap pairs (5,056 levels) are kept.
* state_dispositions_1836.json: one row per approved 1836 state (1,295 = 178 play + 1,117 read-only) with what was
  done for population, resources and industry and why (unknown is null, never 0).

    python tools/m46_1836_closeout.py                 # check: committed files == rebuilt from main's stock files
    python tools/m46_1836_closeout.py --write         # rebuild them
    python tools/m46_1836_closeout.py --play [--variant combined]       # the real game on a variant (review only)
    python tools/m46_1836_closeout.py --save-resume [--variant combined] [--seed 1000] [--ai]
        # a real save at week 4 into review_runs/, load, resume to week 52, compare with the uninterrupted run
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASE_MAIN_SHA = "ff7dbf9464f88dfce098ac5887a46d51f6eefcc0"
POP_CANDIDATE_SHA = "d17abc3fd8931ee2bfabc51de7582fd9ffadab5a"  # population candidate R1 (Windows GO, candidate scope)
POP_CANDIDATE_RAW_SHA256 = "833bdfc5f32c8bdaebfb7cbaaa88f936e67e0ee2d12e5e73b0ebc5395fda5e6b"  # its generator_tie file
AUDIT_R4_SHA = "e0640cdb48be4880dc0aecb8818f453c3a2f380c"
AUDIT_JOIN_REL = "data/history/1836/world_audit/world_state_join_1836.json"

STOCK_REL = "data/scenario_1836.json"
STOCK_RAW_SHA256 = "d56ecdc75a2c850aeb57c8088a43cdcfc2f8d8c64e257a07f1c72411c78c9bbc"
STOCK_CANONICAL_SHA256 = "83b296fd40ca934e6305804cff00fc8acdf189cc6b70501658e4d6b49b5d32ac"
COUNTRIES_REL = "data/history/1836/countries.json"
RESOURCE_REL = "data/history/1836/resource_deposits.json"
UID_GRID_REL = "assets/maps/history/world_1836/world_1836_uid.npz"

REVIEW_DIR = Path("review/m46_1836_closeout_r1")
EVIDENCE = {d: REVIEW_DIR / "evidence" / f"{d}.json" for d in ("population", "resources", "industry")}
AUDIT_EXTRACT = REVIEW_DIR / "inputs" / "audit_r4_state_status.json"
SCENARIO_OUT = REVIEW_DIR / "scenario_1836_closeout_r1.json"
RESOURCE_OUT = REVIEW_DIR / "resource_deposits_closeout_r1.json"
DISPOSITIONS_OUT = REVIEW_DIR / "state_dispositions_1836.json"
MANIFEST_OUT = REVIEW_DIR / "closeout_manifest.json"
DISPOSITIONS_TABLE = Path("docs/m46_1836_closeout_r1_dispositions.md")
RUN_DIR = Path("review_runs/m46_1836_closeout_r1")
EVIDENCE_SCHEMA = "ets.m46.1836_closeout_evidence.v1"
MANIFEST_SCHEMA = "ets.m46.1836_closeout_manifest.v1"
DISPOSITION_SCHEMA = "ets.m46.1836_state_dispositions.v1"
EXTRACT_SCHEMA = "ets.m46.1836_audit_r4_state_status.v1"

# variant -> (scenario, resource data). Industry changes nothing, so industry_only is the stock pair by construction.
VARIANTS = ("baseline", "pop_only", "resource_only", "industry_only", "combined")
DEFAULT_VARIANT = "combined"
NEIGHBOURHOOD = 3  # grid cells around a check point that must lie in the named state (or the sea)
MAX_NEW_LEVELS = 10
LEGACY_CAP = 10


class CloseoutError(Exception):
    pass


# ------------------------------------------------------------------------------------------------ small helpers
def canonical_sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def scenario_text(obj: dict) -> str:
    """The generator's own file form (tools/build_scenario_1836.py: indent 1, UTF-8, trailing newline)."""
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


def data_text(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


def sorted_text(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def _read_json(root: Path, rel) -> dict:
    return json.loads(_lf((root / rel).read_bytes()).decode("utf-8"))


def variant_files(variant: str, root: Path = ROOT) -> tuple[Path, Path]:
    if variant not in VARIANTS:
        raise CloseoutError(f"모르는 변형 {variant} (가능: {', '.join(VARIANTS)})")
    pop = variant in ("pop_only", "combined")
    res = variant in ("resource_only", "combined")
    return (root / (SCENARIO_OUT if pop else STOCK_REL)), (root / (RESOURCE_OUT if res else RESOURCE_REL))


# ------------------------------------------------------------------------------------------------ population
def unit_rules(people: int, ppu: int) -> dict:
    """Roundings of a people count to engine units, kept apart. 'generator' is the existing builder's float rule
    int(round(thousands * 1000 / ppu)) (Python round: an exact half goes to the even neighbour)."""
    return {"floor": people // ppu, "half_up": (people + ppu // 2) // ppu,
            "generator": int(round((people / 1000) * 1000 / ppu)), "exact_half": people % ppu * 2 == ppu}


def redistribute(cohorts: list[tuple[int, int]], target: int, min_units: int) -> list[int]:
    """Split ``target`` units over existing cohorts ``(permanent pop id, size)`` in proportion to their sizes: exact
    quotas, floors, the remainder one by one to the largest fractional parts, ties by the smaller pop id."""
    ids = [int(i) for i, _ in cohorts]
    sizes = [int(s) for _, s in cohorts]
    if not cohorts or len(set(ids)) != len(ids) or sum(sizes) <= 0 or any(s < 0 for s in sizes):
        raise CloseoutError("코호트가 없거나 ID가 겹치거나 인구가 없습니다")
    if target < min_units:
        raise CloseoutError(f"목표 {target}단위가 주 최소 {min_units}단위보다 작습니다")
    total = sum(sizes)
    quota = [Fraction(target * s, total) for s in sizes]
    out = [q.numerator // q.denominator for q in quota]
    order = sorted(range(len(sizes)), key=lambda i: (-(quota[i] - out[i]), ids[i]))
    for i in order[:target - sum(out)]:
        out[i] += 1
    if any(s > 0 and o < 1 for s, o in zip(sizes, out)):
        raise CloseoutError("기존 코호트를 1단위 이상으로 유지할 수 없습니다(최소 코호트)")
    return out


def build_population(stock: dict, figures: dict, ev: dict, states: dict[int, dict]) -> tuple[dict, list[dict]]:
    ppu, min_units = int(figures["people_per_unit"]), int(figures["min_units"])
    cand = copy.deepcopy(stock)
    regions = {r["code"]: r for r in cand["regions"]}
    records = []
    for t in ev["apply"]:
        code, uid = t["state_code"], int(t["state_uid"])
        if states.get(uid, {}).get("code") != code or states[uid]["link"] != "game":
            raise CloseoutError(f"인구 대상 {code}(UID {uid})가 1836 승인 플레이 주가 아닙니다")
        if t["rounding"] != "generator":
            raise CloseoutError(f"{code}: 반올림은 기존 생성기 규칙만 씁니다(엔진 규칙 변경 금지)")
        reg = regions[code]
        rules = unit_rules(int(t["people"]), ppu)
        target = rules["generator"]
        if target * ppu != int(t["engine_people_expected"]):
            raise CloseoutError(f"{code}: 엔진 인구 {target * ppu} != 기대값 {t['engine_people_expected']}")
        before = [(int(p["id"]), int(p["size"])) for p in reg["pops"]]
        after = redistribute(before, target, min_units)
        for p, s in zip(reg["pops"], after):
            p["size"] = s
        stock_units = sum(s for _, s in before)
        records.append({
            "state_uid": uid, "state_code": code, "name_ko": t["name_ko"], "raw_people": int(t["people"]),
            "date": t["date"], "date_use": t["date_use"], "jurisdiction": t["jurisdiction"],
            "raw_formula": t["raw_formula"], "sources": t["sources"], "approval": t["approval"],
            "unit_rules": rules, "engine_units": target, "engine_people": target * ppu,
            "engine_minus_raw_people": target * ppu - int(t["people"]),
            "stock_people": stock_units * ppu, "engine_minus_stock_people": (target - stock_units) * ppu,
            "cohorts": [{"pop_id": pid, "profession": p["profession"], "before": s0, "after": s1}
                        for p, (pid, s0), s1 in zip(reg["pops"], before, after)]})
    return cand, records


def changed_paths(a, b, path: str = "") -> list[str]:
    if type(a) is not type(b):
        return [path or "/"]
    if isinstance(a, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += [f"{path}/{k}"] if (k not in a or k not in b) else changed_paths(a[k], b[k], f"{path}/{k}")
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [f"{path}#len"]
        return [p for i, (x, y) in enumerate(zip(a, b)) for p in changed_paths(x, y, f"{path}[{i}]")]
    return [] if a == b else [path or "/"]


# ------------------------------------------------------------------------------------------------ resources
def piece_states(root: Path = ROOT) -> dict[int, str]:
    """Map piece UID -> 1836 state code (the five approved team binding files)."""
    from game.geo import state_bindings as sb

    out: dict[int, str] = {}
    for team in sb.TEAMS:
        doc = json.loads((root / "assets/maps/history/bindings" / team / "state_binding_1836.json")
                         .read_text(encoding="utf-8"))
        for s in doc["states"]:
            for u in s["piece_uids"]:
                out[int(u)] = s["code"]
    return out


def grid_cell(lat: float, lon: float) -> tuple[int, int]:
    """Row / column of the 4096 x 2048 equirectangular 1836 UID grid (cell centres at half steps)."""
    return int((90.0 - lat) / 180.0 * 2048), int((lon + 180.0) / 360.0 * 4096)


def location_check(points: list[dict], code: str, root: Path = ROOT) -> list[dict]:
    """Every check point and every land cell within NEIGHBOURHOOD cells: which states they belong to."""
    import numpy as np

    grid = np.load(root / UID_GRID_REL)["uid"]
    p2s = piece_states(root)
    out = []
    for pt in points:
        r, c = grid_cell(float(pt["lat"]), float(pt["lon"]))
        here = p2s.get(int(grid[r, c]))
        seen: dict[str, int] = {}
        for dr in range(-NEIGHBOURHOOD, NEIGHBOURHOOD + 1):
            for dc in range(-NEIGHBOURHOOD, NEIGHBOURHOOD + 1):
                s = p2s.get(int(grid[r + dr, (c + dc) % 4096]), "not_a_state")
                seen[s] = seen.get(s, 0) + 1
        out.append({"name": pt["name"], "lat": pt["lat"], "lon": pt["lon"], "row": r, "col": c,
                    "piece_uid": int(grid[r, c]), "state": here,
                    "neighbourhood": dict(sorted(seen.items())),
                    "ok": here == code and set(seen) <= {code, "not_a_state"}})
    return out


def build_resources(official: dict, ev: dict, states: dict[int, dict], root: Path = ROOT) -> tuple[dict, list]:
    from game.history import resource_discovery as rd

    data = copy.deepcopy(official)
    have = {r["deposit_id"] for r in data["deposits"]}
    checks = []
    for a in ev["add"]:
        uid, code = int(a["state_uid"]), a["state_code"]
        if states.get(uid, {}).get("code") != code:
            raise CloseoutError(f"광상 {a['deposit_id']}: UID {uid}가 {code}가 아닙니다")
        if a["deposit_id"] in have:
            raise CloseoutError(f"광상 {a['deposit_id']}가 이미 공식 자료에 있습니다")
        if a["status"] != rd.KNOWN:
            raise CloseoutError(f"광상 {a['deposit_id']}: 이번 범위는 알려짐·미개발(known_undeveloped)만")
        loc = location_check(a["check_points"], code, root)
        if not all(x["ok"] for x in loc):
            raise CloseoutError(f"광상 {a['deposit_id']}: 위치가 {code} 안에 있지 않습니다 {loc}")
        checks.append({"deposit_id": a["deposit_id"], "state_code": code, "points": loc})
        data["deposits"].append({
            "deposit_id": a["deposit_id"], "resource": a["resource"], "resource_name_ko": a["resource_name_ko"],
            "name_ko": a["name_ko"], "status": rd.KNOWN,
            "parts": [{"state_uid": uid, "state_code": code, "share": 1.0}],
            "amount": None, "amount_unit": None,
            "evidence": {"status": "sourced", "source": a["source_summary"], "ref": list(a["refs"])}})
    data["note"] = (official["note"] + " ETS-M46-FINAL closeout R1 후보(검수 전용, 기본값 아님): 알려짐·미개발 2행 추가"
                    "(ets36_south_cape, ets36_goodna_ipswich), 수량 미상(null), 시설·재고·생산 없음."
                    " R2-23: 구드나–입스위치 근거 문구만 정정(1825 노두 관찰, 1843 구드나 채굴, 1850년대 초 입스위치)."
                    " 근거·출처는 자료와 검수 문서에만 남고 자원 탭에는 보이지 않음.")
    errs = rd.contract_errors(data, {u: s["code"] for u, s in states.items()})
    if errs:
        raise CloseoutError("자원 후보 자료가 규격과 다릅니다: " + "; ".join(errs))
    return data, checks


# ------------------------------------------------------------------------------------------------ audit extract
def audit_extract(join: dict, join_raw_sha256: str) -> dict:
    """Only the per-state status fields of the audit R4 join that the dispositions cite (nothing summed)."""
    rows = []
    for r in sorted(join["rows"], key=lambda x: int(x["state_uid"])):
        ind = r["industry"]
        fac = ind.get("facilities") or {}
        rows.append({
            "state_uid": int(r["state_uid"]), "state_code": r["state_code"], "link": r["link"],
            "population_status": r["population"]["status"],
            "population_coverage": (r["population"].get("candidate") or {}).get("coverage_status"),
            "industry_status": ind["status"], "facility_method": fac.get("method"),
            "legacy_over_cap": sorted(x if isinstance(x, str) else x.get("key") for x in ind.get("legacy_over_cap") or []),
            "resources_status": r["resources"]["status"]})
    return {"schema": EXTRACT_SCHEMA,
            "note": "Per-state status fields copied from the world data audit R4 join (audit only; the game does not "
                    "read it). Regenerated and compared by tools/m46_1836_closeout.py when the commit is present.",
            "source_commit": AUDIT_R4_SHA, "source_path": AUDIT_JOIN_REL, "source_raw_sha256": join_raw_sha256,
            "source_join_sha256": join.get("join_sha256"), "rows": rows}


def audit_extract_from_git(root: Path = ROOT) -> dict | None:
    import subprocess

    try:
        res = subprocess.run(["git", "show", f"{AUDIT_R4_SHA}:{AUDIT_JOIN_REL}"], cwd=root, capture_output=True)
    except OSError:
        return None
    if res.returncode:
        return None
    raw = _lf(res.stdout)
    return audit_extract(json.loads(raw.decode("utf-8")), _sha(raw))


# ------------------------------------------------------------------------------------------------ dispositions
POP_REASON = {
    "grid_estimate": "광역 격자 추정: 자동 적용 금지(직접 계수 아님)",
    "partial_estimate": "부분 추정: 자동 적용 금지(주 일부만)",
    "off_date_record_proxy": "다른 날짜 기록 대용: 날짜·주 범위 확인 전 격리 검토",
    "record_1836_year": "1836년 기록 있음: 출처·관할 확인 전 격리 검토",
    "record_start_date": "시작일 기록 있음: 읽기 전용 주라 바꾸지 않음",
    "approved_year_end_proxy": "승인된 연말 대용치",
    "hold_unknown": "보류: 근거 없음(미상, 0 아님)",
}


def build_dispositions(stock: dict, states: dict[int, dict], extract: dict, pop_records: list[dict],
                       official: dict, res_ev: dict, ind_ev: dict, pop_ev: dict) -> dict:
    ext = {r["state_uid"]: r for r in extract["rows"]}
    if set(ext) != set(states):
        raise CloseoutError("감사 추출본의 주 목록이 1836 승인 주 편성과 다릅니다")
    regions = {r["code"]: r for r in stock["regions"]}
    applied = {r["state_code"]: r for r in pop_records}
    pending = {p["state_code"]: p["reason"] for p in pop_ev["pending"]}
    holds = {h["state_code"]: h for h in pop_ev["hold"]}
    no_add = {c: n for n in pop_ev["no_add"] for c in n["overlapping_states"]}
    official_by_state: dict[str, list[str]] = {}
    for d in official["deposits"]:
        for p in d["parts"]:
            official_by_state.setdefault(p["state_code"], []).append(d["deposit_id"])
    added = {a["state_code"]: [] for a in res_ev["add"]}
    for a in res_ev["add"]:
        added[a["state_code"]].append(a["deposit_id"])
    res_hold = {h["state_code"]: h for h in res_ev["hold"]}
    res_record = {h["state_code"]: h for h in res_ev["record_only"]}
    ind_dec = {d["state_code"]: d for d in ind_ev["decisions"]}
    rows = []
    for uid in sorted(states):
        s, a = states[uid], ext[uid]
        if a["state_code"] != s["code"] or a["link"] != s["link"]:
            raise CloseoutError(f"감사 추출본 UID {uid}의 코드·연결이 승인 주 편성과 다릅니다")
        code, game = s["code"], s["link"] == "game"
        reg = regions.get(code)
        if game != (reg is not None):
            raise CloseoutError(f"{code}: 플레이 주와 시나리오 주가 맞지 않습니다")
        people = sum(int(p["size"]) for p in reg["pops"]) * 10 if game else None
        # population
        if code in applied:
            pop = {"action": "applied", "stock_people": people, "candidate_people": applied[code]["engine_people"],
                   "reason": "검증된 3주(원수치·날짜·관할 기록, 기존 생성기 반올림, 기존 코호트에만 배분)"}
        elif code in holds:
            pop = {"action": "hold", "stock_people": people, "candidate_people": None, "reason": holds[code]["reason"]}
        elif not game:
            pop = {"action": "readonly_unchanged", "stock_people": None, "candidate_people": None,
                   "reason": "읽기 전용 주: 시뮬레이션 인구 없음. " + POP_REASON.get(a["population_status"], "")}
        elif code in pending:
            pop = {"action": "isolated_review", "stock_people": people, "candidate_people": None,
                   "reason": pending[code]}
        else:
            pop = {"action": "isolated_review", "stock_people": people, "candidate_people": None,
                   "reason": POP_REASON.get(a["population_status"], "근거 미상")}
        if code in no_add:
            pop["reason"] += " / 동부 체로키 1835 등록 집단 18,335명 추가 합산 금지(기존 주 대용치와 중복 가능)"
        pop["audit_status"] = a["population_status"]
        # resources
        ids = sorted(official_by_state.get(code, []))
        if code in added:
            res = {"action": "added_known_undeveloped", "official_rows": ids, "added_rows": sorted(added[code]),
                   "reason": "1836 시작 때 알려진 미개발 광상만(수량 미상, 시설·재고·생산 없음)"}
        elif code in res_hold:
            res = {"action": "hold", "official_rows": ids, "added_rows": [], "reason": res_hold[code]["reason"]}
        elif code in res_record:
            res = {"action": "record_only", "official_rows": ids, "added_rows": [], "reason": res_record[code]["reason"]}
        elif ids:
            res = {"action": "official_unchanged", "official_rows": ids, "added_rows": [],
                   "reason": "PR #19 공식 행 그대로" + ("" if game else "(읽기 전용 주: 표시만)")}
        else:
            res = {"action": "unknown", "official_rows": [], "added_rows": [],
                   "reason": "확인된 광상 없음 = 미상(0 아님)"}
        res["audit_status"] = a["resources_status"]
        # industry
        if game:
            levels = {}
            for b in reg["buildings"]:
                levels[b["key"]] = levels.get(b["key"], 0) + int(b["level"])
            over = sorted(k for k, v in levels.items() if v > LEGACY_CAP)
            dec = ind_dec.get(code)
            ind = {"action": dec["decision"] if dec else "unchanged", "facility_levels": dict(sorted(levels.items())),
                   "new_levels": 0, "legacy_over_cap": over,
                   "reason": dec["reason"] if dec else "이번 지시에 이름 없는 주: 시설 그대로(기존 상한 초과 쌍도 유지)"}
        else:
            ind = {"action": "readonly_unchanged", "facility_levels": None, "new_levels": 0, "legacy_over_cap": [],
                   "reason": "읽기 전용 주: 시설을 만들지 않음"}
        ind["audit_status"] = a["industry_status"]
        ind["audit_facility_method"] = a["facility_method"]
        rows.append({"state_uid": uid, "state_code": code, "name_ko": s["name_ko"], "link": s["link"],
                     "population": pop, "resources": res, "industry": ind})
    counts = {}
    for dom in ("population", "resources", "industry"):
        c: dict[str, int] = {}
        for r in rows:
            k = f"{r['link']}:{r[dom]['action']}"
            c[k] = c.get(k, 0) + 1
        counts[dom] = dict(sorted(c.items()))
    over_pairs = sum(len(r["industry"]["legacy_over_cap"]) for r in rows)
    return {"schema": DISPOSITION_SCHEMA,
            "note": "One row per approved 1836 state (permanent UID). null = unknown, never 0. Generated by "
                    "tools/m46_1836_closeout.py --write; do not edit by hand.",
            "states": len(rows), "play_states": sum(r["link"] == "game" for r in rows),
            "readonly_states": sum(r["link"] == "readonly" for r in rows),
            "counts": counts, "legacy_over_cap_pairs": over_pairs, "rows": rows}


def legacy_over_cap(stock: dict) -> tuple[int, int]:
    pairs = levels = 0
    for r in stock["regions"]:
        per: dict[str, int] = {}
        for b in r["buildings"]:
            per[b["key"]] = per.get(b["key"], 0) + int(b["level"])
        for v in per.values():
            if v > LEGACY_CAP:
                pairs, levels = pairs + 1, levels + v
    return pairs, levels


# ------------------------------------------------------------------------------------------------ build / check
def _evidence(root: Path) -> dict[str, dict]:
    out = {}
    for dom, rel in EVIDENCE.items():
        ev = _read_json(root, rel)
        if ev.get("schema") != EVIDENCE_SCHEMA or ev.get("domain") != dom or ev.get("reread_here") is not False:
            raise CloseoutError(f"{rel}: 증거 파일 형식이 아닙니다")
        out[dom] = ev
    return out


def build_all(root: Path = ROOT) -> dict[str, str]:
    """{relative path: text} of every generated file."""
    from game.history import resource_discovery as rd

    raw_stock = _lf((root / STOCK_REL).read_bytes())
    if _sha(raw_stock) != STOCK_RAW_SHA256:
        raise CloseoutError(f"{STOCK_REL}가 main {BASE_MAIN_SHA[:7]}의 stock 바이트가 아닙니다")
    stock = json.loads(raw_stock.decode("utf-8"))
    figures = _read_json(root, COUNTRIES_REL)
    raw_res = _lf((root / RESOURCE_REL).read_bytes())
    official = json.loads(raw_res.decode("utf-8"))
    ev = _evidence(root)
    states = rd.binding_states()
    if len(states) != 1295 or sum(s["link"] == "game" for s in states.values()) != 178:
        raise CloseoutError("1836 승인 주 편성이 1,295주(플레이 178)가 아닙니다")
    extract = _read_json(root, AUDIT_EXTRACT)

    cand, pop_records = build_population(stock, figures, ev["population"], states)
    paths = changed_paths(stock, cand)
    if len(paths) != 37 or not all(p.endswith("/size") and "/pops[" in p for p in paths):
        raise CloseoutError(f"인구 후보가 37개 코호트 size 밖을 바꿨습니다({len(paths)})")
    scen = scenario_text(cand)
    if _sha(scen.encode("utf-8")) != POP_CANDIDATE_RAW_SHA256:
        raise CloseoutError("인구 후보가 검수받은 인구 후보 R1(generator_tie)과 바이트가 다릅니다")
    res_data, loc_checks = build_resources(official, ev["resources"], states, root)
    pairs, levels = legacy_over_cap(stock)
    rules = ev["industry"]["rules"]
    if (pairs, levels) != (rules["legacy_over_cap_pairs"], rules["legacy_over_cap_levels"]):
        raise CloseoutError(f"기존 상한 초과 {pairs}쌍·{levels}단계가 증거 파일 기록과 다릅니다")
    disp = build_dispositions(stock, states, extract, pop_records, official, ev["resources"], ev["industry"],
                              ev["population"])
    if disp["legacy_over_cap_pairs"] != pairs:
        raise CloseoutError("처리 내역의 기존 상한 초과 쌍 수가 stock과 다릅니다")
    texts = {SCENARIO_OUT.as_posix(): scen, RESOURCE_OUT.as_posix(): data_text(res_data),
             DISPOSITIONS_OUT.as_posix(): sorted_text(disp)}
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "note": "Generated by tools/m46_1836_closeout.py --write. Review-only closeout candidate of M4-6: nothing here "
                "is a default, the game's start dialog and packaging never read review/, and the resource rows are read "
                "only through the existing opt-in (ETS_M46_RESOURCE_DISCOVERY=1, ETS_M46_RESOURCE_DATA=<file>).",
        "base_main_sha": BASE_MAIN_SHA, "population_candidate_sha": POP_CANDIDATE_SHA, "audit_r4_sha": AUDIT_R4_SHA,
        "inputs": {STOCK_REL: STOCK_RAW_SHA256, RESOURCE_REL: _sha(raw_res),
                   **{rel.as_posix(): _sha(_lf((root / rel).read_bytes())) for rel in (*EVIDENCE.values(), AUDIT_EXTRACT)}},
        "outputs": {k: _sha(v.encode("utf-8")) for k, v in sorted(texts.items())},
        "resource_data_sha256": {"official": rd.data_sha256(official), "closeout": rd.data_sha256(res_data)},
        "variants": {v: {"scenario": p.relative_to(root).as_posix(), "resource_data": d.relative_to(root).as_posix()}
                     for v, (p, d) in ((v, variant_files(v, root)) for v in VARIANTS)},
        "population": {"changed_paths": len(paths), "targets": pop_records},
        "resources": {"official_rows": len(official["deposits"]), "closeout_rows": len(res_data["deposits"]),
                      "added": [a["deposit_id"] for a in ev["resources"]["add"]], "location_checks": loc_checks},
        "industry": {"new_levels": 0, "legacy_over_cap_pairs": pairs, "legacy_over_cap_levels": levels,
                     "decisions": [{k: d[k] for k in ("case", "state_code", "decision")}
                                   for d in ev["industry"]["decisions"]]},
        "dispositions": {"states": disp["states"], "play_states": disp["play_states"],
                         "readonly_states": disp["readonly_states"], "counts": disp["counts"]},
    }
    texts[MANIFEST_OUT.as_posix()] = sorted_text(manifest)
    texts[DISPOSITIONS_TABLE.as_posix()] = dispositions_table(disp, manifest)
    return texts


def dispositions_table(disp: dict, manifest: dict) -> str:
    L = ["# ETS-M46-FINAL closeout R1 — 1836 주 1,295개 처리 내역 요약 (자동 생성)", "",
         "`python tools/m46_1836_closeout.py --write`로 만든다. 행 전체는 "
         f"`{DISPOSITIONS_OUT.as_posix()}`(주마다 인구·자원·산업 처리와 이유, 미상은 null). 기준 main `{BASE_MAIN_SHA}`.", "",
         f"- 주 {disp['states']:,}개 = 플레이(실제 연결) {disp['play_states']}개 + 읽기 전용 {disp['readonly_states']:,}개",
         f"- 기존 상한(10) 초과 쌍 {manifest['industry']['legacy_over_cap_pairs']}개"
         f"({manifest['industry']['legacy_over_cap_levels']:,}단계): 그대로 유지, 새 시설 단계 0", ""]
    for dom, title in (("population", "인구"), ("resources", "자원"), ("industry", "산업")):
        L += [f"## {title}", "", "| 연결 | 처리 | 주 수 |", "|---|---|---:|"]
        for k, v in disp["counts"][dom].items():
            link, action = k.split(":", 1)
            L.append(f"| {'플레이' if link == 'game' else '읽기 전용'} | `{action}` | {v:,} |")
        L.append("")
    L += ["## 이름이 나온 주", "", "| 주 | UID | 인구 | 자원 | 산업 |", "|---|---:|---|---|---|"]
    named = {"hist1836.FRA_BOURBON", "hist1836.GBR_UPPER_CANADA", "hist1836.GBR_NEWFOUNDLAND",
             "hist1836.NAO.ESP_MARIANAS", "hist1836.USA_GEORGIA", "hist1836.USA_NORTH_CAROLINA",
             "hist1836.USA_TENNESSEE", "hist1836.USA_ALABAMA", "hist1836.GBR_VAN_DIEMENS_LAND",
             "hist1836.GBR_MORETON_BAY", "hist1836.GBR_ASSAM", "hist1836.USA_MISSOURI", "hist1836.GBR_MALACCA",
             "hist1836.GBR_MAURITIUS", "hist1836.GBR_SINGAPORE"}
    for r in disp["rows"]:
        if r["state_code"] in named:
            p, s, i = r["population"], r["resources"], r["industry"]
            pp = f"`{p['action']}`" + (f" {p['stock_people']:,}→{p['candidate_people']:,}" if p["candidate_people"] else "")
            ss = f"`{s['action']}`" + (f" +{', '.join(s['added_rows'])}" if s["added_rows"] else "")
            L.append(f"| {r['name_ko']} `{r['state_code']}` | {r['state_uid']} | {pp} | {ss} | `{i['action']}` |")
    return "\n".join(L) + "\n"


def check(root: Path = ROOT) -> list[str]:
    try:
        texts = build_all(root)
    except (CloseoutError, OSError, ValueError, KeyError) as exc:
        return [f"{type(exc).__name__}: {exc}"]
    out = []
    for rel, text in texts.items():
        try:
            if _lf((root / rel).read_bytes()) != text.encode("utf-8"):
                out.append(f"{rel}: 다시 만든 것과 바이트가 다릅니다")
        except OSError as exc:
            out.append(f"{rel}: {exc}")
    fresh = audit_extract_from_git(root)
    if fresh is not None and _read_json(root, AUDIT_EXTRACT) != fresh:
        out.append(f"{AUDIT_EXTRACT}: 감사 R4 {AUDIT_R4_SHA[:7]} 결합표에서 다시 뽑은 것과 다릅니다")
    return out


# ------------------------------------------------------------------------------------------------ review launchers
def _resource_env(variant: str, root: Path = ROOT) -> dict[str, str]:
    """The existing opt-in, switched on for every variant so the resource layer is compared like for like."""
    _, data = variant_files(variant, root)
    return {"ETS_M46_RESOURCE_DISCOVERY": "1", "ETS_M46_RESOURCE_DATA": str(data)}


def load_core(variant: str, seed: int, resources: bool = True, root: Path = ROOT):
    from game.core.engine import SimulationCore

    scen, data = variant_files(variant, root)
    return SimulationCore.load_scenario(str(scen), seed=seed, resource_discovery=resources,
                                        resource_data=str(data) if resources else None)


def save_resume(variant: str, seed: int, ai: bool, workdir: Path | None = None, root: Path = ROOT,
                player_code: str = "GBR") -> dict:
    """A real save at week 4 into the review run folder (the resource pilot's own envelope, player by permanent UID),
    a real load in a session of the same variant (same data), resume to 52; compared with the uninterrupted run of
    the same seed. Also: a session on the OFFICIAL resource data must refuse a save made on the closeout data.
    Returns the hashes and verdicts (expected: w4_equal, w52_equal True; refused_by_other_data True when the variant
    uses the closeout resource data)."""
    from game.core import persistence
    from game.core.experiment_save import context_of

    def step(core):
        if ai:
            from game.ai import evaluate_all_ai_countries
            cids = list(range(int(core.state.country_id.shape[0])))
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), cids))
        core.step_week()

    work = (workdir or (root / RUN_DIR / variant)).resolve()
    (work / "saves").mkdir(parents=True, exist_ok=True)
    path = work / "saves" / f"closeout_{variant}_seed{seed}_{'ai' if ai else 'noai'}_w4.sgs"
    a = load_core(variant, seed, root=root)
    a.set_player_country(list(a.state.country_idx_to_code).index(player_code))
    for _ in range(4):
        step(a)
    w4 = a.state.compute_state_hash()
    persistence.save_simulation(a, path)
    for _ in range(48):
        step(a)
    w52 = a.state.compute_state_hash()
    b = persistence.load_simulation(path, experiment=context_of(load_core(variant, seed, root=root)))
    w4_loaded = b.state.compute_state_hash()
    for _ in range(48):
        step(b)
    w52_resumed = b.state.compute_state_hash()
    raw = path.read_bytes()
    refused = None
    if variant_files(variant, root)[1] != root / RESOURCE_REL:
        try:
            persistence.load_simulation(path, experiment=context_of(load_core("baseline", seed, root=root)))
            refused = False
        except persistence.SaveLoadError:
            refused = True
    return {"variant": variant, "seed": seed, "ai": ai, "save": str(path), "save_sha256": _sha(raw),
            "w4": w4, "w4_loaded": w4_loaded, "w52": w52, "w52_resumed": w52_resumed,
            "w4_equal": w4 == w4_loaded, "w52_equal": w52 == w52_resumed,
            "resources_on": bool(b.state.m46_resources),
            "resource_data_sha256": (b.state.m46_resources or {}).get("data_sha256"),
            "refused_by_official_data_session": refused}


def play(variant: str, workdir: Path | None, data: Path | None = None) -> int:
    """Open the real game on a variant. ``data`` (R2-23 review only) replaces the variant's resource data file, e.g.
    the R1 data for the save-guidance check; it is never a default."""
    problems = check(ROOT)
    if problems:
        for p in problems:
            print(f"오류: {p}")
        return 1
    scen, _ = variant_files(variant)
    os.environ.update(_resource_env(variant))
    if data is not None:
        os.environ["ETS_M46_RESOURCE_DATA"] = str(Path(data).resolve())
    work = (workdir or (ROOT / RUN_DIR / variant)).resolve()
    (work / "saves").mkdir(parents=True, exist_ok=True)
    os.chdir(work)  # the window's save / open dialogs default to ./saves: the review folder, not the normal one
    print(f"변형 {variant}: {scen}\n자원 자료: {os.environ['ETS_M46_RESOURCE_DATA']}\n저장 기본 위치: {work / 'saves'}")
    from build import m2_app
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    m2_app.configure_numba_cache()
    m2_app.warmup_numba_kernels(m2_app.resolve_data_path("data/m1_scenario.json"))
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(m2_app.AEROSPACE_TELEMETRY_QSS)
    dlg = m2_app.CountrySelectDialog(scenario_path=scen)
    if dlg.exec() != m2_app.CountrySelectDialog.DialogCode.Accepted:
        return 0
    win = m2_app.MainWindow(scenario_path=dlg.selected_scenario_path, player_country_id=dlg.selected_country_id,
                            start_worker=True, enable_m3=dlg.enable_m3,
                            start_variant=getattr(dlg, "selected_start_variant", ""))
    win.setWindowTitle(win.windowTitle() + f"  [M4-6 종료 후보 {variant} — 검수 전용, 정식 아님]")
    win.show()
    return int(app.exec())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--write-audit-extract", action="store_true",
                    help=f"re-extract {AUDIT_EXTRACT} from the audit R4 commit (needs that commit locally)")
    ap.add_argument("--play", action="store_true")
    ap.add_argument("--save-resume", action="store_true")
    ap.add_argument("--variant", default=DEFAULT_VARIANT, choices=VARIANTS)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--workdir", type=Path)
    args = ap.parse_args(argv)
    if args.write_audit_extract:
        ext = audit_extract_from_git(ROOT)
        if ext is None:
            print(f"오류: 감사 R4 커밋 {AUDIT_R4_SHA}이 이 체크아웃에 없습니다")
            return 1
        (ROOT / AUDIT_EXTRACT).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / AUDIT_EXTRACT).write_bytes(sorted_text(ext).encode("utf-8"))
        print(f"wrote {AUDIT_EXTRACT}")
    if args.play:
        return play(args.variant, args.workdir)
    if args.save_resume:
        r = save_resume(args.variant, args.seed, args.ai, args.workdir)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r["w4_equal"] and r["w52_equal"] and r["refused_by_official_data_session"] is not False else 1
    if args.write:
        for rel, text in build_all(ROOT).items():
            (ROOT / rel).parent.mkdir(parents=True, exist_ok=True)
            (ROOT / rel).write_bytes(text.encode("utf-8"))
            print(f"wrote {rel}")
        return 0
    if args.write_audit_extract:
        return 0
    problems = check(ROOT)
    for p in problems:
        print(f"오류: {p}")
    if not problems:
        print("OK: stock files are main's; the closeout candidate files match a fresh build")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
