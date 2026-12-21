"""ETS-M46-1836-APPLY-PREVIEW-R2-POP-ONLY: offline population-only preview for the 178 stock 1836 play states.

Read-only. Nothing is applied and no applicable scenario JSON is written: the tool writes a summary JSON and a
difference table only. It builds three things in memory:

* A — a deep copy of the stock data/scenario_1836.json of main (pinned by baseline.json);
* B — a copy of A in which only the ``size`` of the existing POP cohorts of the approved states changes. The new
  state total is split over the existing cohorts in proportion to their sizes, with the same cohort IDs, by the
  deterministic largest remainder method (exact target sum, ties by permanent POP ID). A target that cannot keep
  every existing cohort at >= 1 unit, or the state at >= min_units, is held. A and B are compared field by field
  (the scenario dictionaries and the SimState the real loader builds from them, read in memory). Only the named
  POP sizes may differ: facility IDs / owners / levels, POP cash, stockpiles, treasury, investment, innovation and
  every other field must be unchanged;
* C — facilities and resources, outside the approved range: compared and listed, never applied.

It also rebuilds "naive B" with the existing generator (tools/build_scenario_1836.py fed changed population
figures, in memory) to show why that route is not used (facility counts and IDs, stockpiles, treasury and target
sums change).

    python tools/m46_1836_apply_preview_r2.py            # check: committed summary / table == rebuilt
    python tools/m46_1836_apply_preview_r2.py --write    # rebuild them
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import importlib.util
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterator

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SUMMARY_PATH = Path("data/history/1836/apply_preview/apply_preview_1836_r2_summary.json")
TABLE_PATH = Path("docs/m46_1836_apply_preview_r2_table.md")
SCHEMA = "ets.m46.1836_apply_preview_r2_summary.v1"
SCENARIO_REL = "data/scenario_1836.json"
COUNTRIES_REL = "data/history/1836/countries.json"
R1_SHA = "676952b1c6508f08353874c13454c8b92efbe01b"

MEMORY_B, SOURCE_PENDING, NO_CHANGE = "memory_b", "source_pending", "no_change_equals_stock"
USER_JUDGMENT, NO_RECOMMENDATION = "user_judgment", "no_expansion_recommendation"

# The R1 minimal population set, re-decided in R2. people = the raw figure the B simulation uses (None = not
# used). r1_candidate = the audited candidate R1 applied. Sources are cited, not copied.
POP_POLICY: dict[str, dict] = {
    "hist1836.FRA_BOURBON": {
        "decision": MEMORY_B, "people": 108538, "r1_candidate": 108538, "basis": "approved_year_end_proxy",
        "note_ko": "1836-12-31 연말 등록 인구(36803+69296+1346+1093)를 1836-01-01 대용으로 쓰는 사용자 승인값"
                   "(2026-12-20 12:53:17 KST). R1 Windows 검수에서 독립 확인. 주둔군·무재산 관리 포함 여부는 미상",
        "source": "SRC-POP-EVIDENCE rows[row_id=POP-0001]; SRC-POP-R3 line 170",
        "source_url": "https://beta-omk.manioc.org/files/original/11294/SCH13274.pdf"},
    "hist1836.GBR_UPPER_CANADA": {
        "decision": MEMORY_B, "people": 374099, "r1_candidate": 374000, "basis": "statcan_raw_count",
        "note_ko": "캐나다 통계청 역사 인구조사 표의 1836 원수치 374,099. R1은 천 명 단위로 반올림한 374,000을 썼다(차 +99). "
                   "R1 Windows 검수에서 독립 확인. 이 작업 환경에서는 통계청 사이트가 막혀 원문을 다시 열람하지 못함",
        "source": "SRC-POP-R3 line 632 (E098)",
        "source_url": "https://www150.statcan.gc.ca/n1/pub/98-187-x/4064809-eng.htm"},
    "hist1836.GBR_NEWFOUNDLAND": {
        "decision": MEMORY_B, "people": 73705, "r1_candidate": 73700, "basis": "statcan_raw_count",
        "note_ko": "캐나다 통계청 역사 인구조사 표의 1836 원수치 73,705. R1은 백 명 단위로 반올림한 73,700을 썼다(차 +5). "
                   "R1 Windows 검수에서 독립 확인. 이 작업 환경에서는 통계청 사이트가 막혀 원문을 다시 열람하지 못함",
        "source": "SRC-POP-R3 line 906 (E099)",
        "source_url": "https://www150.statcan.gc.ca/n1/pub/98-187-x/4064809-eng.htm"},
    "hist1836.GBR_MALACCA": {
        "decision": SOURCE_PENDING, "people": None, "r1_candidate": 31800, "basis": "year_proxy_low",
        "note_ko": "관할 범위(주거지·내륙 포함 여부)와 표 판독(항목 합산) 증명이 없어 사료 대기. 기존값 유지",
        "source": "SRC-POP-R3 line 374 (E107)", "source_url": "https://www.asau.ru/files/pdf/3124415.pdf#page=39"},
    "hist1836.GBR_MAURITIUS": {
        "decision": SOURCE_PENDING, "people": None, "r1_candidate": 88500, "basis": "year_proxy_low",
        "note_ko": "종속 도서 포함 여부와 표의 열 배치 판독 증명이 없어 사료 대기. 기존값 유지",
        "source": "SRC-POP-R3 line 981 (E108)",
        "source_url": "https://books.codesria.org/index.php/pub/en/catalog/download/37/125/287?inline=1#page=11"},
    "hist1836.GBR_SINGAPORE": {
        "decision": NO_CHANGE, "people": None, "r1_candidate": 30000, "basis": "year_proxy_low",
        "note_ko": "후보 30,000이 기존 게임값 30,000과 같아 바꿀 것이 없다(근거 확정과는 별개)",
        "source": "SRC-POP-R3 line 975 (E106)", "source_url": "https://www.asau.ru/files/pdf/3124415.pdf#page=39"},
}

# British India states of the stock scenario (Burma: Arakan, Tenasserim; Ceylon and the Straits are not in it).
INDIA_STATES = tuple("hist1836.GBR_" + s for s in (
    "ASSAM", "BENGAL", "BIHAR", "BOMBAY", "CHITTAGONG", "DACCA", "DELHI", "MADRAS", "MALABAR", "MYSORE",
    "NORTHERN_CIRCARS", "NORTH_WESTERN_PROVINCES", "ORISSA", "RAJSHAHI", "SYLHET"))

# the fields the producer named; the full field-by-field comparison covers every other field as well
NAMED_STATE_FIELDS = ("bldg_id", "bldg_uid", "bldg_owner_entity_id", "bldg_level", "pop_id", "pop_uid", "pop_cash",
                      "region_stockpile", "region_stockpile_max", "country_treasury", "country_investment_pool",
                      "country_innovation_per_week")


class PreviewError(Exception):
    pass


def _r1():
    spec = importlib.util.spec_from_file_location("m46_1836_apply_preview", ROOT / "tools" / "m46_1836_apply_preview.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------------ rules
def rounding_record(people: int, ppu: int, stock_units: int) -> dict:
    """Every rounding of a people count, kept apart: floor, exact half-up (the rule used) and the existing generator's
    float rule int(round(thousands * 1000 / ppu)) (Python round, halves to even)."""
    floor_u = people // ppu
    half_up = (people + ppu // 2) // ppu
    generator = int(round((people / 1000) * 1000 / ppu))
    return {"people": people, "thousands": str(Decimal(people) / 1000), "units_floor": floor_u,
            "units_half_up": half_up, "units_generator_rule": generator, "rule_used": "half_up",
            "target_units": half_up, "target_people": half_up * ppu, "rounding_people": half_up * ppu - people,
            "half_up_differs_from_generator": half_up != generator, "half_up_differs_from_floor": half_up != floor_u,
            "stock_units": stock_units, "stock_people": stock_units * ppu}


def redistribute(cohorts: list[tuple[int, int]], target: int, min_units: int) -> tuple[list[int] | None, str | None]:
    """Split ``target`` units over existing cohorts ``(permanent pop id, size)`` in proportion to their sizes.
    Exact rational quotas, floors, then the remainder one by one to the largest fractional parts, ties by the smaller
    pop id. Returns (sizes in the given order, None) or (None, hold reason)."""
    if not cohorts:
        return None, "no_cohorts"
    ids = [int(i) for i, _ in cohorts]
    if len(set(ids)) != len(ids):
        return None, "duplicate_pop_id"
    sizes = [int(s) for _, s in cohorts]
    total = sum(sizes)
    if total <= 0 or any(s < 0 for s in sizes):
        return None, "no_people"
    if target < min_units:
        return None, "below_min_units"
    quota = [Fraction(target * s, total) for s in sizes]
    base = [q.numerator // q.denominator for q in quota]
    rest = target - sum(base)
    order = sorted(range(len(sizes)), key=lambda i: (-(quota[i] - base[i]), ids[i]))
    for i in order[:rest]:
        base[i] += 1
    if any(s > 0 and b < 1 for s, b in zip(sizes, base)):
        return None, "min_cohort"
    return base, None


def deep_diff(a: Any, b: Any, path: str = "") -> list[str]:
    """Paths where two JSON-like values differ (dict keys, list items, leaves; types compared too)."""
    if type(a) is not type(b):
        return [path or "/"]
    if isinstance(a, dict):
        out = []
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                out.append(f"{path}/{k}")
            else:
                out += deep_diff(a[k], b[k], f"{path}/{k}")
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [f"{path}#len"]
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += deep_diff(x, y, f"{path}[{i}]")
        return out
    return [] if a == b else [path or "/"]


def _value_equal(a: Any, b: Any) -> bool:
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        if not (isinstance(a, np.ndarray) and isinstance(b, np.ndarray)) or a.dtype != b.dtype or a.shape != b.shape:
            return False
        return bool(np.array_equal(a, b, equal_nan=a.dtype.kind in "fc"))
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_value_equal(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_value_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and a != a and b != b:
        return True
    return a == b


def state_field_diff(sa: Any, sb: Any) -> list[str]:
    """Names of SimState fields that differ (every attribute, nested values compared deeply)."""
    va, vb = vars(sa), vars(sb)
    return sorted(k for k in set(va) | set(vb) if k not in va or k not in vb or not _value_equal(va[k], vb[k]))


# ------------------------------------------------------------------------------------------------ in memory loading
@contextlib.contextmanager
def _read_override(path: Path, text: str) -> Iterator[None]:
    """Serve ``text`` for one file to Path.read_text inside the block (the file on disk is never written)."""
    real = Path.read_text
    target = path.resolve()

    def read_text(self, *a, **k):
        if Path(self).resolve() == target:
            return text
        return real(self, *a, **k)

    Path.read_text = read_text
    try:
        yield
    finally:
        Path.read_text = real


def load_state(root: Path, scenario: dict | None):
    """The SimState the real loader builds; ``scenario`` given = served in memory in place of the stock file."""
    from game.core.loader import load_scenario_into_state

    path = root / SCENARIO_REL
    if scenario is None:
        return load_scenario_into_state(path)
    with _read_override(path, json.dumps(scenario, ensure_ascii=False)):
        return load_scenario_into_state(path)


def naive_build(root: Path, people_by_code: dict[str, int]) -> dict:
    """The existing generator fed changed population figures (thousands), in memory: "naive B"."""
    gen = sys.modules.get("build_scenario_1836")
    if gen is None:
        spec = importlib.util.spec_from_file_location("build_scenario_1836", root / "tools" / "build_scenario_1836.py")
        gen = importlib.util.module_from_spec(spec)
        sys.modules["build_scenario_1836"] = gen  # dataclasses in the module look themselves up there
        spec.loader.exec_module(gen)
    cpath = root / COUNTRIES_REL
    figs = json.loads(cpath.read_text(encoding="utf-8"))
    for code, people in people_by_code.items():
        owner, short = code.split(".", 1)[1].split("_", 1)
        pk = figs["countries"][owner]["population_k"]
        if short not in pk:
            raise PreviewError(f"countries.json: {code} 없음")
        pk[short] = people / 1000
    with _read_override(cpath, json.dumps(figs, ensure_ascii=False)):
        return json.loads(json.dumps(gen.build(root)))


# ------------------------------------------------------------------------------------------------ build
def apply_cohorts(stock: dict, targets: dict[str, int], min_units: int) -> tuple[dict, dict[str, dict]]:
    """B = copy of stock with only the cohort sizes of the target states changed. Returns (B, per-state result)."""
    b = copy.deepcopy(stock)
    out: dict[str, dict] = {}
    by_code = {r["code"]: r for r in b["regions"]}
    for code in sorted(targets):
        pops = by_code[code]["pops"]
        before = [(int(p["id"]), int(p["size"])) for p in pops]
        sizes, hold = redistribute(before, targets[code], min_units)
        res = {"target_units": targets[code], "hold": hold, "cohorts": []}
        if sizes is not None:
            tot_b = sum(s for _, s in before)
            for p, (pid, s0), s1 in zip(pops, before, sizes):
                p["size"] = s1
                res["cohorts"].append({"pop_id": pid, "profession": p["profession"], "before": s0, "after": s1,
                                       "share_before": s0 / tot_b, "share_after": s1 / targets[code]})
            res["after_units"] = sum(sizes)
            cash = sum(float(p.get("cash", 0.0)) for p in pops)
            res["cash_total_unchanged"] = cash
            res["cash_per_unit_before"] = cash / tot_b
            res["cash_per_unit_after"] = cash / targets[code]
            res["max_share_shift"] = max(abs(c["share_after"] - c["share_before"]) for c in res["cohorts"])
        out[code] = res
    return b, out


def method_effects(stock: dict, other: dict, targets: dict[str, int]) -> dict:
    """What a route changed compared with stock: facilities, IDs, stockpiles, countries, target sums, all paths."""
    s = {r["code"]: r for r in stock["regions"]}
    o = {r["code"]: r for r in other["regions"]}
    pop_size_paths = set()
    for i, r in enumerate(stock["regions"]):
        if r["code"] in targets:
            pop_size_paths |= {f"/regions[{i}]/pops[{j}]/size" for j in range(len(r["pops"]))}
    paths = deep_diff(stock, other)
    sums = {c: sum(p["size"] for p in o[c]["pops"]) - t for c, t in sorted(targets.items())}
    return {
        "facility_count_changes": [{"state_code": c, "before": len(s[c]["buildings"]), "after": len(o[c]["buildings"])}
                                   for c in sorted(s) if len(s[c]["buildings"]) != len(o[c]["buildings"])],
        "states_facility_ids_changed": sum([b["id"] for b in s[c]["buildings"]] != [b["id"] for b in o[c]["buildings"]]
                                           for c in s),
        "states_facility_owner_or_level_changed": sum(
            [(b["owner"], b["level"]) for b in s[c]["buildings"]] != [(b["owner"], b["level"]) for b in o[c]["buildings"]]
            for c in s),
        "states_stockpiles_changed": sorted(c for c in s if s[c]["stockpiles"] != o[c]["stockpiles"]),
        "states_pop_ids_changed": sorted(c for c in s if [p["id"] for p in s[c]["pops"]] != [p["id"] for p in o[c]["pops"]]),
        "states_pop_cash_changed": sorted(c for c in s if [p.get("cash") for p in s[c]["pops"]]
                                          != [p.get("cash") for p in o[c]["pops"]]),
        "country_fields_changed": sorted({f"{a['code']}.{k}" for a, z in zip(stock["countries"], other["countries"])
                                          for k in set(a) | set(z) if a.get(k) != z.get(k)}),
        "target_sum_mismatch": {c: d for c, d in sums.items() if d != 0},
        "paths_changed": len(paths),
        "paths_changed_outside_target_pop_sizes": len([p for p in paths if p not in pop_size_paths]),
    }


def build_summary(root: Path = ROOT) -> tuple[dict, dict]:
    """(summary, private details for the table). Raises PreviewError when an input is not the pinned one."""
    ap1 = _r1()
    wda, inputs, join, baseline = ap1.load(root)
    r1 = ap1.build_preview(wda, inputs, join, baseline)
    ppu, min_units = int(inputs["countries"]["people_per_unit"]), int(inputs["countries"]["min_units"])
    stock_text = (root / SCENARIO_REL).read_text(encoding="utf-8")
    stock = json.loads(stock_text)
    if wda.canonical_sha(stock) != baseline["runtime_files"][SCENARIO_REL]:
        raise PreviewError("stock 1836 시나리오가 main 것과 다릅니다")
    a = copy.deepcopy(stock)
    rows = {r["state_code"]: r for r in r1["rows"]}
    r1_min = sorted(c for c, r in rows.items() if r["population"]["tier"] == ap1.TIER_MIN)
    if r1_min != sorted(POP_POLICY):
        raise PreviewError(f"R1 최소 집합 {r1_min}이 R2 정책 표와 다릅니다")
    by_code = {r["code"]: r for r in a["regions"]}

    # ---- population policy
    policy_rows, targets = [], {}
    for code in sorted(POP_POLICY):
        pol, p = POP_POLICY[code], rows[code]["population"]
        if pol["r1_candidate"] != p["candidate"]:
            raise PreviewError(f"{code}: R1 후보 {p['candidate']}가 정책 표 {pol['r1_candidate']}와 다릅니다")
        stock_units = sum(int(x["size"]) for x in by_code[code]["pops"])
        row = {"state_code": code, "name_ko": rows[code]["name_ko"], "decision": pol["decision"], "basis": pol["basis"],
               "r1_candidate": pol["r1_candidate"], "r1_target_people": p["after_minimal"],
               "stock_people": stock_units * ppu, "note_ko": pol["note_ko"], "source": pol["source"],
               "source_url": pol["source_url"]}
        if pol["decision"] == MEMORY_B:
            rec = rounding_record(pol["people"], ppu, stock_units)
            row["rounding"] = rec
            row["raw_minus_r1_candidate"] = pol["people"] - pol["r1_candidate"]
            row["r2_minus_r1_target_people"] = rec["target_people"] - p["after_minimal"]
            targets[code] = rec["target_units"]
        else:
            row["rounding"] = rounding_record(pol["r1_candidate"], ppu, stock_units)
        policy_rows.append(row)

    # ---- B in memory and the field by field comparison
    b, cohort_res = apply_cohorts(a, targets, min_units)
    held = {c: r["hold"] for c, r in cohort_res.items() if r["hold"]}
    applied = {c: t for c, t in targets.items() if c not in held}
    a_paths = deep_diff(stock, a)
    b_eff = method_effects(a, b, applied)
    expected_paths = {f"/regions[{i}]/pops[{j}]/size" for i, r in enumerate(a["regions"]) if r["code"] in applied
                      for j, (x, y) in enumerate(zip(r["pops"], {rr["code"]: rr for rr in b["regions"]}[r["code"]]["pops"]))
                      if x["size"] != y["size"]}
    b_paths = set(deep_diff(a, b))
    st_stock, st_a, st_b = load_state(root, None), load_state(root, a), load_state(root, b)
    fields_stock_a = state_field_diff(st_stock, st_a)
    fields_ab = state_field_diff(st_a, st_b)
    idx_changed = sorted(int(i) for i in np.nonzero(st_a.pop_size != st_b.pop_size)[0])
    pid_changed = sorted(int(st_a.pop_id[i]) for i in idx_changed)
    expected_pids = sorted(c["pop_id"] for r in cohort_res.values() for c in r["cohorts"] if c["before"] != c["after"])
    named = {f: _value_equal(getattr(st_a, f), getattr(st_b, f)) for f in NAMED_STATE_FIELDS}
    region_pop = {}
    for code in sorted(applied):
        ri = st_a.region_code_to_idx[code]
        mask_a = st_a.pop_region_id == ri
        region_pop[code] = {"a_units": int(st_a.pop_size[mask_a].sum()), "b_units": int(st_b.pop_size[mask_a].sum())}
    memory_b = {
        "a_equals_stock": not a_paths and not fields_stock_a,
        "a_canonical_sha256": wda.canonical_sha(a), "b_canonical_sha256": wda.canonical_sha(b),
        "a_state_hash": st_a.compute_state_hash(), "b_state_hash": st_b.compute_state_hash(),
        "stock_state_hash": st_stock.compute_state_hash(),
        "states_applied": sorted(applied), "states_held": held,
        "scenario_paths_changed": len(b_paths), "scenario_paths_expected": len(expected_paths),
        "scenario_only_expected_paths": b_paths == expected_paths,
        "simstate_fields_changed": fields_ab,
        "simstate_pop_ids_changed": pid_changed, "simstate_pop_ids_expected": expected_pids,
        "named_fields_unchanged": named,
        "money_a": st_a.total_system_money(), "money_b": st_b.total_system_money(),
        "region_units": region_pop,
        "per_state": {c: {k: v for k, v in r.items() if k != "cohorts"} for c, r in cohort_res.items()},
        "effects": b_eff,
    }

    # ---- naive B (existing generator) vs cohort B, on the R1 minimal set and on the R2 set
    r1_people = {c: POP_POLICY[c]["r1_candidate"] for c in POP_POLICY}
    r2_people = {c: POP_POLICY[c]["people"] for c in POP_POLICY if POP_POLICY[c]["decision"] == MEMORY_B}
    contrast = {}
    for name, people in (("r1_minimal_set", r1_people), ("r2_memory_b_set", r2_people)):
        gen_units = {c: int(round((v / 1000) * 1000 / ppu)) for c, v in people.items()}
        half_units = {c: (v + ppu // 2) // ppu for c, v in people.items()}
        naive = naive_build(root, people)
        cohort_b, cres = apply_cohorts(stock, half_units, min_units)
        contrast[name] = {
            "people": people,
            "naive_generator": {**method_effects(stock, naive, gen_units), "target_rule": "generator"},
            "cohort_method": {**method_effects(stock, cohort_b, half_units), "target_rule": "half_up",
                              "held": {c: r["hold"] for c, r in cres.items() if r["hold"]}},
        }

    # ---- other states: not in B
    status_rows = []
    for code, r in rows.items():
        p = r["population"]
        if code in POP_POLICY:
            st = POP_POLICY[code]["decision"]
        elif p["class"] == "grid_estimate":
            st = NO_RECOMMENDATION
        elif p["class"] == "hold_unknown":
            st = "hold_unknown"
        else:
            st = USER_JUDGMENT
        status_rows.append({"state_code": code, "team": r["team"], "name_ko": r["name_ko"], "class": p["class"],
                            "stock_people": p["before_people"], "candidate": p["candidate"], "r1_tier": p["tier"],
                            "r2_status": st, "india": code in INDIA_STATES})
    india_missing = sorted(set(INDIA_STATES) - set(rows))
    if india_missing:
        raise PreviewError(f"인도 주 목록이 시나리오에 없습니다: {india_missing}")
    from collections import Counter

    st_count = Counter(x["r2_status"] for x in status_rows)
    india_rows = [x for x in status_rows if x["india"]]

    # ---- C: facilities and resources (outside the approved range; listed only)
    defs = {}
    for reg in stock["regions"]:
        for bd in reg["buildings"]:
            d = {"name": bd["name"], "inputs_per_level": bd.get("inputs", {}), "outputs_per_level": bd.get("outputs", {}),
                 "jobs_per_level": bd.get("jobs", {})}
            defs.setdefault(bd["key"], [])
            if d not in defs[bd["key"]]:
                defs[bd["key"]].append(d)
    jrows = {x["state_code"]: x for x in join["rows"]}
    fac = []
    for r in r1["rows"]:
        for x in r["facilities"]["new_pairs"]:
            code = r["state_code"]
            ind = jrows[code]["industry"]
            if x["tier"] == ap1.TIER_MIN:
                r2_status, reason = "pending", "facility_type_unconfirmed"
                note = ("현 정의는 석탄·철을 넣어 직물과 의약품을 함께 내는 복합 시설이다. 1831·1840 면방 관련 간접 근거와 1836 GDP만으로는 "
                        "이 복합 유형을 확정할 수 없어 최소안에서 대기로 옮긴다. GDP는 수량 보조로만 남기고, 확증 없이 어떤 시설도 새로 고르지 않는다")
            else:
                r2_status, reason = x["tier"], x["reason"]
                note = "R1과 같은 보류(인구 부분집합 모형, 문헌 근거 없음)" if reason == "insufficient_basis" else ""
            fac.append({"state_code": code, "key": x["key"], "legacy": x["legacy"], "new": x["new"],
                        "r1_tier": x["tier"], "r1_reason": x["reason"], "r2_status": r2_status, "r2_reason": reason,
                        "method": r["facilities"]["method"], "gdp_basis": r["facilities"]["gdp_basis"],
                        "gdp_role": "quantity_auxiliary_only" if r["facilities"]["gdp_basis"] != "none" else "none",
                        "industry_evidence": ind["status"],
                        "evidence": [{"id": e["id"], "class": e["class"], "date": e["date"]} for e in ind["evidence"]],
                        "runtime_definition": defs.get(x["key"], []), "after": x["legacy"], "note_ko": note})
    c_block = {
        "approved_range": False,
        "new_facility_pairs": fac,
        "new_facilities_auto_selected": sum(f["r2_status"] in (ap1.TIER_MIN, ap1.TIER_JUDGE) for f in fac),
        "legacy_over_cap_pairs_untouched": r1["summary"]["fac_legacy_over_cap_pairs_untouched"],
        "legacy_over_cap_levels_untouched": r1["summary"]["fac_legacy_over_cap_levels_untouched"],
        "resources_in_scope": r1["resources"]["in_scope"],
        "resources_contract_current": r1["resources"]["contract"],
        "resources_new_application": 0,
        "resources_pr19_overlap": r1["resources"]["pr19_overlap"],
    }

    summary = {
        "schema": SCHEMA,
        "note": "Generated by tools/m46_1836_apply_preview_r2.py --write. Summary and differences only: no applicable "
                "scenario data. Nothing here is applied or read by the game.",
        "baseline": {"main_sha": baseline["main_sha"], "audit_sha": baseline["audit_sha"], "r1_sha": R1_SHA,
                     "audit_join_sha256": baseline["audit_join_sha256"], "runtime_files": baseline["runtime_files"]},
        "scope": {"play_states": len(rows), "readonly_states_excluded": r1["scope"]["readonly_states_excluded"],
                  "belgium_pilot_states_excluded": r1["scope"]["belgium_pilot_states_excluded"],
                  "mixed_base_provinces_under_play_states": r1["scope"]["mixed_base_provinces_under_play_states"],
                  "people_per_unit": ppu, "min_units": min_units},
        "population_policy": policy_rows,
        "population_status_counts": dict(sorted(st_count.items())),
        "population_holds_in_table": st_count.get("hold_unknown", 0),
        "population_holds_world": r1["summary"]["pop_hold_world"],
        "india_grid": {"states": len(india_rows),
                       "all_grid": all(x["class"] == "grid_estimate" for x in india_rows),
                       "stock_people": sum(x["stock_people"] for x in india_rows),
                       "grid_candidate_people": sum(x["candidate"] for x in india_rows),
                       "recommendation": "none_without_raw_cell_and_region_total_check"},
        "memory_b": memory_b,
        "naive_contrast": contrast,
        "facilities_resources_c": c_block,
    }
    summary["summary_sha256"] = wda.canonical_sha({k: v for k, v in summary.items() if k != "summary_sha256"})
    details = {"cohorts": cohort_res, "status_rows": status_rows}
    return summary, details


# ------------------------------------------------------------------------------------------------ file forms
def dumps(summary: dict) -> str:
    lines = ["{"]
    keys = sorted(summary)
    for i, k in enumerate(keys):
        sep = "," if i < len(keys) - 1 else ""
        lines.append(f"  {json.dumps(k)}: {json.dumps(summary[k], sort_keys=True, ensure_ascii=False)}{sep}")
    lines.append("}")
    return "\n".join(lines) + "\n"


DEC_KO = {MEMORY_B: "B 시뮬레이션", SOURCE_PENDING: "사료 대기", NO_CHANGE: "기존과 같음(변경 없음)",
          USER_JUDGMENT: "사용자 판단", NO_RECOMMENDATION: "확대 권고 없음", "hold_unknown": "보류·미상"}
CLS_KO = {"record_start_date": "1836-01-01 기록", "record_1836_year": "1836년 기록",
          "approved_year_end_proxy": "승인 연말 대용", "off_date_record_proxy": "다른 날짜 기록",
          "partial_estimate": "부분 추정", "grid_estimate": "격자 추정", "hold_unknown": "보류·미상"}


def _yn(v: bool) -> str:
    return "예" if v else "아니오"


def table(summary: dict, details: dict) -> str:
    mb, c = summary["memory_b"], summary["facilities_resources_c"]
    L = ["# ETS-M46-1836-APPLY-PREVIEW-R2-POP-ONLY — 인구 전용 미리보기 표 (자동 생성)", "",
         "`python tools/m46_1836_apply_preview_r2.py --write`로 만든다. 손으로 고치지 않는다. 적용하지 않은 미리보기이며, "
         "적용 가능한 시나리오 자료는 쓰지 않는다(요약과 차이만).", "",
         f"- 기준: main `{summary['baseline']['main_sha']}`, 감사 R4 `{summary['baseline']['audit_sha']}`, "
         f"R1 `{summary['baseline']['r1_sha']}`, 요약 `{summary['summary_sha256'][:16]}…`",
         f"- 사람/단위 {summary['scope']['people_per_unit']}, 주 최소 단위 {summary['scope']['min_units']}", "",
         "## 1. R1 최소 집합 6주의 R2 결정과 단위 기록", "",
         "| 주 | 결정 | 근거 | 원수치·후보(명) | 천 명 | R1 후보 | 원수치−R1 | 내림 단위 | 반올림(half-up) 단위 | 기존 생성기 규칙 단위 | 사용 단위 | 적용 인원 | 반올림 차 | 기존 단위 | 기존 인원 | 메모 |",
         "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for r in summary["population_policy"]:
        rec = r["rounding"]
        used = r["decision"] == MEMORY_B
        tu = f"{rec['target_units']:,}" if used else "—"
        tp = f"{rec['target_people']:,} | {rec['rounding_people']:+,}" if used else "— | —"
        L.append(f"| `{r['state_code']}` {r['name_ko']} | {DEC_KO[r['decision']]} | {r['basis']} | "
                 f"{rec['people']:,} | {rec['thousands']} | {r['r1_candidate']:,} | "
                 f"{r.get('raw_minus_r1_candidate', 0):+,} | {rec['units_floor']:,} | {rec['units_half_up']:,} | "
                 f"{rec['units_generator_rule']:,} | {tu} | {tp} | {rec['stock_units']:,} | {rec['stock_people']:,} | "
                 f"{r['note_ko']} |")
    L += ["", "출처(인용만, 원문 복사 없음): " + "; ".join(f"`{r['state_code'].split('.')[1]}` {r['source']} <{r['source_url']}>"
                                                 for r in summary["population_policy"]), "",
          "## 2. 메모리 시뮬레이션 B — 기존 코호트 비중·ID 고정, 결정론적 최대잔여", ""]
    for code, res in sorted(details["cohorts"].items()):
        if res["hold"]:
            L.append(f"- `{code}`: 보류({res['hold']})")
            continue
        L += [f"### `{code}` — 목표 {res['target_units']:,}단위, 합계 {res['after_units']:,}단위, "
              f"최대 비중 이동 {res['max_share_shift']:.6f}", "",
              f"POP 현금 합계는 그대로({res['cash_total_unchanged']:,.2f})이므로 단위당 현금은 {res['cash_per_unit_before']:.4f} → "
              f"{res['cash_per_unit_after']:.4f}로 바뀐다(사람이 늘면 1인당 현금은 준다).", "",
              "| POP ID | 직업 | 기존 단위 | B 단위 | 차이 | 기존 비중 | B 비중 |", "|---:|---|---:|---:|---:|---:|---:|"]
        for x in res["cohorts"]:
            L.append(f"| {x['pop_id']} | {x['profession']} | {x['before']:,} | {x['after']:,} | {x['after'] - x['before']:+,} | "
                     f"{x['share_before']:.6f} | {x['share_after']:.6f} |")
        L.append("")
    e = mb["effects"]
    L += ["### A·B 전 필드 비교", "",
          f"- A(stock 복제)와 stock 동일: {_yn(mb['a_equals_stock'])}. 시나리오 경로 차이 {mb['scenario_paths_changed']}개 = "
          f"지정 POP size 경로 {mb['scenario_paths_expected']}개만: {_yn(mb['scenario_only_expected_paths'])}",
          f"- 실제 로더로 만든 SimState 필드 차이: {', '.join(mb['simstate_fields_changed']) or '없음'}; 바뀐 POP ID "
          f"{len(mb['simstate_pop_ids_changed'])}개 = 지정 코호트: {_yn(mb['simstate_pop_ids_changed'] == mb['simstate_pop_ids_expected'])}",
          "- 지정 필드 불변: " + ", ".join(f"{k} {_yn(v)}" for k, v in mb["named_fields_unchanged"].items()),
          f"- 시설 개수 변화 {len(e['facility_count_changes'])}, 시설 ID 변화 주 {e['states_facility_ids_changed']}, 소유자·레벨 변화 주 "
          f"{e['states_facility_owner_or_level_changed']}, 재고 변화 주 {len(e['states_stockpiles_changed'])}, POP ID 변화 주 "
          f"{len(e['states_pop_ids_changed'])}, POP 현금 변화 주 {len(e['states_pop_cash_changed'])}, 국가 필드 변화 "
          f"{len(e['country_fields_changed'])}, 목표합 불일치 {len(e['target_sum_mismatch'])}",
          f"- 총통화 A {mb['money_a']:.4f} / B {mb['money_b']:.4f}; 상태 해시 stock `{mb['stock_state_hash'][:16]}` = A "
          f"`{mb['a_state_hash'][:16]}`, B `{mb['b_state_hash'][:16]}`", "",
          "## 3. 기존 생성기(naive B)와 코호트 방식 대비", "",
          "| 입력 | 방식 | 시설 개수 변화 | 시설 ID 변화 주 | 재고 변화 주 | POP ID 변화 주 | POP 현금 변화 주 | 국가 필드 변화 | 목표합 불일치 | 지정 POP size 밖 경로 차이 |",
          "|---|---|---|---:|---|---:|---:|---|---|---:|"]
    for name, cc in summary["naive_contrast"].items():
        for meth, label in (("naive_generator", "기존 생성기(naive B)"), ("cohort_method", "코호트 방식(B)")):
            x = cc[meth]
            fc = ", ".join(f"{f['state_code'].split('.')[1]} {f['before']}→{f['after']}" for f in x["facility_count_changes"]) or "0"
            sp = ", ".join(s.split(".")[1] for s in x["states_stockpiles_changed"]) or "0"
            mm = ", ".join(f"{k.split('.')[1]} {v:+d}" for k, v in x["target_sum_mismatch"].items()) or "0"
            cf = ", ".join(x["country_fields_changed"]) or "0"
            L.append(f"| {name} | {label} | {fc} | {x['states_facility_ids_changed']} | {sp} | {len(x['states_pop_ids_changed'])} | "
                     f"{len(x['states_pop_cash_changed'])} | {cf} | {mm} | {x['paths_changed_outside_target_pop_sizes']} |")
    L += ["", "## 4. C — 시설·자원(승인 범위 밖, 비교만)", "",
          "| 주 | 시설 | 기존 | 신규 후보 | R1 | R2 | 사유 | 근거 방법 | GDP 역할 | 산업 근거 | 현 정의(레벨당) |",
          "|---|---|---:|---:|---|---|---|---|---|---|---|"]
    for f in c["new_facility_pairs"]:
        d = "; ".join(f"{x['name']}: 투입 {x['inputs_per_level']} → 산출 {x['outputs_per_level']}" for x in f["runtime_definition"])
        ev = ", ".join(f"{e['id']} {e['class']} {e['date']}" for e in f["evidence"])
        L.append(f"| `{f['state_code']}` | {f['key'].split('.')[-1]} | {f['legacy']} | {f['new']} | {f['r1_tier']} | "
                 f"{f['r2_status']} | {f['r2_reason']} | {f['method']} | {f['gdp_role']} | {f['industry_evidence']}: {ev} | {d} |")
    L += [""] + [f"- `{f['state_code']}` {f['key'].split('.')[-1]}: {f['note_ko']}" for f in c["new_facility_pairs"] if f["note_ko"]]
    L += [f"- 신규 시설 자동 선택 {c['new_facilities_auto_selected']}쌍. 기존 상한 초과 {c['legacy_over_cap_pairs_untouched']}쌍"
          f"({c['legacy_over_cap_levels_untouched']:,}수준)은 그대로.",
          f"- #19 광상 {len(c['resources_in_scope'])}개는 현행 계약대로 표시만, 새 적용 {c['resources_new_application']}: "
          + ", ".join(f"{d['deposit_id']}({d['status']})" for d in c["resources_in_scope"]), "",
          "## 5. 178주 인구 상태", "",
          f"상태별 수: " + ", ".join(f"{DEC_KO.get(k, k)} {v}" for k, v in summary["population_status_counts"].items())
          + f". 표 안 보류·미상 {summary['population_holds_in_table']}, 세계 {summary['population_holds_world']}. "
          f"인도 {summary['india_grid']['states']}주는 모두 격자 추정이며 원 셀·권역 총량 대조 전에는 확대를 권고하지 않는다.", "",
          "| # | 지역 | 주 코드 | 이름 | 분류 | 기존 | 후보 | R1 단계 | R2 상태 | 인도 |", "|---:|---|---|---|---|---:|---:|---|---|---|"]
    for i, r in enumerate(details["status_rows"], 1):
        L.append(f"| {i} | {r['team']} | `{r['state_code']}` | {r['name_ko']} | {CLS_KO[r['class']]} | {r['stock_people']:,} | "
                 f"{r['candidate']:,} | {r['r1_tier']} | {DEC_KO[r['r2_status']]} | {'예' if r['india'] else ''} |")
    return "\n".join(L) + "\n"


def _norm(text: str) -> str:
    """Line endings ignored (a Windows checkout may turn LF into CRLF)."""
    return text.replace("\r\n", "\n")


def check(root: Path = ROOT) -> list[str]:
    try:
        summary, details = build_summary(root)
    except Exception as exc:  # noqa: BLE001  (any input problem is reported, never a traceback)
        return [f"{type(exc).__name__}: {exc}"]
    out = []
    try:
        committed = _norm((root / SUMMARY_PATH).read_bytes().decode("utf-8"))
        if json.loads(committed) != json.loads(dumps(summary)):
            out.append("커밋된 R2 요약이 지금 입력으로 다시 만든 결과와 다릅니다")
    except (OSError, ValueError) as exc:
        out.append(f"{SUMMARY_PATH}: {exc}")
    try:
        if _norm((root / TABLE_PATH).read_bytes().decode("utf-8")) != table(summary, details):
            out.append("커밋된 R2 표가 다시 만든 표와 다릅니다")
    except (OSError, ValueError) as exc:
        out.append(f"{TABLE_PATH}: {exc}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true", help="rebuild the R2 summary JSON and table")
    args = ap.parse_args(argv)
    if args.write:
        summary, details = build_summary(ROOT)
        (ROOT / SUMMARY_PATH).write_text(dumps(summary), encoding="utf-8", newline="\n")
        (ROOT / TABLE_PATH).write_text(table(summary, details), encoding="utf-8", newline="\n")
        print(f"wrote {SUMMARY_PATH} and {TABLE_PATH} summary_sha256={summary['summary_sha256']}")
        return 0
    problems = check(ROOT)
    for p in problems:
        print(f"오류: {p}")
    if not problems:
        print("OK: R2 summary and table match")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
