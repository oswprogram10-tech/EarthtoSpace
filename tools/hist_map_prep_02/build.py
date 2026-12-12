"""Rebuild the separate, review-only 1836-01-01 candidate set."""

import csv
import io
import json
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from pyproj import Geod
from shapely.geometry import Point, mapping, shape

import german as de

D = Path(__file__).resolve().parent
sys.path.insert(0, str(D.parent / "hist_map_prep_01"))
from compare import compare
from overlay import ROOT, dump, read, run, sha, table

DAY = "1836-01-01"
BASE = "179d453a5321456883c59183be1aa9e73f1014b8eebd9b84617e17772782f849"
ID = "historical_entity_id"
DIP = "DIP-03|DIP-39|DIP-40|DIP-41|DIP-42|DIP-43"
CREDIT = " • Adapted German map © ziegelbrenner, https://commons.wikimedia.org/wiki/File:Deutscher_Bund.svg • georeferenced, reclassified and intersected • CC BY-SA 3.0 https://creativecommons.org/licenses/by-sa/3.0/"
REMOVE = {
    "H135": "NETWORK_ONLY",
    "HTEX": "LATER_REPUBLIC",
    "H029": "FAILED_LOCATORS",
    "H113": "MIXED_JURISDICTIONS",
    "H026": "TWO_PRINCIPALITIES",
}


def rows(p, sep=","):
    return list(
        csv.DictReader(io.StringIO(p.read_text(encoding="utf-8-sig")), delimiter=sep)
    )


def v2(s):
    return ["V2_" + k for k in s.split()]


def build(src, svg, out):
    if sha(src) != BASE or sha(svg) != de.SVG_SHA:
        raise ValueError("Unexpected input hash")
    if ROOT.resolve() in out.resolve().parents or out.resolve() == ROOT.resolve():
        raise ValueError("use a separate output folder")
    out.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(src) as f:

        def old(name):
            return list(
                csv.DictReader(io.StringIO(f.read(name + ".csv").decode("utf-8-sig")))
            )

        E = {e[ID]: e for e in json.loads(f.read("HISTORICAL_ENTITY_CANDIDATES.json"))}
        doc = json.loads(f.read("HISTORICAL_BOUNDARIES.geojson"))
        for name in [
            "COUNTRY_CROSSWALK.csv",
            "QUARANTINE.geojson",
            "SOURCE_SCREEN.csv",
        ]:
            (
                out / ("PREP01_" + name if name == "SOURCE_SCREEN.csv" else name)
            ).write_bytes(f.read(name))
        prior = old("PROVINCE_INTERSECTIONS")
        links = old("SUBJECT_RELATIONSHIP_CANDIDATES")
        spots = old("REVIEW_LOCATORS")
        conflicts = old("SOURCE_CONFLICTS")
        ledger = old("HISTORICAL_SOURCE_LEDGER") + rows(D / "sources.csv")
        baseline = json.loads(f.read("stats.json"))
    before = {f["properties"][ID]: shape(f["geometry"]) for f in doc["features"]}
    after = {k: v for k, v in before.items() if k not in REMOVE}
    germany = de.layer(svg)
    after.update(germany)

    def extra(k, refs, note=None):
        e = E[k]
        e["source_ids"] = sorted(set(e["source_ids"] + v2(refs)))
        if note:
            e["uncertainty_notes"] = note

    def connect(k, b, rel, refs, note):
        E[k]["subject_relationships"].append(rel + " → " + b)
        links.append(
            {
                "entity": k,
                "counterparty": b,
                "relationship": rel,
                "as_of": DAY,
                "source_ids": refs,
                "confidence": "REVIEW",
                "note": note,
            }
        )

    def locate(k, n, x, y, ref, topic):
        spots.append(
            {
                "historical_entity_id": k,
                "lon": x,
                "lat": y,
                "label": n,
                "source_id": ref,
                "review_topic": topic,
                "coordinate_basis": "INFERRED • orientation only",
                "as_of": DAY,
            }
        )

    for r in rows(D / "entities.psv", "|"):
        k = r["id"]
        assert k not in E
        e = E[k] = {
            a: [] if isinstance(v, list) else None for a, v in E["H001"].items()
        }
        e.update(
            canonical_name=r["name"],
            alternate_names=[r["ko"]],
            political_entity_type=r["type"],
            source_ids=v2(r["sources"]),
            uncertainty_notes=r["note"],
            historical_entity_id=k,
            registration="UNREGISTERED_CANDIDATE",
            as_of=DAY,
            disputed=r["type"] in ["contested_government", "insurgency"],
            confidence="LOW",
            mapping_status="NO_GEOMETRY",
        )
        if r["parent"] and k not in de.SELECT:
            connect(k, r["parent"], r["relation"], e["source_ids"], r["note"])
        if r["location"]:
            locate(k, *r["location"].split(","), e["source_ids"][0], r["note"])
    for k in sorted(germany):
        e = E[k]
        e.update(
            mapping_status="MAP_PROXY",
            source_name="Deutscher Bund.svg",
            source_years=[],
            confidence="LOW",
        )
        extra(
            k,
            "GB",
            (
                "독일권 도해 정합. 1월 1일 분계 미검증."
                if k[1:].isdigit()
                else e["uncertainty_notes"]
            ),
        )
    for k in sorted(
        (set(germany) - {"HHAN", "H045", "H131", "H125"}) | {"H026", "H096"}
    ):
        connect(
            k,
            "H135",
            "partial_membership" if k in ["H096", "H118"] else "confederation",
            ["GER", "V2_GB", "V2_BGC"],
            "연방 참여와 영토 지배는 별개. 연방 적용 범위 미확정.",
        )
    connect(
        "H020", "H079", "vassal_review", v2("AS8"), "치앙마이 현지 통치와 방콕 종속"
    )
    connect(
        "HORB",
        "HBOL",
        "intervention_support",
        v2("PE1 PER6"),
        "내전 개입. 연초 합병 아님.",
    )
    for k in REMOVE:
        E[k]["mapping_status"] = "CONTEXT_ONLY"
    for k, alias in {
        "H042": "바덴 대공국",
        "H044": "나사우 공국",
        "H055": "헤센 대공국",
        "H137": "바이에른 왕국",
        "H092": "올덴부르크 대공국",
        "H120": "작센바이마르아이제나흐",
    }.items():
        E[k]["alternate_names"] = [alias] + E[k]["alternate_names"]
    for k, refs in {
        "H146": "ACR",
        "H043": "ZUL2",
        "HBUG": "BUG2",
        "H020": "AS8",
        "HHYD": "HYD2 HYG",
        "HKAN": "KAB",
        "HBIN": "KAS",
        "H055": "MAI",
        "H137": "SPE PAL",
        "H044": "NAS",
        "H093": "TIB XIN",
        "H104": "AS3 AS4",
        "HCAB": "CAB",
        "HREB": "BRA3 RAG",
        "HBOM": "IAX",
        "HMAD": "IAX",
        "HBEN": "IAX IA37 NWP",
    }.items():
        extra(k, refs)
    extra(
        "H118",
        "BER BRIT RHI LICH HG TRI BON ERF POS KLAB KLA",
        "본토·라인주 복원 후보. 1834년 리히텐베르크 양도 반영. 동북부 도곽 절단과 에르푸르트 오차 주의.",
    )
    extra("H135", "BGC", "연방 관계만 유지. 잔여 도형을 일괄 귀속하지 않음.")
    extra(
        "H026",
        "HHS HHE",
        "두 공국 미분리 가능성으로 기존 면 격리. 1850년 이후 경계 제외.",
    )
    extra(
        "H029",
        "MON2 MON3 MENT ROQ",
        "사르데냐 보호 아래 공국. 구 도형이 세 지점을 모두 놓쳐 격리. 1848년 분리 이전 범위 미확인.",
    )
    extra(
        "H113",
        "IAX IA37 INDC",
        "회사 관구와 번왕국이 섞인 광역 도형 격리. 법령상 권한과 실제 관할은 분리.",
    )
    extra("HTEX", "TX1", "1835년 임시정부와 멕시코 주장이 병존. 후대 공화국 면 제외.")
    extra(
        "H142",
        "TX1",
        "멕시코의 텍사스 주장. 후대 공화국 도형을 멕시코에 역편입하지 않음.",
    )
    extra(
        "HPER",
        "PER5 PER6 PE1 PERU",
        "1835년 외곽 대용. 경쟁 정부 및 볼리비아 개입, 지배 구획 미확인.",
    )
    extra(
        "H123",
        "BRA2 BRA3 CAB RAG",
        "1835년 외곽 대용. 파라와 남부 반란을 구분. 공화국 선포 이전.",
    )
    for k in ["HPER", "H123"]:
        E[k].update(
            actual_administrator=None,
            local_administrator="복수 세력 • 공간 범위 미확인",
        )
    extra("H092", "OLD BIR", "올덴부르크 대공국. 비르켄펠트 월경지 포함 후보.")
    E["H092"].update(
        canonical_name="Grand Duchy of Oldenburg",
        political_entity_type="grand_duchy",
        government_form_candidate="grand_duchy",
    )
    for k, refs, alias in [
        ("H045", "DESS KOTH BERN", "안할트 3공국 묶음"),
        ("H131", "MEM MEC", "메클렌부르크 2대공국 묶음"),
        ("H125", "REU", "로이스 방계 권역"),
    ]:
        extra(k, refs, "구성국 내부선 미확정. 하나의 정치체로 등록하지 않음.")
        E[k].update(
            mapping_status="COMPOSITE_PROXY",
            political_entity_type="composite",
            canonical_name=alias,
            government_form_candidate=None,
        )
    for r in spots:
        if r[ID] == "H118":
            r.update(
                review_topic="프로이센 도해와 베를린 위치 대조", source_id="V2_BER"
            )
    locate(
        "HTEX",
        "San Felipe de Austin",
        -96.1,
        29.8,
        "V2_TX1",
        "임시 평의회. 후대 독립국과 구별",
    )
    locate("H029", "Monaco-Ville", 7.424, 43.731, "V2_MON2", "영토 외곽 미확인")
    for k, e in E.items():
        e.update(
            dip_review=DIP,
            geometry_source="V2_GB" if k in germany else "CLI" if k in after else None,
            verified_area_km2=0,
            approval="REVIEW_ONLY",
        )
    for r in links:
        r.update(dip_review=DIP)
    table(out / "SUBJECT_RELATIONSHIP_CANDIDATES.csv", links)
    table(out / "REVIEW_LOCATORS.csv", spots)
    table(out / "HISTORICAL_SOURCE_LEDGER.csv", ledger)
    table(out / "POLITICAL_ENTITY_CATALOG.csv", list(E.values()))
    table(
        out / "SOVEREIGNTY_AND_CONTROL_CANDIDATES.csv",
        [
            {
                a: b
                for a, b in e.items()
                if a
                not in [
                    "alternate_names",
                    "source_years",
                    "source_name",
                    "registration",
                ]
            }
            for e in E.values()
        ],
    )
    dump(out / "HISTORICAL_ENTITY_CANDIDATES.json", list(E.values()))
    # Archive all earlier intersections, including below-threshold rows. No active layer here.
    table(out / "PREP01_INTERSECTIONS.csv", prior)
    dump(
        out / "CONTEXT_ONLY.geojson",
        {
            "type": "FeatureCollection",
            "credit": doc["credit"],
            "features": [
                {
                    "type": "Feature",
                    "geometry": mapping(before[k]),
                    "properties": {
                        ID: k,
                        "layer": "excluded",
                        "reason": REMOVE.get(k, "REPLACED_GERMANY"),
                        "source": "PREP01",
                    },
                }
                for k in sorted((REMOVE.keys() | germany.keys()) & before.keys())
            ],
        },
    )
    dump(
        out / "HISTORICAL_BOUNDARIES.geojson",
        {
            "type": "FeatureCollection",
            "credit": doc["credit"] + CREDIT,
            "features": [
                {
                    "type": "Feature",
                    "geometry": mapping(g),
                    "properties": dict(
                        E[k], layer="extent", valid_from=DAY, valid_to=DAY
                    ),
                }
                for k, g in sorted(after.items())
            ],
        },
    )
    table(
        out / "GERMAN_PATHS.csv",
        [
            {"entity": k, "source": "V2_GB", "svg_path_ids": ids}
            for k, ids in de.SELECT.items()
        ],
    )
    table(
        out / "SOURCE_CONFLICTS.csv",
        [
            r
            for r in conflicts
            if r["record"]
            not in ["118 135", "29", "113", "143", "45 131", "1752 / Bengal", "121"]
        ]
        + rows(D / "conflicts.psv", "|"),
    )
    table(out / "EVENTS.csv", rows(D / "events.psv", "|"))
    table(out / "EVIDENCE_REVIEW.csv", rows(D / "evidence.psv", "|"))
    land, g, r, d = run(out / "HISTORICAL_BOUNDARIES.geojson", out, DAY)
    compare(out, r, d, E)
    audit(out, before, land, g, r, d, E, baseline, prior)
    from atlas import render

    render(out, land, g, r, d, E, ledger)


def audit(out, before, land, g, r, d, E, baseline, prior):
    stats = read(out / "stats.json")
    geo = {
        p["uid"]: p
        for p in read(ROOT / "assets/maps/earth/earth_geo.json")["provinces"]
    }
    provinces = {p["province_uid"]: p for p in r}
    old = defaultdict(list)
    for a in prior:
        old[int(a["province_uid"])].append(a[ID])
    cases = {
        823: "에르푸르트가 작센바이마르 후보에 걸림. 프로이센 복귀 기록과 충돌.",
        2301: "메멜 항구의 동프로이센 소속 근거와 도곽 절단으로 생긴 공백 주의. 러시아 단독 귀속 금지.",
        827: "비르켄펠트 근사점은 게임상 827에 위치. 826과 함께 검토.",
        829: "도시 근거와 일치. UID 전체의 역사적 경계는 미검증.",
        826: "바덴과 프랑스의 작은 교차는 경계 오차 가능. 올덴부르크·헤센홈부르크 월경지 검토.",
        2443: "2픽셀. 이전 공국 면 5.28352474 km² 교차. 세 지점 불일치로 면 격리. 공국 존속.",
        4382: "텍사스 임시정부와 멕시코 주장. 3월 독립 선언 이전.",
    }
    for p in r:
        i = p["province_uid"]
        p.update(
            intersection_status=p["status"],
            gap_state="UNKNOWN" if p["uncovered_km2"] > 0 else "NONE",
            historically_verified_km2=0,
            context_ids=sorted(REMOVE.keys() & set(old[i])),
            review_note=cases.get(i, ""),
        )
        if p["status"] == "NO_MATCH":
            p["status"] = "UNKNOWN"
        if i == 4382:
            p["status"] = "DISPUTED"
        if i in (823, 2301):
            p["status"] = "INSUFFICIENT_EVIDENCE"
    table(out / "PROVINCE_HISTORICAL_MAPPING.csv", r)
    table(out / "SPLIT_PROVINCE_CANDIDATES.csv", [a for a in r if a["split_required"]])
    table(
        out / "UNRESOLVED_BOUNDARIES.csv",
        [a for a in r if a["status"] != "EXACT_OR_HIGH_CONFIDENCE"],
    )
    small = [
        dict(
            a,
            neighbors=geo[a["province_uid"]]["neighbors"],
            coastal=geo[a["province_uid"]]["coastal"],
            prior_entities=old[a["province_uid"]],
        )
        for a in r
        if a["pixels"] < 10
    ]
    table(out / "SMALL_PROVINCE_AUDIT.csv", small)
    small_ent = {
        a[ID] for a in rows(out / "ENTITY_AREA.csv") if a["small_or_lost"] == "True"
    }
    exceptions = []
    for a in d:
        i = a["province_uid"]
        k = a[ID]
        tags = []
        if a["exclusive_ratio"] < 0.05 or a["exclusive_km2"] < 1:
            tags.append("BELOW")
        if provinces[i]["pixels"] < 10:
            tags.append("TINY")
        if k in small_ent:
            tags.append("MICRO_OR_LOSS")
        if (
            k in ["H092", "HHOM", "H039", "H137", "H055", "H118"]
            and len(list(de.sh.get_parts(g[k]))) > 1
        ):
            tags.append("DISCONTINUOUS")
        if k in ["H040", "H041", "H030", "H059", "H114", "H014", "H022", "H149"]:
            tags.append("PORT_OR_POST")
        if i in cases:
            tags.append("NAMED_REVIEW")
        if tags:
            exceptions.append(dict(a, reasons=tags))
    table(out / "EXCEPTION_REVIEW.csv", exceptions)
    special = []
    for k, e in E.items():
        reason = (
            "INDIGENOUS"
            if e["political_entity_type"]
            in ["indigenous", "indigenous_polity", "community", "tribal"]
            else "MICRO_OR_LOSS"
            if k in small_ent
            else "SEPARATE_RIGHTS"
            if k
            in [
                "HBOM",
                "HMAD",
                "HBEN",
                "H029",
                "H026",
                "HHEC",
                "HBIR",
                "H113",
                "HHBC",
                "HRAC",
                "H059",
                "H114",
                "HTEX",
                "H092",
                "H040",
                "H041",
            ]
            else None
        )
        if reason:
            special.append(
                {
                    "entity": k,
                    "review": reason,
                    "source_ids": e["source_ids"],
                    "geometry": e["mapping_status"],
                    "note": e["uncertainty_notes"],
                    "lease_status": "UNKNOWN"
                    if not e["facility_access"]
                    else "REVIEW_FACILITY_ONLY",
                }
            )
    table(out / "SPECIAL_RIGHTS_REVIEW.csv", special)
    stats.update(
        status=Counter(p["status"] for p in r),
        no_intersection=sum(not p["entities"] for p in r),
        precautionary_exceptions=len(exceptions),
        below=sum("BELOW" in a["reasons"] for a in exceptions),
        catalog=len(E),
        extent_count=len(g),
        prior_covered_km2=baseline["covered_km2"],
        global_footprint_pct=100 * stats["covered_km2"] / stats["area_km2"],
        historically_verified_km2=0,
        historically_verified_pct=0,
        gross_km2=round(sum(a["gross_km2"] for a in d), 6),
    )
    dump(out / "stats.json", stats)
    table(
        out / "AREA_EVIDENCE.csv",
        [
            {
                "entity": k,
                "source": e["geometry_source"],
                "usage": e["mapping_status"],
                "extent_grade": e["confidence"] if k in g else "UNKNOWN",
                "verified_km2": 0,
                "reason": "NO_DATE_MATCHED_INDEPENDENT_POLYGON"
                if k in g
                else "NO_ACTIVE_EXTENT",
            }
            for k, e in E.items()
        ],
    )
    residuals = []
    for name, x, y, u, v in de.controls():
        a, b = de.design(x, y) @ de.fit()
        residuals.append(
            {
                "place": name,
                "role": "HOLDOUT" if name in de.HOLD else "FIT",
                "lon": u,
                "lat": v,
                "pred_lon": round(a, 6),
                "pred_lat": round(b, 6),
                "error_km": round(Geod(ellps="WGS84").inv(u, v, a, b)[2] / 1000, 4),
            }
        )
    table(out / "GEOREFERENCE_CHECKS.csv", residuals)
    probes = []
    for record in (D / "probes.psv").read_text().splitlines():
        n, x, y, key, sources = record.split("|")
        point = Point(float(x), float(y))

        def hits(group, point=point):
            return [k for k, h in group.items() if h.covers(point)]

        past = hits(before)
        now = hits(g)
        probes.append(
            {
                "place": n,
                "lon": x,
                "lat": y,
                "game_uid": hits(land),
                "expected": key,
                "source_ids": v2(sources),
                "before": past,
                "after": now,
                "prior_hit": key in past,
                "candidate_hit": key in now,
                "interpretation": "POINT_ONLY"
                if now == [key]
                else "QUARANTINED"
                if key in REMOVE
                else "REVIEW",
            }
        )
    table(out / "POINT_CHECKS.csv", probes)
    table(
        out / "PROVINCE_DELTA.csv",
        [
            {
                "province_uid": i,
                "previous": old[i],
                "current": p["entities"],
                "notes": p["review_note"],
            }
            for i, p in provinces.items()
            if old[i] != p["entities"]
        ],
    )


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
