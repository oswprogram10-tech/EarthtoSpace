"""ETS-M46-1836-APPLY-PREVIEW-R1: offline preview of applying the audited 1836 data to the stock 1836 start.

Read-only comparison tool. It applies nothing: no scenario, loader, default, save, market or runtime file is
written or read by the game. It rebuilds the reviewed world-state join (tools/m46_world_data_audit.py, audit R4)
and checks it is the committed one. It checks that the runtime initial files are the ones on origin/main
(data/history/1836/apply_preview/baseline.json). Then, for the 178 play states of the stock 1836 scenario only
(matched by permanent state UID and the scenario's code and revision), it shows before / after / difference /
hold reason:

* population: the running start value (scenario units x people per unit; it equals the legacy estimate), the
  audited candidate and its class, kept apart and never summed. The minimal tier applies only dated 1836 records
  and the approved Bourbon year-end proxy. Records of another date, partial estimates and grid estimates need the
  user's judgement. A hold keeps the running value: never 0;
* facilities: a new level (R2 candidate + R3 delta, counted once) is recommended only on a national-GDP basis with
  no documentary 1836 evidence in the state and only when existing stock + new <= 10 per facility type. Maddison
  1836 GDP is in the minimal tier, an adjacent-year GDP needs the user's judgement. Documentary-first,
  insufficient-basis and ledger-missing pairs are held. New over-cap pairs go to a separate list. The legacy
  over-cap pairs are never touched;
* resources: the 12 sourced deposit rows that the opt-in #19 pilot already reads (producing / known undeveloped /
  hidden after the start; no row = unknown), with the application contract and an overlap check against #19.

    python tools/m46_1836_apply_preview.py            # check: committed preview == rebuilt preview
    python tools/m46_1836_apply_preview.py --write    # rebuild the preview JSON and the 178-row table
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PREVIEW_DIR = Path("data/history/1836/apply_preview")
BASELINE_PATH = PREVIEW_DIR / "baseline.json"
PREVIEW_PATH = PREVIEW_DIR / "apply_preview_1836_r1.json"
TABLE_PATH = Path("docs/m46_1836_apply_preview_r1_table.md")
SCHEMA = "ets.m46.1836_apply_preview.v1"
BASELINE_SCHEMA = "ets.m46.1836_apply_preview_baseline.v1"
FACILITY_CAP = 10

TIER_MIN, TIER_JUDGE, TIER_HOLD = "minimal", "user_judgment", "hold"
POP_MIN_CLASSES = ("record_start_date", "record_1836_year", "approved_year_end_proxy")
POP_JUDGE_CLASSES = ("off_date_record_proxy", "partial_estimate", "grid_estimate")
POP_HOLD_CLASSES = ("hold_unknown", "evidenced_zero")  # a zero is never filled in a preview either
GDP_METHODS = ("MPD_1836", "MPD_NEAR")
GDP_START_YEAR = 1836

RESOURCE_CONTRACT = (
    "기존 #19 모듈(game/history/resource_discovery.py)과 공식 파일(data/history/1836/resource_deposits.json)을 그대로 "
    "쓴다. 광상 행을 새로 만들거나 시나리오 재고·건물·생산에 따로 넣지 않는다(중복 등록 금지)",
    "생산 중(producing): 시작 때 표시. 기존 시나리오 생산·건물은 그대로 두고, 광상 때문에 새로 만들지 않는다",
    "알려졌지만 미개발(known_undeveloped): 시작 때 표시만 한다. 시설·재고·생산·돈을 만들지 않는다",
    "숨은 광상(hidden_post_start): 시작 때 숨긴다. 게임 연도마다 한 번만 판정하고(시작 연도 제외), "
    "u(seed, 연도, deposit_id) < annual_probability 해시 판정을 쓴다. RNG 스트림은 읽지 않으며, 불러오기 후 다시 뽑지 않는다",
    "미상(unknown, 행 없음): 표시·판정·생성하지 않는다. 0으로 쓰지 않는다",
    "수량(amount)은 null을 유지한다(미상은 0이 아님). 정수 수량이 생기면 이전되는 땅 면적 비례로 나누고, "
    "최대 나머지 방식으로 합계를 보존한다(tools/m46_world_data_audit.py split_by_land_area)",
    "켜는 방법은 #19와 같은 opt-in(ETS_M46_RESOURCE_DISCOVERY=1)뿐이다. 기본 OFF와 1836/1957/2035 저장은 바이트 그대로다",
)

ROLLBACK = (
    "이번 R1은 아무것도 적용하지 않는다. 되돌릴 운영 데이터 변경이 없다(구동 초기값 3개 파일의 해시가 main과 같음)",
    "앞으로 적용할 때는 별도 브랜치·별도 시나리오 파일이나 opt-in 플래그로만 한다. stock data/scenario_1836.json 기본값은 "
    "적용 승인 전까지 그대로 둔다",
    "적용 커밋은 인구·시설·자원 항목마다 따로 만든다. 문제가 생기면 그 커밋 하나를 git revert로 되돌린다",
    "되돌린 뒤에는 baseline.json의 runtime_files 해시와 OFF 지문(1836·1957·2035 시작·저장·4주 뒤)이 main과 같은지 확인한다",
    "적용판 저장은 실험 봉투에만 둔다. 기존 저장은 읽기·쓰기 모두 바꾸지 않는다. 롤백 후 실험 저장은 열리지 않는 것이 정상이다",
)


class PreviewError(Exception):
    """An input is not the reviewed / runtime one."""


def _audit():
    from game.core.engine import SimulationCore  # noqa: F401  (load the engine first: avoids the tech import cycle)

    spec = importlib.util.spec_from_file_location("m46_world_data_audit", ROOT / "tools" / "m46_world_data_audit.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------------ rules
def units_for(people: int, ppu: int) -> int:
    """Scenario population units for a people count: nearest unit, halves up, at least 1 for a positive count."""
    if people <= 0:
        raise ValueError("a population to apply must be >= 1 (never 0)")
    return max(1, (people + ppu // 2) // ppu)


def population_tier(cls: str, screen_fail: bool) -> tuple[str, str | None]:
    """(tier, reason). Minimal = dated 1836 record or the approved year-end proxy without a screen failure."""
    if cls in POP_HOLD_CLASSES:
        return TIER_HOLD, cls
    if cls in POP_MIN_CLASSES:
        return (TIER_JUDGE, "screen_fail") if screen_fail else (TIER_MIN, None)
    if cls in POP_JUDGE_CLASSES:
        return TIER_JUDGE, cls
    raise PreviewError(f"알 수 없는 인구 분류 {cls}")


def facility_tier(legacy: int, r2: int, r3: int, method: str, gdp_year: int | None,
                  documentary_state: bool) -> tuple[str, str | None]:
    """(tier, reason) for a new level on one state x facility type. Order: cap first (a new over-cap pair is
    listed apart), then the basis: R2 levels without their ledger row, population/land models, documentary
    evidence in the state (documentary first) are held; 1836 GDP is minimal, adjacent-year GDP is user judgement."""
    new = r2 + r3
    if new <= 0:
        raise ValueError("no new level")
    if legacy + new > FACILITY_CAP:
        return "new_over_cap", "legacy_plus_new_over_10"
    if r2 > 0:
        return TIER_HOLD, "ledger_missing"
    if method not in GDP_METHODS:
        return TIER_HOLD, "insufficient_basis"
    if documentary_state:
        return TIER_HOLD, "documentary_first"
    if gdp_year == GDP_START_YEAR and method == "MPD_1836":
        return TIER_MIN, None
    return TIER_JUDGE, f"gdp_adjacent_year_{gdp_year}"


def gdp_basis(method: str, gdp_year: int | None) -> str:
    if method == "MPD_1836" and gdp_year == GDP_START_YEAR:
        return "gdp_1836"
    if method in GDP_METHODS:
        return f"gdp_adjacent_{gdp_year}"
    return "none"


# ------------------------------------------------------------------------------------------------ build
def load(root: Path = ROOT) -> tuple[Any, dict, dict, dict]:
    """(audit module, audit inputs, rebuilt join, baseline). Refuses a join that is not the committed reviewed one
    or runtime files that are not the ones on main."""
    wda = _audit()
    baseline = json.loads((root / BASELINE_PATH).read_text(encoding="utf-8"))
    if baseline.get("schema") != BASELINE_SCHEMA:
        raise PreviewError(f"{BASELINE_PATH}: schema가 {BASELINE_SCHEMA}가 아닙니다")
    problems = wda.check(root)
    if problems:
        raise PreviewError("감사 결합표가 최신이 아닙니다: " + "; ".join(problems))
    inputs = wda.load_inputs(root)
    join = wda.build_join(inputs)
    if join["join_sha256"] != baseline["audit_join_sha256"]:
        raise PreviewError(f"감사 결합표 {join['join_sha256']}가 검수 통과 R4 {baseline['audit_join_sha256']}가 아닙니다")
    for rel, want in baseline["runtime_files"].items():
        got = wda.canonical_sha(json.loads((root / rel).read_text(encoding="utf-8")))
        if got != want:
            raise PreviewError(f"{rel}: 구동 초기값이 main {baseline['main_sha'][:7]}의 것과 다릅니다")
    return wda, inputs, join, baseline


def build_preview(wda: Any, inputs: dict, join: dict, baseline: dict) -> dict:
    from game.history import resource_discovery as rd

    ppu = int(inputs["countries"]["people_per_unit"])
    scen_codes = {str(r["code"]) for r in inputs["scenario"]["regions"]}
    rows_all = join["rows"]
    play = [r for r in rows_all if r["link"] == wda.LINK_GAME]
    if {r["state_code"] for r in play} != scen_codes or len(play) != 178:
        raise PreviewError("플레이 주와 stock 1836 시나리오 지역이 UID·코드로 맞지 않습니다")
    bel_codes = sorted(s["code"] for s in inputs["belgium"]["states"])
    # mixed base provinces: under the play states vs elsewhere (Belgium etc.)
    unit_of = wda._unit_of_piece(inputs)
    base_units: dict[int, set] = {}
    for p, b in inputs["parent"].items():
        if p in unit_of:
            base_units.setdefault(b, set()).add(unit_of[p])
    mixed = {b for b, u in base_units.items() if len(u) > 1}
    states = {s["state_uid"]: s for s in wda.state_table(inputs)}
    play_bases = {inputs["parent"][p] for r in play for p in states[r["state_uid"]]["piece_uids"]}
    rp = inputs["scenario"].get("geography", {}).get("region_provinces", {})
    claimed_mixed = sorted({b for bs in rp.values() for b in bs if b in mixed})

    out_rows, fac_lists = [], {"minimal": [], "user_judgment": [], "hold": [], "new_over_cap": []}
    legacy_over = []
    for r in play:
        p, ind = r["population"], r["industry"]
        cand = p["candidate"]
        before = p["sim_activation"]["people"]
        legacy = p["legacy_estimate"]["value"] if p["legacy_estimate"] else None
        cls = p["status"]
        tier, reason = population_tier(cls, bool(cand["screen_fail"]))
        value = cand["value"]
        if tier == TIER_HOLD or value is None:
            min_people = exp_people = before
        else:
            applied = units_for(value, ppu) * ppu
            min_people = applied if tier == TIER_MIN else before
            exp_people = applied
        pop = {"before_people": before, "before_units": p["sim_activation"]["units"], "legacy_estimate": legacy,
               "candidate": value, "class": cls, "coverage_status": cand["coverage_status"], "date": cand["date"],
               "confidence": cand["confidence"], "screen_fail": cand["screen_fail"], "tier": tier,
               "reason": reason, "after_minimal": min_people, "diff_minimal": min_people - before,
               "after_expanded": exp_people, "diff_expanded": exp_people - before,
               "rounding": (exp_people - value) if (value is not None and tier != TIER_HOLD) else None,
               "recorded_row": ({"value": p["recorded"]["value"], "date": p["recorded"]["date"],
                                 "proxy_for_start": p["recorded"]["proxy_for_start"]} if p["recorded"] else None),
               "candidate_ref": cand["ref"]}
        fac = ind["facilities"]
        doc = ind["status"] == "documentary_1836"
        pairs = []
        for k in fac["keys"]:
            if k["legacy_over_cap_flag"]:
                legacy_over.append({"state_code": r["state_code"], "key": k["key"], "legacy": k["legacy"]})
            if not k["new"]:
                continue
            ft, fr = facility_tier(k["legacy"], k["r2"], k["r3"], fac["method"], fac["gdp_year"], doc)
            item = {"key": k["key"], "legacy": k["legacy"], "r2": k["r2"], "r3": k["r3"], "new": k["new"],
                    "tier": ft, "reason": fr,
                    "after_if_applied": k["legacy"] + k["new"] if ft in (TIER_MIN, TIER_JUDGE) else k["legacy"],
                    "ref": k["ref"]}
            pairs.append(item)
            fac_lists["new_over_cap" if ft == "new_over_cap" else ft].append(
                {"state_code": r["state_code"], **{x: item[x] for x in ("key", "legacy", "new", "reason")}})
        res = [{"deposit_id": d["deposit_id"], "status": d["status"], "resource": d["resource"],
                "display_at_start": d["status"] in (rd.PRODUCING, rd.KNOWN),
                "creates_facility_stock_or_output": False, "amount": d["amount"]}
               for d in r["resources"]["deposits"]]
        out_rows.append({
            "state_uid": r["state_uid"], "state_code": r["state_code"], "team": r["team"], "name_ko": r["name_ko"],
            "population": pop,
            "facilities": {"method": fac["method"], "gdp_basis": gdp_basis(fac["method"], fac["gdp_year"]),
                           "industry_evidence": ind["status"], "new_pairs": pairs,
                           "legacy_over_cap_untouched": ind["legacy_over_cap"],
                           "legacy_levels": ind["legacy_sim_levels"]},
            "resources": res})

    # resources: the official file (#19) vs the join; in scope = parts on play states
    official = inputs["resources"]
    norm = rd.normalize(official)
    in_scope, out_scope = [], []
    for d in official["deposits"]:
        codes = [pt["state_code"] for pt in d["parts"]]
        links = {states[pt["state_uid"]]["link"] for pt in d["parts"]}
        entry = {"deposit_id": d["deposit_id"], "status": d["status"], "resource": d["resource"],
                 "state_codes": codes, "amount": d.get("amount"),
                 "annual_probability": (d.get("discovery") or {}).get("annual_probability")}
        (in_scope if links == {wda.LINK_GAME} else out_scope).append(entry)
    join_dep = {dd["deposit_id"]: (rr["state_code"], dd) for rr in rows_all for dd in rr["resources"]["deposits"]}
    join_ids = sorted(dd["deposit_id"] for rr in rows_all for dd in rr["resources"]["deposits"])
    mismatch = []
    for did, d in sorted(norm.items()):
        parts = {pt["state_code"]: pt for pt in d["parts"]}
        jd = join_dep.get(did)
        if jd is None or jd[0] not in parts or jd[1]["status"] != d["status"] \
                or jd[1]["amount"] != d["amount"] or jd[1]["share"] != parts[jd[0]]["share"] or len(parts) != 1:
            mismatch.append(did)
    overlap = {
        "pr19_module": "game/history/resource_discovery.py (opt-in ETS_M46_RESOURCE_DISCOVERY)",
        "pr19_data_file": "data/history/1836/resource_deposits.json",
        "pr19_data_rows": len(official["deposits"]),
        "pr19_contract_errors": rd.contract_errors(official),
        "pr19_normalized_deposits": len(norm),
        "preview_rows_same_ids_as_pr19": sorted(d["deposit_id"] for d in official["deposits"]) == join_ids,
        "preview_rows_differing_from_pr19": mismatch,
        "new_rows_added_by_preview": 0,
        "duplicate_deposit_ids": sorted(i for i, n in Counter(join_ids).items() if n > 1),
        "scenario_resource_keys": sorted(k for k in inputs["scenario"] if "resource" in k or "deposit" in k)}

    pop_t = Counter(x["population"]["tier"] for x in out_rows)
    pop_c = Counter(x["population"]["class"] for x in out_rows)
    world_hold = sum(r["population"]["status"] == "hold_unknown" for r in rows_all)
    play_hold = sum(x["population"]["class"] == "hold_unknown" for x in out_rows)
    summary = {
        "play_states": len(out_rows), "readonly_excluded": sum(r["link"] == wda.LINK_READONLY for r in rows_all),
        "world_states": len(rows_all),
        "pop_before_total": sum(x["population"]["before_people"] for x in out_rows),
        "pop_after_minimal_total": sum(x["population"]["after_minimal"] for x in out_rows),
        "pop_after_expanded_total": sum(x["population"]["after_expanded"] for x in out_rows),
        "pop_tiers": {t: pop_t[t] for t in (TIER_MIN, TIER_JUDGE, TIER_HOLD)},
        "pop_classes": dict(sorted(pop_c.items())),
        "pop_expanded_diff_by_class": {c: sum(x["population"]["diff_expanded"] for x in out_rows
                                              if x["population"]["class"] == c) for c in sorted(pop_c)},
        "pop_minimal_states_changed": sum(x["population"]["diff_minimal"] != 0 for x in out_rows),
        "pop_expanded_states_changed": sum(x["population"]["diff_expanded"] != 0 for x in out_rows),
        "pop_hold_in_play": play_hold, "pop_hold_world": world_hold,
        "pop_after_zero_states": sum(x["population"]["after_expanded"] <= 0 for x in out_rows),
        "fac_gdp_basis_states": dict(sorted(Counter(x["facilities"]["gdp_basis"] for x in out_rows).items())),
        "fac_pairs": {k: len(v) for k, v in fac_lists.items()},
        "fac_levels": {k: sum(i["new"] for i in v) for k, v in fac_lists.items()},
        "fac_legacy_over_cap_pairs_untouched": len(legacy_over),
        "fac_legacy_over_cap_levels_untouched": sum(i["legacy"] for i in legacy_over),
        "res_in_scope": dict(sorted(Counter(d["status"] for d in in_scope).items())),
        "res_in_scope_states": len({c for d in in_scope for c in d["state_codes"]}),
        "res_unknown_play_states": sum(not x["resources"] for x in out_rows),
        "res_out_of_scope_readonly": len(out_scope)}
    preview = {
        "schema": SCHEMA,
        "note": "Generated by tools/m46_1836_apply_preview.py --write. Do not edit by hand. Offline preview only: "
                "nothing is applied, the game does not read this file. after_* values are what an application "
                "would set; candidate and running values are separate and never summed.",
        "baseline": {"main_sha": baseline["main_sha"], "audit_sha": baseline["audit_sha"],
                     "audit_join_sha256": join["join_sha256"], "runtime_files": baseline["runtime_files"]},
        "scope": {"play_states": len(out_rows), "readonly_states_excluded": summary["readonly_excluded"],
                  "belgium_pilot_states_excluded": bel_codes,
                  "mixed_base_provinces_total": len(mixed),
                  "mixed_base_provinces_under_play_states": len(play_bases & mixed),
                  "mixed_base_provinces_claimed_by_stock_regions": claimed_mixed,
                  "belgium_mixed_bases": [b["base_uid"] for b in join["belgium_parents"] if b["mixed"]],
                  "people_per_unit": ppu,
                  "world_population_holds_outside_play": sorted(
                      r["state_code"] for r in rows_all
                      if r["population"]["status"] == "hold_unknown" and r["link"] != wda.LINK_GAME)},
        "summary": summary,
        "facility_lists": fac_lists,
        "legacy_over_cap_untouched": legacy_over,
        "resources": {"in_scope": in_scope, "out_of_scope_readonly": out_scope, "pr19_overlap": overlap,
                      "contract": list(RESOURCE_CONTRACT)},
        "rollback": list(ROLLBACK),
        "rows": out_rows}
    preview["preview_sha256"] = wda.canonical_sha({k: v for k, v in preview.items() if k != "preview_sha256"})
    return preview


# ------------------------------------------------------------------------------------------------ file forms
def dumps(preview: dict) -> str:
    head = {k: v for k, v in preview.items() if k != "rows"}
    lines = ["{"]
    for k in sorted(head):
        lines.append(f"  {json.dumps(k)}: {json.dumps(head[k], sort_keys=True, ensure_ascii=False)},")
    lines.append('  "rows": [')
    lines.append(",\n".join(f"    {json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(',', ':'))}"
                            for r in preview["rows"]))
    lines += ["  ]", "}"]
    return "\n".join(lines) + "\n"


POP_KO = {"record_start_date": "1836-01-01 기록", "record_1836_year": "1836년 기록",
          "approved_year_end_proxy": "승인 연말 대용", "off_date_record_proxy": "다른 날짜 기록",
          "partial_estimate": "부분 추정", "grid_estimate": "격자 추정", "hold_unknown": "보류·미상",
          "evidenced_zero": "근거 있는 0"}
TIER_KO = {TIER_MIN: "최소", TIER_JUDGE: "판단", TIER_HOLD: "보류", "new_over_cap": "신규 초과"}
REASON_KO = {"off_date_record_proxy": "다른 날짜 기록", "partial_estimate": "부분 추정", "grid_estimate": "격자 추정",
             "screen_fail": "선별 실패", "hold_unknown": "보류·미상", "ledger_missing": "원장 누락",
             "insufficient_basis": "근거 부족(인구 모형)", "documentary_first": "문헌 우선",
             "legacy_plus_new_over_10": "기존+신규 10 초과"}


def _reason(r: str | None) -> str:
    if r is None:
        return ""
    if r.startswith("gdp_adjacent_year_"):
        return f"인접 연도 GDP({r.rsplit('_', 1)[1]})"
    return REASON_KO.get(r, r)


def table(preview: dict) -> str:
    s = preview["summary"]
    lines = ["# ETS-M46-1836-APPLY-PREVIEW-R1 — 178주 적용 전후 표 (자동 생성)", "",
             "`python tools/m46_1836_apply_preview.py --write`로 만든다. 손으로 고치지 않는다. 적용하지 않은 미리보기다.", "",
             f"- 기준: main `{preview['baseline']['main_sha']}`, 감사 R4 `{preview['baseline']['audit_sha']}`, "
             f"결합표 `{preview['baseline']['audit_join_sha256'][:16]}…`, preview `{preview['preview_sha256'][:16]}…`",
             f"- 인구 합계(178주): 기존 {s['pop_before_total']:,} → 최소 적용 {s['pop_after_minimal_total']:,} "
             f"({s['pop_after_minimal_total'] - s['pop_before_total']:+,}) → 확대 {s['pop_after_expanded_total']:,} "
             f"({s['pop_after_expanded_total'] - s['pop_before_total']:+,}). 합계는 참고용이고, 판단은 주별로 한다.",
             f"- 인구 단계: 최소 {s['pop_tiers'][TIER_MIN]} · 판단 {s['pop_tiers'][TIER_JUDGE]} · "
             f"보류 {s['pop_tiers'][TIER_HOLD]} (178주 안 보류·미상 {s['pop_hold_in_play']}, 세계 전체 {s['pop_hold_world']})",
             "- 확대 차이(분류별): " + ", ".join(f"{POP_KO[c]} {v:+,}" for c, v in s["pop_expanded_diff_by_class"].items())
             + f". 시설 신규: 최소 {s['fac_pairs'][TIER_MIN]}쌍 · 판단 {s['fac_pairs'][TIER_JUDGE]}쌍 · 보류 {s['fac_pairs'][TIER_HOLD]}쌍 · "
             f"신규 초과 {s['fac_pairs']['new_over_cap']}쌍. 기존 초과 {s['fac_legacy_over_cap_pairs_untouched']}쌍은 그대로 둔다.",
             "- 열: 기존 = 지금 게임 시작값(단위×10, 기존 추정과 같음). 후보 = 감사 인구 후보. 최소/확대 후 = 적용 시 값(단위 반올림). "
             "시설 = 신규 후보(키:기존+신규→단계). 자원 = 광상 상태.", "",
             "| # | 지역 | 주 코드 | 이름 | 기존 | 후보 | 분류 | 단계 | 최소 후 | 최소 차이 | 확대 후 | 확대 차이 | 시설 신규 | 기존 초과(그대로) | 자원 | 사유 |",
             "|---:|---|---|---|---:|---:|---|---|---:|---:|---:|---:|---|---:|---|---|"]
    for i, r in enumerate(preview["rows"], 1):
        p, f = r["population"], r["facilities"]
        fac = "; ".join(f"{x['key'].split('.')[-1]}:{x['legacy']}+{x['new']}→{TIER_KO[x['tier']]}"
                        + (f"({_reason(x['reason'])})" if x["reason"] else "") for x in f["new_pairs"])
        res = ", ".join(f"{d['deposit_id'].replace('ets36_', '')}({d['status']})" for d in r["resources"])
        reasons = [_reason(p["reason"])] if p["reason"] else []
        lines.append(
            f"| {i} | {r['team']} | `{r['state_code']}` | {r['name_ko']} | {p['before_people']:,} | "
            f"{p['candidate']:,} | {POP_KO[p['class']]} | {TIER_KO[p['tier']]} | {p['after_minimal']:,} | "
            f"{p['diff_minimal']:+,} | {p['after_expanded']:,} | {p['diff_expanded']:+,} | {fac} | "
            f"{len(f['legacy_over_cap_untouched'])} | {res} | {', '.join(reasons)} |")
    return "\n".join(lines) + "\n"


def check(root: Path = ROOT) -> list[str]:
    try:
        preview = build_preview(*load(root))
    except PreviewError as exc:
        return [str(exc)]
    out = []
    try:
        committed = (root / PREVIEW_PATH).read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{PREVIEW_PATH}: 읽을 수 없습니다({exc})"]
    if json.loads(committed) != json.loads(dumps(preview)):
        out.append("커밋된 미리보기가 지금 입력으로 다시 만든 결과와 다릅니다")
    try:
        if (root / TABLE_PATH).read_text(encoding="utf-8") != table(preview):
            out.append("커밋된 178주 표가 다시 만든 표와 다릅니다")
    except OSError as exc:
        out.append(f"{TABLE_PATH}: 읽을 수 없습니다({exc})")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true", help="rebuild the preview JSON and the 178-row table")
    args = ap.parse_args(argv)
    if args.write:
        preview = build_preview(*load(ROOT))
        (ROOT / PREVIEW_PATH).write_text(dumps(preview), encoding="utf-8", newline="\n")
        (ROOT / TABLE_PATH).write_text(table(preview), encoding="utf-8", newline="\n")
        print(f"wrote {PREVIEW_PATH} and {TABLE_PATH} preview_sha256={preview['preview_sha256']}")
        print(json.dumps(preview["summary"], ensure_ascii=False, indent=1))
        return 0
    problems = check(ROOT)
    for p in problems:
        print(f"오류: {p}")
    if not problems:
        print("OK: 178 play states, preview matches")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
