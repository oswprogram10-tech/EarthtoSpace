r"""ETS-M4-TECH-ERA-EVIDENCE-R1: what is decided and what is blank for each of the 124 design techs. Read only.

    .venv\Scripts\python tools\m4_tech_era_evidence.py            (prints the counts and checks the committed table)
    .venv\Scripts\python tools\m4_tech_era_evidence.py --write    (rewrites docs/m4_tech_era_evidence/tech_124.csv)

The table joins three existing sources and decides nothing itself: the design registry (names and eras), the crosswalk
to the 20 runtime techs, and the design sentences in design_links.json. Scenario facts come from the game's own loader.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.core.engine import SimulationCore  # noqa: E402  (first: package import order)
from game.core.buildings import canonical_building_key  # noqa: E402
from game.core.constants import GOOD_CODE_BY_ID, MARKET_GOOD_COUNT  # noqa: E402
from game.space.tech import TECH_SPECS, research_block_reason  # noqa: E402
from game.tech_design_registry import load_crosswalk, load_registry  # noqa: E402

FOLDER = ROOT / "docs" / "m4_tech_era_evidence"
CSV_PATH = FOLDER / "tech_124.csv"
TRACK_KO = {"production": "산업", "military": "우주·군사", "society": "사회"}
EFFECT_KO = {"ACTIVE": "작동", "PREREQ_ONLY": "선행으로만 쓰임", "NONE": "효과 없음"}
GRADES = {"A": "A 게임 20종의 값 있음(같은 기술인지는 미확정)", "B": "B 기획서 문장에 기술 이름이 나옴",
          "C": "C 기획서 문장이 분야만 말함", "D": "D 근거 없음"}
SCENARIOS = ("scenario_1836", "scenario_1957", "scenario_2035")


def rows() -> list[dict]:
    links = json.loads((FOLDER / "design_links.json").read_text(encoding="utf-8"))["links"]
    design = load_registry()["rows"]
    name = {r["review_key"]: r["name_ko"] for r in design}
    runtime = load_crosswalk()["runtime"]
    main = {e["design_candidates"][0]["review_key"]: e for e in runtime}  # the name match; later ones are only roles
    role = {c["review_key"]: e for e in runtime for c in e["design_candidates"][1:]}
    out = []
    for n, r in enumerate(design, 1):
        k = r["review_key"]
        e, ln = main.get(k), links.get(k)
        grade = "A" if e else "D" if ln is None else "B" if ln["named"] else "C"
        out.append({
            "번호": n, "검토용 임시 키": k, "시대": r["era"], "분야": TRACK_KO[r["track"]], "기술 이름": r["name_ko"],
            "영구 ID": r["permanent_id"] or "빈칸", "정확한 선행 ID": r["prereq_ids"] or "빈칸",
            "개별 비용": r["cost"] or "빈칸", "선행 근거": GRADES[grade],
            "선행 근거 내용": (", ".join(TECH_SPECS[p].name for p in e["prerequisites"]) or "선행 없음(게임 값)") if e
            else "" if ln is None else f"“{ln['phrase']}”" + (f" → {', '.join(name[x] for x in ln['named'])}" if ln["named"] else ""),
            "게임 기술(후보)": e["runtime_id"] if e else f"{role[k]['runtime_id']}가 역할만 대신함" if k in role else "없음",
            "게임 비용": int(e["cost"]) if e else "", "게임에서의 효과": EFFECT_KO[e["runtime_effect_status"]] if e else "없음",
        })
    return out


def table() -> str:
    buf = io.StringIO()
    data = rows()
    w = csv.DictWriter(buf, list(data[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(data)
    return buf.getvalue()


def scenarios() -> dict:
    out = {}
    for name in SCENARIOS:
        st = SimulationCore.load_scenario(str(ROOT / "data" / f"{name}.json"), seed=42).state
        era, n = int(st.era), int(st.country_id.shape[0])
        out[name] = {
            "era": era,
            "researchable_per_country": [sum(research_block_reason(st.country_tech_owned[c], era, t.idx) is None
                                             for t in TECH_SPECS) for c in range(n)],
            "innovation_per_week": {st.country_idx_to_code[c]: round(float(st.country_innovation_per_week[c]), 1) for c in range(n)},
            "building_types": sorted({canonical_building_key(k) for k in st.bldg_idx_to_key}),
            "market_goods_made": sorted(GOOD_CODE_BY_ID[int(g)] for g in set(st.bldg_out_good_ids.ravel().tolist())
                                        if 0 <= g < MARKET_GOOD_COUNT)}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true")
    if ap.parse_args().write:
        CSV_PATH.write_text(table(), encoding="utf-8-sig", newline="\n")  # BOM: Excel reads the Korean
    data = rows()
    print("선행 근거 등급 (시대별)")
    for era in range(1, 7):
        c = Counter(r["선행 근거"][0] for r in data if r["시대"] == era)
        print(f"  Era {era}: {sum(c.values())}종 " + " ".join(f"{g}={c[g]}" for g in GRADES))
    print("전체", dict(Counter(r["선행 근거"][0] for r in data)), "게임 효과", dict(Counter(r["게임에서의 효과"] for r in data)))
    print(json.dumps(scenarios(), ensure_ascii=False, indent=1))
    same = CSV_PATH.read_text(encoding="utf-8-sig") == table()
    print("tech_124.csv:", "현재 데이터와 같음" if same else "현재 데이터와 다름")
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
