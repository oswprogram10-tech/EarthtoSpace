"""Pinned 1836-01-01 interpretation. All metadata are proposals."""

import argparse
import csv
import json
import re
import shutil
import zipfile
from pathlib import Path

from shapely.geometry import mapping

from overlay import (
    CREDIT,
    HERE,
    ROOT,
    dump,
    parts,
    read,
    run,
    sh,
    sha,
    shape,
    table,
)

DAY = "1836-01-01"
HASH = "20d8e38baf8ea958d149883bc9b8e10f72c703bfdc79cb655b4fe16534c2f003"


def lines(file):
    return [
        x.split("\t") for x in (HERE / file).read_text(encoding="utf8").splitlines()
    ]


def key(n):
    return "H" + str(n).zfill(3)


def extract(path):
    assert sha(path) == HASH, "Use pinned Cliopatria archive only"
    src = {}
    past = {}
    with zipfile.ZipFile(path) as z, z.open("cliopatria.geojson") as data:
        for line in data:
            m = re.search(rb'"FromYear": (-?\d+), "ToYear": (-?\d+)', line[:512])
            if not m or not int(m[1]) <= 1836 or int(m[2]) < 1835:
                continue
            feature = json.loads(line.strip().rstrip(b","))
            if int(m[2]) == 1835:
                past[feature["properties"]["Name"]] = feature
            else:
                src[str(len(src) + 1)] = feature
    assert len(src) == 149
    return src, past


def prepare(path, out):
    src, past = extract(path)
    ledger = list(
        csv.DictReader(
            (HERE / "HISTORICAL_SOURCE_LEDGER.csv").open(encoding="utf-8-sig")
        )
    )
    known = {r["source_id"] for r in ledger if r["access"] != "UNAVAILABLE"}
    registry = read(ROOT / "data/country_uids.json")["uids"]
    codes = {
        "24": "GBR",
        "104": "DEI",
        "116": "FRA",
        "118": "PRU",
        "138": "USA",
        "123": "BRZ",
    }
    active = {x["code"] for x in read(ROOT / "data/scenario_1836.json")["countries"]}
    assert set(codes.values()) == active
    fixes = {
        k: (sources.split(), ko, note)
        for k, sources, ko, note in lines("decisions.tsv")
    }
    omit = {"107", "147", "141", "143", "119"}
    renames = {
        "29": "Principality of Monaco",
        "116": "Kingdom of France (July Monarchy)",
        "135": "German Confederation",
        "142": "Mexico (centralist transition)",
        "45": "Anhalt duchies",
        "131": "Mecklenburg duchies",
        "6": "Balinese kingdoms",
        "132": "Emirate of Kabul",
        "59": "French settlements in India",
        "121": "British-linked European possessions",
        "100": "Spanish overseas possessions",
        "149": "British overseas holdings",
        "113": "East India Company (broad sphere)",
    }
    conflicts = []
    geos = {}
    entities = {}
    audit = []

    def conflict(k, source, problem, choice):
        conflicts.append(
            {
                "record": k,
                "source_ids": source,
                "conflict": problem,
                "candidate_and_reason": choice,
            }
        )

    for k, v in src.items():
        p = v["properties"]
        name = p["Name"]
        audit.append(
            {
                "row": k,
                "name": name,
                "source_from": p["FromYear"],
                "source_to": p["ToYear"],
                "components": p["Components"],
                "decision": "aggregate excluded"
                if p["Components"]
                else "excluded"
                if k in omit
                else "reviewed"
                if k in fixes
                else "annual proxy",
            }
        )
        if p["Components"] or k in omit:
            continue
        sources, ko, note = fixes.get(
            k, ([], "", "연 단위 GIS 단일 근거. 연초의 관할·경계와 체제 미검증.")
        )
        if k == "123":
            v = past[name]
            p = v["properties"]
        geos[k] = shape(v["geometry"])
        typ = next(
            (
                s
                for s in [
                    "kingdom",
                    "republic",
                    "empire",
                    "sultanate",
                    "duchy",
                    "principality",
                    "khanate",
                    "emirate",
                    "free city",
                    "dynasty",
                    "confederation",
                ]
                if s in name.lower()
            ),
            "polity_unspecified",
        )
        for t, ks in [
            ("composite", "6 45 47 54 73 100 121 131 149"),
            ("principality", "29"),
            ("company_sphere", "113"),
            ("autonomous", "33 103 108 112"),
            ("colonial", "14 22 58 59 84 89 101 104 114"),
            ("confederation", "135"),
            ("kingdom", "116"),
            ("republic", "142"),
        ]:
            if k in ks.split():
                typ = t
        entities[k] = {
            "canonical_name": renames.get(k, name),
            "alternate_names": [a for a in [ko, name if k in renames else ""] if a],
            "political_entity_type": typ,
            "source_ids": ["CLI"] + sources,
            "uncertainty_notes": note,
            "source_years": [p["FromYear"], p["ToYear"]],
            "source_name": name,
        }
    for k, name, ko, typ, sources, note in lines("local.tsv"):
        entities[k] = {
            "canonical_name": name,
            "alternate_names": [ko],
            "political_entity_type": typ,
            "source_ids": sources.split(),
            "uncertainty_notes": note,
            "source_years": None,
            "source_name": None,
        }

    def assign(k, g, source):
        geos[k] = g
        e = entities[k]
        p = source["properties"]
        e.update(source_years=[p["FromYear"], p["ToYear"]], source_name=p["Name"])
        e["source_ids"].insert(0, "CLI")

    for k, name in [("PER", "Republic of Peru"), ("BOL", "Bolivia")]:
        assign(k, shape(past[name]["geometry"]), past[name])
    assign("TEX", shape(src["143"]["geometry"]), src["143"])
    assign("NEU", geos.pop("118"), src["118"])
    # Transfer complete disconnected parts only. Never cut a new administrative edge.
    removed = []
    for k, test, dest in [
        ("121", lambda x, y: y > 50, "HAN"),
        ("113", lambda x, y: y < 10 and 79 < x < 82, "CEY"),
        ("138", lambda x, y: x > -30, None),
        ("101", lambda x, y: y > -25, None),
        ("88", lambda x, y: x < 15, None),
        ("59", lambda x, y: x < 70, None),
    ]:
        keep = []
        away = []
        for p in parts(geos[k]):
            (away if test(p.centroid.x, p.centroid.y) else keep).append(p)
        assert keep and away
        geos[k] = sh.union_all(keep)
        if dest:
            assign(dest, sh.union_all(away), src[k])
        else:
            removed.append(
                {
                    "type": "Feature",
                    "properties": {
                        "source_row": k,
                        "reason": "outlying components",
                        "layer": "quarantine",
                    },
                    "geometry": mapping(sh.union_all(away)),
                }
            )
    dump(
        out / "QUARANTINE.geojson",
        {"type": "FeatureCollection", "credit": CREDIT, "features": removed},
    )
    conflict(
        "130 / Misiones",
        "CLI BRA RIO",
        "1835 브라질 대용 면과 1836 아르헨티나 면 중첩",
        "배타 면에서 분리하고 별도 조약선 확인 전 귀속 보류",
    )
    conflict(
        "1752 / Bengal",
        "CLI EIC",
        "회사 광역 면 안에 프랑스·덴마크 거점이 있음",
        "포함관계가 실효권을 뜻하지 않아 배타 합산에서 제외",
    )
    for line in [
        (
            "119",
            "CLI PER",
            "10월 28일 페루·볼리비아 연합 창설",
            "연초 두 정치체의 1835년 도형을 저신뢰 대용으로 사용",
        ),
        (
            "143",
            "CLI TEX TEXG PLAN DK BRAD",
            "3월 2일 독립 선언 전",
            "임시정부 관련 분쟁 탐색 범위로만 사용. 실제 통치 면적 미산정",
        ),
        (
            "141",
            "CLI BRA RIO PLAN",
            "9월 11일 공화국 선포 전",
            "1835년 브라질 면 + 반란 별도 기록",
        ),
        (
            "107",
            "CLI ALD ALG",
            "알제 섭정령 1830년 종결",
            "옛 면 배제. 토후국 경계로 전용하지 않음",
        ),
        (
            "147",
            "CLI TRIP",
            "카라만리 통치 1835년 종료",
            "왕조 면 배제. 오스만 면 자동 확장 금지",
        ),
        (
            "118 135",
            "CLI PRU NEU GER BASE CSE",
            "베를린 미포함, 연방 잔여면과 국왕의 뇌샤텔 권한 혼재",
            "뇌샤텔 분리. 연방 도형은 저신뢰 참조. 본토 확보 필요",
        ),
        (
            "116",
            "CLI FR",
            "Bourbon Restoration 표제 충돌",
            "7월 왕정으로 정정. 해외 관할 재검토",
        ),
        (
            "113",
            "CLI CEY EIC",
            "실론 및 번왕국 포함",
            "실론 섬 분리, 나머지는 영향권 비교에 한정",
        ),
        ("121", "CLI HAN", "동군연합과 해외령 혼재", "독일 부분을 하노버로 분리"),
        (
            "138",
            "CLI LIB",
            "미국 도형에 서아프리카 포함",
            "별도 민간 식민지. 이탈 조각 격리",
        ),
        (
            "101 59 88",
            "CLI CAP",
            "케이프·프랑스령 인도·그리스 외부 조각",
            "명칭과 불일치하는 도서·원거리 면 격리, 정치체 소멸로 해석 금지",
        ),
        (
            "45 131",
            "CSE CLI",
            "유럽판과 독일 소국 세분도 차이",
            "통합 표제만 보존. 비상업 자료 경계 미사용",
        ),
        ("29", "CLI MON", "Kingdom 명칭", "공국으로 조정"),
        (
            "106",
            "CLI BEL LUX",
            "1839 조약 이전",
            "벨기에 전체를 분쟁 검색 범위로만 표시. 정확한 분쟁선 미결",
        ),
        (
            "ORE",
            "ORE OTR CLI",
            "영미 공동 접근과 점상 거점",
            "접근권은 별도 원장으로 한정",
        ),
        (
            "aggregates",
            "CLI CLP",
            "6개 구성 합계 면이 구성원과 중복",
            "Components 행 전부 제외",
        ),
    ]:
        conflict(*line)
    for k, e in entities.items():
        code = codes.get(k)
        typ = e["political_entity_type"]
        e.update(
            historical_entity_id=key(k),
            country_code=code,
            existing_country_uid=registry.get(code),
            registration="ACTIVE_1836" if code else "UNREGISTERED_CANDIDATE",
            as_of=DAY,
            start_date=None,
            end_date=None,
            government_form_candidate=typ
            if typ
            in [
                "kingdom",
                "republic",
                "empire",
                "duchy",
                "principality",
                "khanate",
                "emirate",
                "sultanate",
            ]
            else None,
            actual_administrator=None,
            local_administrator=None,
            sovereignty_claimants=[],
            military_occupation=None,
            external_representation=None,
            subject_relationships=[],
            tribute_or_fiscal=None,
            facility_access=None,
            joint_authorities=[],
            local_presence=None,
            disputed=k in ["TEX", "ORE", "89", "106", "REB"],
            treaty_reference=None,
            confidence="LOW",
            mapping_status="NO_GEOMETRY"
            if k not in geos
            else "SEARCH_ENVELOPE"
            if k in ["135", "113", "TEX"]
            else "EXTENT_PROXY",
        )
        if k in [
            "5",
            "24",
            "29",
            "33",
            "43",
            "57",
            "63",
            "65",
            "72",
            "93",
            "96",
            "101",
            "104",
            "105",
            "112",
            "116",
            "129",
            "134",
            "136",
            "146",
            "76",
            "103",
            "108",
            "54",
        ]:
            e["confidence"] = "MEDIUM"
        if typ == "indigenous":
            e["local_presence"] = e["canonical_name"]
    for k in [
        "5",
        "24",
        "29",
        "33",
        "43",
        "57",
        "63",
        "65",
        "72",
        "76",
        "93",
        "96",
        "101",
        "103",
        "104",
        "105",
        "108",
        "112",
        "116",
        "122",
        "123",
        "129",
        "134",
        "138",
        "142",
        "146",
        "HAN",
        "CEY",
        "RYU",
        "HYD",
        "AWD",
        "CUB",
        "JAM",
        "NSW",
        "PHI",
    ]:
        e = entities[k]
        e["actual_administrator"] = key(k)
        e["local_administrator"] = e["canonical_name"] + " (중심부 후보, 전역 미검증)"
    for k in [
        "5",
        "24",
        "43",
        "57",
        "72",
        "93",
        "96",
        "116",
        "122",
        "123",
        "129",
        "138",
        "142",
        "146",
    ]:
        entities[k]["sovereignty_claimants"] = [key(k)]
    for k in ["24", "93", "96", "116", "122", "129", "138"]:
        entities[k]["external_representation"] = key(k)
    for k, claim in [
        ("TEX", "142"),
        ("112", "122"),
        ("33", "122"),
        ("103", "122"),
        ("108", "122"),
        ("106", "106 90"),
        ("ORE", "24 138"),
        ("89", "116 ALG"),
        ("REB", "123"),
        ("POL", "129"),
        ("VEN", "96"),
        ("FIN", "129"),
    ]:
        entities[k]["sovereignty_claimants"] = list(map(key, claim.split()))
    entities["TEX"].update(
        local_administrator="Consultation • 임시정부, 범위 불명",
        local_presence="Comanche 등 복수 집단의 경계 미결",
    )
    entities["ORE"].update(
        facility_access="영미 선박·주민의 공동 접근",
        treaty_reference="1818 Art. III / 1827 extension",
    )
    entities["89"].update(
        military_occupation="프랑스 연안 거점 • 범위 미확정",
        treaty_reference="Desmichels 1834",
    )
    entities["112"].update(treaty_reference="Kütahya 1833")
    entities["MYS"].update(
        actual_administrator=key("113"), local_administrator="British commissioners"
    )
    entities["136"].update(joint_authorities=["Urgell 주교", "프랑스 측 공동 영주"])
    entities["105"].update(
        joint_authorities=[key(n) for n in ("96", "118", "129")],
        treaty_reference="Vienna 1815 • protection only",
    )
    entities["113"]["local_administrator"] = "회사 직할지와 현지 군주 구역 혼재"
    rel = []
    for a, b, t, s in lines("ties.tsv"):
        e = entities[a]
        assert b in entities
        e["subject_relationships"].append(t + " → " + key(b))
        if t == "tribute":
            e["tribute_or_fiscal"] = "조공 의례 • 일반 조세권 미추정"
        if t == "colony" and a not in ["59", "100", "73", "114", "58"]:
            e["sovereignty_claimants"] = [key(b)]
        e["source_ids"] = list(dict.fromkeys(e["source_ids"] + s.split()))
        rel.append(
            {
                "entity": key(a),
                "counterparty": key(b),
                "relationship": t,
                "as_of": DAY,
                "source_ids": s.split(),
                "confidence": "LOW" if s == "CLI" else "REVIEW",
                "note": e["uncertainty_notes"],
            }
        )
    places = []
    for k, lon, lat, place, srcid, reason in lines("places.tsv"):
        assert srcid in known and k in entities
        places.append(
            {
                "historical_entity_id": key(k),
                "lon": float(lon),
                "lat": float(lat),
                "label": place,
                "source_id": srcid,
                "review_topic": reason,
                "coordinate_basis": "INFERRED • orientation only",
                "as_of": DAY,
            }
        )
    table(out / "REVIEW_LOCATORS.csv", places)
    features = []
    for k, e in entities.items():
        assert set(e["source_ids"]) <= known, e
        if k in geos:
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        **e,
                        "layer": "extent",
                        "valid_from": DAY,
                        "valid_to": DAY,
                    },
                    "geometry": mapping(geos[k]),
                }
            )
    table(out / "SOURCE_SCREEN.csv", audit)
    table(out / "SOURCE_CONFLICTS.csv", conflicts)
    table(out / "POLITICAL_ENTITY_CATALOG.csv", list(entities.values()))
    table(out / "SUBJECT_RELATIONSHIP_CANDIDATES.csv", rel)
    table(
        out / "COUNTRY_CROSSWALK.csv",
        [
            {
                "code": k,
                "uid": v,
                "active_1836": k in active,
                "historical_entity_id": next(
                    (key(i) for i, c in codes.items() if c == k), ""
                ),
            }
            for k, v in registry.items()
        ],
    )
    table(
        out / "SOVEREIGNTY_AND_CONTROL_CANDIDATES.csv",
        [
            {
                x: v
                for x, v in e.items()
                if x
                not in [
                    "source_years",
                    "alternate_names",
                    "source_name",
                    "registration",
                ]
            }
            for e in entities.values()
        ],
    )
    dump(out / "HISTORICAL_ENTITY_CANDIDATES.json", list(entities.values()))
    dump(
        out / "HISTORICAL_BOUNDARIES.geojson",
        {"type": "FeatureCollection", "credit": CREDIT, "features": features},
    )
    shutil.copyfile(
        HERE / "HISTORICAL_SOURCE_LEDGER.csv", out / "HISTORICAL_SOURCE_LEDGER.csv"
    )
    print(len(entities), len(features), len(rel))
    return entities, ledger


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    entities, ledger = prepare(args.archive, out)
    land, g, r, d = run(out / "HISTORICAL_BOUNDARIES.geojson", out, DAY)
    from compare import compare

    compare(out, r, d, entities)
    if (HERE / "viewer.html").exists():
        from render import render

        render(out, land, g, r, d, entities, ledger)
