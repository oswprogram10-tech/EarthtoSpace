"""M5-D detail map: which approved asset may stand in which state and year (opt-in detail map only).

Reads one small registry (assets/manifest/detail_map_assets.json). Pure Python: no model, GPU, simulation or
globe object. The builder (tools/m5d_detail_world.py) uses it to pick models, and the game uses it again before
a world scene is shown, so a stale or edited scene cannot bring a model into another state or year.

Rules (also written in the registry):
* dwellings and facilities: only a style registered for exactly this state code and year. Never a neighbour's
  style, a similar climate's, or the same state's style of another year;
* nature: an approved generic model whose Köppen prefixes cover the window's class (years null = any year);
* nothing approved means nothing chosen, with the reason in words. There is no stand-in;
* a scene without the per-year fields (YEAR_FIELDS) is refused, except the three reviewed Korean pilots (PILOTS:
  exact id, state, region uid, 1836 only), and a pilot is refused as soon as it carries either field. A world scene names the state AND the region uid of each of its years, and both must
  be the registry's (state_uids, taken from the approved SB-05 bindings).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import PILOTS

SCHEMA = "ets.m5d.detail_asset_registry/1"
REGISTRY = Path(__file__).resolve().parents[3] / "assets" / "manifest" / "detail_map_assets.json"
BUILT_CATEGORIES = ("dwelling", "facility")  # tied to a style (state + years); nature is tied to a climate
CATEGORIES = BUILT_CATEGORIES + ("nature",)
YEAR_FIELDS = ("states_by_year", "region_uid_by_year")  # a world scene has both, a reviewed pilot neither


class RegistryError(ValueError):
    """The registry is unreadable or contradicts itself."""


@dataclass(frozen=True)
class Selection:
    year: int
    state: str
    koppen: str
    dwellings: tuple[str, ...]
    facilities: tuple[str, ...]
    nature: tuple[str, ...]
    style: str  # "" when no style is registered
    match: str  # "exact", "approved_approximation" or ""
    reason: str  # why there is no dwelling ("" when there is one)


def validate_registry(reg: dict) -> dict:
    def need(ok: bool, what: str) -> None:
        if not ok:
            raise RegistryError(f"상세 지도 자산 등록부 오류: {what}")

    need(isinstance(reg, dict) and reg.get("schema") == SCHEMA, f"schema {SCHEMA} 필요")
    eras = reg.get("eras")
    need(isinstance(eras, list) and bool(eras) and all(type(y) is int for y in eras), "eras")
    uids = reg.get("state_uids")
    need(isinstance(uids, dict) and set(uids) <= {str(y) for y in eras}, "state_uids")
    for y, table in uids.items():
        need(all(type(u) is int and u > 0 for u in table.values()) and len(set(table.values())) == len(table),
             f"{y}년 지역 번호(state_uids)")
    styles = {}
    claimed: dict[tuple[int, str], str] = {}
    for s in reg.get("styles", []):
        need(s["id"] not in styles, f"양식 {s['id']} 중복")
        need(bool(s.get("years")) and set(s["years"]) <= set(eras), f"양식 {s['id']}: 연도")
        need(bool(s.get("evidence")), f"양식 {s['id']}: 근거(evidence)가 없음")
        styles[s["id"]] = s
        for table in (s.get("states", {}), s.get("approved_approximations", {})):
            for y, codes in table.items():
                need(int(y) in s["years"], f"양식 {s['id']}: {y}년 주가 양식 연도 밖")
                for c in codes:
                    need("*" not in c, f"양식 {s['id']}: 주 코드는 정확히 하나씩 적는다 ({c})")
                    need((int(y), c) not in claimed, f"{y}년 {c}: 양식이 둘")
                    claimed[(int(y), c)] = s["id"]
    seen = set()
    for a in reg.get("assets", []):
        need(a["id"] not in seen, f"자산 {a['id']} 중복")
        seen.add(a["id"])
        need(a.get("category") in CATEGORIES and bool(a.get("source")), f"자산 {a['id']}: 분류/출처")
        if a["category"] in BUILT_CATEGORIES:
            need(a.get("style") in styles, f"자산 {a['id']}: 등록된 양식이 없음")
            need(bool(a.get("years")) and set(a["years"]) <= set(styles[a["style"]]["years"]),
                 f"자산 {a['id']}: 연도가 양식 연도 밖 (주거·시설은 연도를 비울 수 없음)")
        else:
            need(bool(a.get("climates")), f"자산 {a['id']}: 기후 구분")
            need(a.get("years") is None or set(a["years"]) <= set(eras), f"자산 {a['id']}: 연도")
    for r in reg.get("required_files", []):
        need(r["id"] not in seen and bool(r.get("files")), f"필요 파일 {r['id']}: 이미 자산이거나 파일 이름이 없음")
    return reg


def read_registry(path: Path | str = REGISTRY) -> dict:
    try:
        reg = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RegistryError(f"상세 지도 자산 등록부를 읽을 수 없습니다 ({type(exc).__name__})") from exc
    try:
        return validate_registry(reg)
    except (KeyError, TypeError, AttributeError) as exc:
        raise RegistryError(f"상세 지도 자산 등록부 형식 오류 ({type(exc).__name__}: {exc})") from exc


@lru_cache(maxsize=1)
def registry() -> dict:
    return read_registry()


def select(year: int, state: str, koppen: str, reg: dict | None = None) -> Selection:
    reg = registry() if reg is None else reg
    year = int(year)
    if year not in reg["eras"]:
        return Selection(year, state, koppen, (), (), (), "", "", f"{year}년은 상세 지도 자산이 등록된 시대가 아닙니다")
    style, match = None, ""
    for s in reg["styles"]:
        if state in s.get("states", {}).get(str(year), ()):
            style, match = s, "exact"
        elif state in s.get("approved_approximations", {}).get(str(year), ()):
            style, match = s, "approved_approximation"
        if style is not None:
            break

    def built(cat: str) -> tuple[str, ...]:
        if style is None:
            return ()
        return tuple(sorted(a["id"] for a in reg["assets"]
                            if a["category"] == cat and a["style"] == style["id"] and year in a["years"]))

    nature = tuple(sorted(a["id"] for a in reg["assets"] if a["category"] == "nature"
                          and any(koppen.startswith(c) for c in a["climates"])
                          and (a.get("years") is None or year in a["years"])))
    dw = built("dwelling")
    reason = "" if dw else f"{year}년 이 주에 승인된 주거 모델이 없습니다"
    return Selection(year, state, koppen, dw, built("facility"), nature, style["id"] if style else "", match, reason)


def state_uid(year: int, state: str, reg: dict | None = None) -> int | None:
    """The permanent region uid of a registered state in that year (None: not registered)."""
    reg = registry() if reg is None else reg
    return reg["state_uids"].get(str(int(year)), {}).get(state)


def scene_problems(raw: dict, year: int, state: str, reg: dict | None = None) -> list[str]:
    """Why a scene may not be shown for this year and state ([] = it may)."""
    pilot = PILOTS.get(raw.get("id"))
    given = [k for k in YEAR_FIELDS if k in raw]  # present counts, whatever the value (null and {} too)
    if pilot is not None and given:
        return [f"검수된 1836년 장면에 없어야 할 연도별 정보가 있습니다: {', '.join(given)}"]
    if not given:  # built before this registry: only the reviewed pilots, each exactly as it was
        if pilot is None or pilot != (raw.get("state"), raw.get("region_uid")):
            return ["연도별 주 정보(states_by_year)가 없는 장면입니다"]
        return [] if int(year) == 1836 and state == pilot[0] else [f"1836년 {pilot[0]} 전용 장면입니다"]
    reg = registry() if reg is None else reg
    table, uids = raw.get("states_by_year"), raw.get("region_uid_by_year")
    if not isinstance(table, dict) or not table:
        return ["연도별 주 정보(states_by_year)가 비었거나 잘못됐습니다"]
    if table.get(str(int(year))) != state:
        return [f"{year}년 {state}의 장면이 아닙니다"]
    if not isinstance(uids, dict) or set(uids) != set(table):
        return ["연도별 지역 번호(region_uid_by_year)가 없거나 빠졌습니다 (tools/m5d_detail_world.py build로 다시 만드세요)"]
    wrong = sorted(y for y, c in table.items() if type(uids[y]) is not int or uids[y] != state_uid(int(y), c, reg))
    if wrong:
        return [f"지역 번호가 등록부와 다릅니다: {', '.join(wrong)}년"]
    sel = select(year, state, str(raw.get("koppen", "")), reg)
    out = []
    houses = {h["model"] for h in raw.get("houses", [])}
    bad = sorted(houses - set(sel.dwellings))
    if bad:
        out.append(f"이 주·연도에 등록되지 않은 주거 모델: {', '.join(bad)}")
    fac = {f["model"] for f in raw.get("facilities", []) if f.get("model")}
    if fac - set(sel.facilities):
        out.append(f"이 주·연도에 등록되지 않은 시설 모델: {', '.join(sorted(fac - set(sel.facilities)))}")
    used = {raw["nature_models"][n["e"]] for n in raw.get("nature", [])}
    if used - set(sel.nature):
        out.append(f"이 기후({raw.get('koppen')})에 등록되지 않은 자연물: {', '.join(sorted(used - set(sel.nature)))}")
    if raw.get("region_kind") == "natural":
        extra = [k for k in ("houses", "roads", "fields", "facilities") if raw.get(k)]
        if extra:
            out.append(f"자연 장면에 근거 없는 요소가 있습니다: {', '.join(extra)}")
    elif not houses:
        out.append("취락 장면에 주거가 없습니다")
    return out
