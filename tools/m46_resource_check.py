"""ETS-M46-RESOURCE-DISCOVERY-R1: check a deposit data file against the contract before it is applied.

For the data session that reclassifies the R3 evidence rows. Reads the file, loads the scenario it names (default
1836, OFF) and the authoritative 1836 state bindings (1,295 states, approved content hashes; R2) for the permanent
state UIDs and codes, and the runtime tech ids, and prints every contract error plus a summary (rows by status,
play/read-only states, hidden rows whose probability is unknown, gates used). Exit 0 = the file can be loaded by the
pilot; 1 = errors (nothing is changed either way).

    python tools/m46_resource_check.py data/history/1836/resource_deposits.json
    python tools/m46_resource_check.py my_rows.json --official   # also refuse synthetic data
    python tools/m46_resource_check.py --list-states             # the 1,295 states: uid, code, name, link, owner
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SCENARIOS = {"scenario_1836": ROOT / "data" / "scenario_1836.json"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("file", nargs="?")
    ap.add_argument("--list-states", action="store_true",
                    help="print the authoritative 1836 states' permanent UIDs and codes (play and read-only)")
    ap.add_argument("--official", action="store_true", help="refuse a synthetic file (for the official data path)")
    args = ap.parse_args(argv)
    if args.list_states:
        from game.core.engine import SimulationCore
        from game.history import resource_discovery as rd

        st = SimulationCore.load_scenario(str(SCENARIOS["scenario_1836"]), resource_discovery=False).state
        rd.part_codes(st)  # the play states of the bindings are this game's states
        rows = {int(u): i for i, u in enumerate(st.region_uid.tolist())}
        print("state_uid\tstate_code\tname\tlink\towner")
        for uid, b in sorted(rd.binding_states().items(), key=lambda kv: kv[1]["code"]):
            if b["link"] == rd.LINK_GAME:
                o = int(st.region_owner_country_id[rows[uid]])
                owner = st.country_idx_to_code[o] if o >= 0 else "-"
            else:
                owner = b["entity_key"] or "-"
            print(f"{uid}\t{b['code']}\t{b['name_ko']}\t{b['link']}\t{owner}")
        return 0
    if not args.file:
        ap.error("file is required unless --list-states is given")

    from game.core.engine import SimulationCore
    from game.history import resource_discovery as rd
    from game.space.tech import TECH_INDEX_BY_ID

    try:
        raw = json.loads(Path(args.file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"읽을 수 없음: {exc}")
        return 1
    sid = raw.get("scenario_id") if isinstance(raw, dict) else None
    if sid not in SCENARIOS:
        print(f"지원하지 않는 scenario_id: {sid!r} (지원: {sorted(SCENARIOS)})")
        return 1
    st = SimulationCore.load_scenario(str(SCENARIOS[sid]), resource_discovery=False).state
    try:
        codes = rd.part_codes(st)
    except rd.ResourcePilotError as exc:
        print(f"1836 주 편성 확인 실패: {exc}")
        return 1
    errs = rd.contract_errors(raw, codes, set(TECH_INDEX_BY_ID))
    if args.official and raw.get("synthetic") is not False:
        errs.append("--official: 합성 자료(synthetic true)는 정식 자료 경로에 쓸 수 없습니다")
    rows = raw.get("deposits", []) if isinstance(raw.get("deposits"), list) else []
    by = Counter(r.get("status") for r in rows if isinstance(r, dict))
    print(f"파일 {args.file}: 시나리오 {sid}, 합성 {raw.get('synthetic')}, 행 {len(rows)}개 "
          + ", ".join(f"{k} {by.get(k, 0)}" for k in rd.STATUSES))
    if not errs:
        hidden = [r for r in rows if r.get("status") == rd.HIDDEN]
        print(f"  숨은 광상 중 확률 미상(판정 안 함): {sum(1 for r in hidden if r['discovery']['annual_probability'] is None)}"
              f", 확률 0(발견 안 됨): {sum(1 for r in hidden if r['discovery']['annual_probability'] == 0)}"
              f", 연도 제한: {sum(1 for r in hidden if r['discovery']['earliest_year'] is not None)}"
              f", 기술 제한: {sum(1 for r in hidden if r['discovery']['requires_tech'] is not None)}")
        print(f"  수량 미상: {sum(1 for r in rows if r.get('amount') is None)}, 여러 주에 나뉜 광상: "
              f"{sum(1 for r in rows if len(r.get('parts', [])) > 1)}")
        links = rd.binding_states()
        uids = [int(p["state_uid"]) for r in rows for p in r.get("parts", [])]
        print(f"  주 조각: 플레이 주 {sum(1 for u in uids if links[u]['link'] == rd.LINK_GAME)}, "
              f"읽기 전용 역사 주 {sum(1 for u in uids if links[u]['link'] == rd.LINK_READONLY)}")
        prod = Counter(r.get("production_basis") for r in rows if r.get("status") == rd.PRODUCING)
        print(f"  시작 표시 {sum(1 for r in rows if r.get('status') in (rd.PRODUCING, rd.KNOWN))}행"
              f"(생산 근거: " + ", ".join(f"{k} {v}" for k, v in sorted(prod.items(), key=str)) + ")")
        print(f"  자료 해시 {rd.data_sha256(raw)}")
        print("결과: 통과")
        return 0
    for e in errs:
        print(f"  오류: {e}")
    print(f"결과: 오류 {len(errs)}건")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
