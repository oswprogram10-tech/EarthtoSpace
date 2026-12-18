"""ETS-M43-A: offline technology registry pilot report (124 design rows / 20 runtime techs / 3 scenarios).

Reads the two data files, validates them, measures runtime effects on a real loaded state and records, for every
starting country of 1836 / 1957 / 2035 through the real loader: owned techs, techs researchable now (the engine's
own rule), owned techs with a real game effect, missions open now, the AI's next pick, and how many canon rows are
unsupported. Changes nothing in the game. Writes <out>/m43_tech_registry.json and <out>/m43_tech_registry.md.

    .venv\\Scripts\\python tools/m43_tech_registry_report.py --out <folder>
Exit 0 = both data files valid, every claimed effect matches the measurement, every unconnected helper is recorded
apart (not as an effect), and the weekly settlement does not read the propulsion tier the crosswalk calls UI only.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game import tech_design_registry as R  # noqa: E402

TRACK_KO = {"production": "산업", "military": "우주·군사", "society": "사회"}
CLASS_KO = {"CONFIRMED_SAME": "확정 동일", "CANDIDATE": "후보", "ONE_TO_MANY": "1:N", "MANY_TO_ONE": "N:1",
            "DESIGN_ONLY": "설계만", "RUNTIME_ONLY": "기존 전용"}
STATUS_KO = {"ACTIVE": "실효", "PREREQ_ONLY": "선행 전용", "NONE": "효과 없음"}
SCOPE_KO = {"SIM": "실행", "AI": "AI", "UI_DISPLAY": "화면 표시"}


def build() -> dict:
    reg, cw = R.load_registry(), R.load_crosswalk()
    probe = R.runtime_effect_probe()
    mismatch = {e["slot"]: {"claimed": sorted(e["runtime_effects"]), "measured": sorted(probe[e["slot"]])}
                for e in cw["runtime"] if set(e["runtime_effects"]) != probe[e["slot"]]}
    unwired = R.unwired_helper_probe()
    for e in cw["runtime"]:
        claimed = {h["kind"]: float(h["value_when_owned"]) for h in e.get("unwired_helpers", [])}
        if claimed != unwired[e["slot"]]:
            mismatch.setdefault(e["slot"], {})["unwired_helpers"] = {"claimed": claimed, "measured": unwired[e["slot"]]}
    prop = R.propulsion_paths()
    if prop["settlement_reads_tech"] and cw["effect_kind_paths"]["propulsion_tier"]["scope"] == "UI_DISPLAY":
        mismatch["propulsion_tier"] = {"claimed": "UI_DISPLAY", "measured": prop}
    return {
        "registry_errors": R.validate_registry(reg), "crosswalk_errors": R.validate_crosswalk(cw, reg),
        "effect_mismatch": mismatch, "counts": R.summary_counts(cw, reg),
        "literal_tech_slots_in_code": sorted(R._literal_gate_indices()["all"]),
        "effect_kind_paths": cw["effect_kind_paths"], "propulsion_paths": prop,
        "design_rows": [dict(r, **R.design_row_classes(cw, reg)[r["review_key"]]) for r in reg["rows"]],
        "runtime": cw["runtime"],
        "scenarios": [R.scenario_report(s) for s in R.SCENARIOS],
    }


def markdown(rep: dict) -> str:
    out = ["# M4-3A 기술 등록부 파일럿 — 자동 기록", "",
           f"- 등록부 오류 {len(rep['registry_errors'])}, 대조표 오류 {len(rep['crosswalk_errors'])}, "
           f"효과 측정 불일치 {len(rep['effect_mismatch'])}",
           f"- 런타임 분류: " + ", ".join(f"{CLASS_KO[k]} {v}" for k, v in rep["counts"]["runtime_by_class"].items()),
           f"- 설계 124행 분류: " + ", ".join(f"{CLASS_KO[k]} {v}" for k, v in rep["counts"]["design_by_class"].items()),
           f"- 런타임 효과: " + ", ".join(f"{STATUS_KO[k]} {v}" for k, v in rep["counts"]["runtime_by_effect_status"].items()),
           "", "## 런타임 20종 ↔ 설계 행", "",
           "| 슬롯 | 런타임 ID | 이름 | Era | 분류 | 설계 후보(임시 검토키) | 실제 효과 | 비고 |", "|---|---|---|---|---|---|---|---|"]
    for e in rep["runtime"]:
        cands = "<br>".join(f"{c['name_ko']} (`{c['review_key']}`): {c['basis_ko']}" for c in e["design_candidates"])
        helpers = "".join(f"<br>미연결 보조 계산: {h['kind']} x{h['value_when_owned']:.2f}" for h in e.get("unwired_helpers", []))
        out.append(f"| {e['slot']} | `{e['runtime_id']}` | {e['name_ko']} | {e['era']} | {CLASS_KO[e['class']]} | {cands} | "
                   f"{STATUS_KO[e['runtime_effect_status']]}: {_eff(rep, e['runtime_effects'])}{helpers} | {e['note_ko']} |")
    pp = rep["propulsion_paths"]
    out += ["", "## 효과 종류별 작동 경로", "", "| 효과 | 경로 | 위치 |", "|---|---|---|"]
    for k, v in rep["effect_kind_paths"].items():
        out.append(f"| {k} | {SCOPE_KO[v['scope']]} | {v['where_ko']} |")
    out += ["", "### 추진 단계: 화면 표시와 주간 정산 구분(소스 검사)", "",
            f"- 화면 표시 경로에서 추진 단계를 읽는 곳: {', '.join(pp['ui_display']) or '없음'}",
            f"- 경로 헬퍼 compute_multihop_path가 읽는 곳: {', '.join(pp['path_helper']['reads_tier_at']) or '없음'}; "
            f"게임 경로 호출: {', '.join(pp['path_helper']['game_callers']) or '없음'}",
            "- 주간 운송비·교역 정산의 추진 계수: " + "; ".join(f"{c['at']} 기본 {c['base_mult']}·진폭 {c['swing_amp']}" for c in pp["settlement"]),
            f"- 정산이 기술을 읽음: {'예' if pp['settlement_reads_tech'] else '아니요'} → 정산 효과: "
            f"{rep['effect_kind_paths']['propulsion_tier']['settlement']}(확인되지 않음)"]
    out += ["", "## 설계 124행", "", "| 임시 검토키 | Era | 분야 | 표시명 | 출처 | §5.5 번호 | 분류 | 런타임 슬롯 |",
            "|---|---|---|---|---|---|---|---|"]
    for r in rep["design_rows"]:
        out.append(f"| `{r['review_key']}` | {r['era']} | {TRACK_KO[r['track']]} | {r['name_ko']} | §{r['source_section']} | "
                   f"{r['v36_military_addition'] or ''} | {CLASS_KO[r['class']]} | {', '.join(map(str, r['runtime_slots']))} |")
    for s in rep["scenarios"]:
        out += ["", f"## {s['scenario_id']} (Era {s['era']}, {s['start_year']}년, 최전선 비용 배율 {s['frontier_cost_mult']})", "",
                f"설계 행 중 이 시대까지 {s['design_rows_up_to_era']}행, 그중 런타임 없음(미지원) {s['design_rows_up_to_era_unsupported']}행. "
                f"이후 시대 {s['design_rows_later_eras_plan_only']}행은 계획상 연결만(연구·시설 열지 않음).", "",
                "| 나라 | 혁신/주 | 보유 | 지금 연구 가능 | 막힌 이유(개수) | 실효 효과가 있는 보유 기술 | 지금 열린 미션 | AI 다음 선택 |",
                "|---|---|---|---|---|---|---|---|"]
        for c in s["countries"]:
            blk = ", ".join(f"{k} {len(v)}" for k, v in c["blocked"].items())
            eff = "; ".join(f"{x['runtime_id'].removeprefix('tech.')}({_eff(rep, x['effects'])})" for x in c["owned_active_effects"])
            out.append(f"| {c['code']} | {c['innovation_per_week']:.0f} | {', '.join(t.removeprefix('tech.') for t in c['owned']) or '없음'} | "
                       f"{', '.join(t.removeprefix('tech.') for t in c['researchable_now']) or '없음'} | {blk} | {eff or '-'} | "
                       f"{', '.join(m.removeprefix('mission.') for m in c['missions_launchable_now']) or '없음'} | "
                       f"{(c['ai_would_select'] or '없음').removeprefix('tech.')} |")
    return "\n".join(out) + "\n"


def _eff(rep: dict, kinds: list[str]) -> str:
    """Effect kinds with their path when it is not the simulation itself (e.g. propulsion_tier[화면 표시])."""
    paths = rep["effect_kind_paths"]
    return ", ".join(k if paths[k]["scope"] == "SIM" else f"{k}[{SCOPE_KO[paths[k]['scope']]}]" for k in kinds) or "-"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="ets_m43_"))
    out.mkdir(parents=True, exist_ok=True)
    rep = build()
    (out / "m43_tech_registry.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "m43_tech_registry.md").write_text(markdown(rep), encoding="utf-8")
    ok = not (rep["registry_errors"] or rep["crosswalk_errors"] or rep["effect_mismatch"])
    print(json.dumps({"ok": ok, "counts": rep["counts"], "errors": rep["registry_errors"] + rep["crosswalk_errors"],
                      "effect_mismatch": rep["effect_mismatch"]}, ensure_ascii=False, indent=1))
    print(f"report: {out / 'm43_tech_registry.md'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
