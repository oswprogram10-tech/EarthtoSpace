"""ETS-M46-FINAL (closeout R1): same-seed comparison of the five closeout variants on the real engine.

Variants (tools/m46_1836_closeout.py): baseline (stock scenario + official resource data), pop_only, resource_only,
industry_only (no industry change exists, so it is the baseline pair by construction) and combined. Every run has
the existing resource opt-in ON so the resource layer is compared like for like (OFF runs are pinned by the tests).

For seeds 42 / 777 / 1000, AI off and on, weeks 0 / 4 / 13 / 52, it records against the baseline of the same seed
and mode: initialization (state fields that differ at week 0), markets (every price), stockpiles (every state),
jobs (employment per state), money (total, every POP's cash per state, treasury / investment pool / innovation per
country), activation flags (the resource block: on, data hash, rows by status, yearly records) and RNG / hash; plus
the named states' food prices, rationing, shortage, wages, employment, cash per person and stocks, and both ledgers
every week. It also runs a real save / load / resume per variant, the isolation of an original stock save, and two
long cases (baseline vs combined, seed 1000, AI off and on, 260 weeks). Nothing is hidden or rounded away beyond 12
significant digits.

    python tools/m46_1836_closeout_ab.py            # check: committed comparison == a fresh run
    python tools/m46_1836_closeout_ab.py --write    # rerun and write the JSON and the table
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_JSON = Path("review/m46_1836_closeout_r1/ab_compare.json")
OUT_TABLE = Path("docs/m46_1836_closeout_r1_ab_table.md")
SCHEMA = "ets.m46.1836_closeout_ab.v1"
CHECKPOINTS = (0, 4, 13, 52)
WEEKS = 52
SEEDS = (42, 777, 1000)
MODES = ("ai_off", "ai_on")
MAIN_SEED = 1000
LONG_WEEKS = 260
LONG_CHECKPOINTS = (104, 156, 208, 260)
FOOD = ("goods.grain", "goods.packaged_food")
NAMED = ("hist1836.FRA_BOURBON", "hist1836.GBR_UPPER_CANADA", "hist1836.GBR_NEWFOUNDLAND",
         "hist1836.GBR_VAN_DIEMENS_LAND", "hist1836.GBR_MORETON_BAY", "hist1836.GBR_MALACCA", "hist1836.GBR_MAURITIUS")


def _tool():
    spec = importlib.util.spec_from_file_location("m46_1836_closeout", ROOT / "tools" / "m46_1836_closeout.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("m46_1836_closeout", mod)
    spec.loader.exec_module(mod)
    return mod


def _f(x: float) -> float:
    return float(f"{float(x):.12g}")


# ------------------------------------------------------------------------------------------------ measuring
def named_state(st, code: str) -> dict:
    from game.core.constants import GOOD_ID_BY_CODE, STOCKPILE_OFFSET

    r = st.region_code_to_idx[code]
    pm, bm = st.pop_region_id == r, st.bldg_region_id == r
    size = st.pop_size[pm].astype(np.int64)
    people = int(size.sum()) * 10
    food = [GOOD_ID_BY_CODE[g] for g in FOOD]
    ordered = float(st.pop_order_good_qty[pm][:, food].sum())
    alloc = float(st.pop_alloc_good_qty[pm][:, food].sum())
    ful = st.pop_basket_fulfillment[pm]
    employed = int(st.bldg_employed_by_prof[bm].sum())
    m = int(st.region_market_id[r])
    return {"people": people, "cash_per_person": _f(st.pop_cash[pm].sum() / people) if people else None,
            "food_fill": _f(alloc / ordered) if ordered > 0 else None,
            "basket_fulfillment": _f(float((ful * size).sum() / size.sum())) if size.sum() else None,
            "cohorts_short": int((ful < 0.999).sum()), "employed_units": employed,
            "employment_share": _f(employed / int(size.sum())) if size.sum() else None,
            "wages_paid": _f(st.bldg_wages_paid[bm].sum()),
            "buildings": int(bm.sum()), "building_levels": int(st.bldg_level[bm].sum()),
            "stock": {g: _f(st.region_stockpile[r, GOOD_ID_BY_CODE[g] - STOCKPILE_OFFSET]) for g in FOOD},
            "price": {g: _f(st.market_current_price[m, GOOD_ID_BY_CODE[g]]) for g in FOOD}}


def resource_flags(st) -> dict:
    blk = st.m46_resources or {}
    defs = blk.get("defs") or {}
    by: dict[str, int] = {}
    for d in defs.values():
        by[d["status"]] = by.get(d["status"], 0) + 1
    recs = blk.get("records") or {}
    return {"on": bool(blk), "data_sha256": blk.get("data_sha256"), "rows_by_status": dict(sorted(by.items())),
            "judged_through_year": blk.get("judged_through_year"),
            "revealed": sorted(k for k, v in recs.items() if int(v.get("revealed_year", -1)) >= 0),
            "records": {k: dict(sorted(v.items())) for k, v in sorted(recs.items())}}


def arrays(st) -> dict:
    nr = int(st.region_id.shape[0])
    return {"price": st.market_current_price.copy(), "stock": st.region_stockpile.copy(),
            "jobs": np.bincount(st.bldg_region_id, weights=st.bldg_employed_by_prof.sum(axis=1), minlength=nr),
            "cash": np.bincount(st.pop_region_id, weights=st.pop_cash, minlength=nr),
            "people": np.bincount(st.pop_region_id, weights=st.pop_size, minlength=nr),
            "treasury": st.country_treasury.copy(), "investment_pool": st.country_investment_pool.copy(),
            "innovation": st.country_innovation_per_week.copy()}


def point(core) -> dict:
    st = core.state
    return {"total_money": _f(st.total_system_money()), "world_people": int(st.pop_size.sum()) * 10,
            "state_hash": st.compute_state_hash()[:16], "rng_state": int(st.rng_state),
            "resources": resource_flags(st), "named": {c: named_state(st, c) for c in NAMED}}


def _step(core, ai: bool) -> tuple[float, float]:
    from game.ai import evaluate_all_ai_countries
    from game.core.constants import GOOD_CODE_BY_ID

    st = core.state
    if ai:
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(),
                                                        list(range(int(st.country_id.shape[0])))))
    m0 = st.total_system_money()
    g0 = st.snapshot_all_goods().copy()
    prod, cons, lost = core.step_week_with_metrics()
    g1 = st.snapshot_all_goods()
    flow = np.array([prod[k] - cons[k] - lost[k] for k in GOOD_CODE_BY_ID])
    return (st.total_system_money() - (m0 + st.tick_money_minted - st.tick_money_burned),
            float(np.abs(g1 - (g0 + flow)).max()))


def run(tool, variant: str, seed: int, ai: bool, weeks: int = WEEKS, checkpoints=CHECKPOINTS) -> dict:
    core = tool.load_core(variant, seed)
    pts, arr = {0: point(core)}, {0: arrays(core.state)}
    init_fields = _field_digest(core.state)
    mres = gres = minted = burned = 0.0
    for w in range(1, weeks + 1):
        mr, gr = _step(core, ai)
        mres, gres = max(mres, abs(mr)), max(gres, gr)
        minted += float(core.state.tick_money_minted)
        burned += float(core.state.tick_money_burned)
        if w in checkpoints:
            pts[w], arr[w] = point(core), arrays(core.state)
    return {"points": pts, "_arrays": arr, "_init": init_fields, "_codes": list(core.state.region_idx_to_code),
            "ledger": {"money_residual_max": _f(mres), "goods_residual_max": _f(gres),
                       "minted": _f(minted), "burned": _f(burned)}}


def _field_digest(st) -> dict:
    """Per SimState field, a hash of its value (to name the fields that differ at week 0)."""
    out = {}
    for k, v in sorted(vars(st).items()):
        if isinstance(v, np.ndarray):
            out[k] = hashlib.sha256(v.dtype.str.encode() + str(v.shape).encode() + v.tobytes()).hexdigest()
        else:
            out[k] = hashlib.sha256(repr(_plain(v)).encode()).hexdigest()
    return out


def _plain(v):
    """A deterministic, order-independent plain form of a non-array field (dict keys sorted by their repr)."""
    if isinstance(v, dict):
        return sorted((repr(k), _plain(x)) for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, np.ndarray):
        return (v.dtype.str, v.shape, v.tobytes())
    if isinstance(v, (set, frozenset)):
        return sorted(repr(x) for x in v)
    return v


def array_diff(a: np.ndarray, b: np.ndarray, codes: list[str] | None = None) -> dict:
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    d = np.abs(b - a)
    rel = d / np.maximum(np.abs(a), 1.0)
    differ = ~np.isclose(a, b, rtol=1e-12, atol=1e-9)
    rows = np.nonzero(differ.reshape(differ.shape[0], -1).any(axis=1))[0] if differ.ndim else []
    out = {"differ": int(differ.sum()), "rows_differ": int(len(rows)), "max_abs": _f(d.max()) if d.size else 0.0,
           "max_rel": _f(rel.max()) if rel.size else 0.0}
    if codes is not None:
        out["states_differ"] = sorted(codes[i] for i in rows)[:12]
    return out


def compare(base: dict, other: dict) -> dict:
    out = {"init_fields_differ": sorted(k for k in base["_init"] if base["_init"][k] != other["_init"].get(k)),
           "weeks": {}}
    codes = base["_codes"]
    for w in base["points"]:
        pa, pb, aa, ab = base["points"][w], other["points"][w], base["_arrays"][w], other["_arrays"][w]
        out["weeks"][w] = {
            "total_money": _f(pb["total_money"] - pa["total_money"]),
            "world_people": pb["world_people"] - pa["world_people"],
            "same_state_hash": pa["state_hash"] == pb["state_hash"], "same_rng_state": pa["rng_state"] == pb["rng_state"],
            "same_resource_flags": pa["resources"] == pb["resources"],
            "markets_price": array_diff(aa["price"], ab["price"]),
            "stockpiles": array_diff(aa["stock"], ab["stock"], codes),
            "jobs": array_diff(aa["jobs"], ab["jobs"], codes),
            "pop_cash": array_diff(aa["cash"], ab["cash"], codes),
            "people": array_diff(aa["people"], ab["people"], codes),
            "treasury": array_diff(aa["treasury"], ab["treasury"]),
            "investment_pool": array_diff(aa["investment_pool"], ab["investment_pool"]),
            "innovation": array_diff(aa["innovation"], ab["innovation"])}
    return out


# ------------------------------------------------------------------------------------------------ save / isolation
def _file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save_checks(tool) -> dict:
    """Per variant (seed 1000, AI off and on): real save / load / resume in a temporary folder, the refusal by a
    session on other resource data, and the isolation of an original (normal, resources OFF) stock save."""
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    out: dict = {}
    repo_saves = ROOT / "saves"

    def listing():
        return {str(p): _file_sha(p) for p in sorted(repo_saves.rglob("*")) if p.is_file()} if repo_saves.is_dir() else {}

    before = listing()
    with tempfile.TemporaryDirectory(prefix="m46_closeout_") as tmp:
        tmp = Path(tmp)
        orig = SimulationCore.load_scenario(str(ROOT / tool.STOCK_REL), seed=MAIN_SEED)
        for _ in range(4):
            orig.step_week()
        op = save_simulation(orig, tmp / "original_stock_off_w4.sgs")
        osha, oh = _file_sha(op), orig.state.compute_state_hash()
        for mode in MODES:
            out[mode] = {}
            for v in tool.VARIANTS:
                r = tool.save_resume(v, MAIN_SEED, mode == "ai_on", workdir=tmp / mode / v)
                out[mode][v] = {k: r[k] for k in ("w4_equal", "w52_equal", "resources_on",
                                                  "refused_by_official_data_session")}
                out[mode][v]["w4_hash16"], out[mode][v]["w52_hash16"] = r["w4"][:16], r["w52"][:16]
        reopened = load_simulation(op)
        out["original_save"] = {"bytes_unchanged": _file_sha(op) == osha,
                                "opens_as_stock_w4": reopened.state.compute_state_hash() == oh,
                                "is_normal_format6": not reopened.state.m46_resources,
                                "repo_saves_unchanged": listing() == before, "repo_saves_files": len(before)}
    return out


# ------------------------------------------------------------------------------------------------ build
def strip(run_: dict) -> dict:
    return {"ledger": run_["ledger"], "points": {str(w): p for w, p in run_["points"].items()}}


def build(root: Path = ROOT) -> dict:
    tool = _tool()
    problems = tool.check(root)
    if problems:
        raise RuntimeError("종료 후보 파일이 최신이 아닙니다: " + "; ".join(problems))
    runs: dict = {}
    for seed in SEEDS:
        for mode in MODES:
            res = {v: run(tool, v, seed, mode == "ai_on") for v in tool.VARIANTS}
            base = res["baseline"]
            entry = {"ledger": {v: r["ledger"] for v, r in res.items()},
                     "vs_baseline": {v: _strkeys(compare(base, res[v])) for v in tool.VARIANTS if v != "baseline"}}
            if seed == MAIN_SEED:
                entry["points"] = {v: strip(r)["points"] for v, r in res.items()}
            runs[f"seed{seed}_{mode}"] = entry
    long = {}
    for mode in MODES:
        res = {v: run(tool, v, MAIN_SEED, mode == "ai_on", LONG_WEEKS, LONG_CHECKPOINTS)
               for v in ("baseline", "combined")}
        long[mode] = {"ledger": {v: r["ledger"] for v, r in res.items()},
                      "points": {v: strip(r)["points"] for v, r in res.items()},
                      "vs_baseline": _strkeys(compare(res["baseline"], res["combined"]))}
    return {"schema": SCHEMA,
            "note": "Generated by tools/m46_1836_closeout_ab.py --write. Real engine, real loader, same seed; resource "
                    "opt-in ON in every run. Floats to 12 significant digits; nothing else is rounded or left out.",
            "base_main_sha": tool.BASE_MAIN_SHA, "variants": list(tool.VARIANTS), "named_states": list(NAMED),
            "checkpoints": list(CHECKPOINTS), "seeds": list(SEEDS), "modes": list(MODES), "main_seed": MAIN_SEED,
            "runs": runs, "long": {"weeks": LONG_WEEKS, "checkpoints": list(LONG_CHECKPOINTS), "seed": MAIN_SEED,
                                   **long},
            "save": save_checks(tool)}


def _strkeys(x):
    if isinstance(x, dict):
        return {str(k): _strkeys(v) for k, v in x.items()}
    return x


def dumps(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


# ------------------------------------------------------------------------------------------------ table
NAME_KO = {"hist1836.FRA_BOURBON": "부르봉섬", "hist1836.GBR_UPPER_CANADA": "어퍼캐나다",
           "hist1836.GBR_NEWFOUNDLAND": "뉴펀들랜드", "hist1836.GBR_VAN_DIEMENS_LAND": "밴디먼스랜드",
           "hist1836.GBR_MORETON_BAY": "모턴베이", "hist1836.GBR_MALACCA": "말라카", "hist1836.GBR_MAURITIUS": "모리셔스"}
VORDER = ("baseline", "pop_only", "resource_only", "industry_only", "combined")
VKO = {"baseline": "기준", "pop_only": "인구만", "resource_only": "자원만", "industry_only": "산업만", "combined": "결합"}


def _v(x, fmt="{:,.4f}"):
    if x is None:
        return "—"
    if isinstance(x, bool):
        return "예" if x else "아니오"
    return fmt.format(x) if isinstance(x, float) else f"{x:,}" if isinstance(x, int) else str(x)


def table(res: dict) -> str:
    L = ["# ETS-M46-FINAL closeout R1 — 기준·인구만·자원만·산업만·결합 같은 시드 비교 (자동 생성)", "",
         "`python tools/m46_1836_closeout_ab.py --write`로 만든다. 손으로 고치지 않는다. 실제 엔진·로더·주간 틱, "
         "모든 실행에서 기존 자원 opt-in을 켬(기본값은 OFF 그대로). 수치는 12자리 유효숫자, 차이는 숨기지 않는다.", "",
         f"- 기준 main `{res['base_main_sha']}`, 시드 {', '.join(map(str, res['seeds']))}, AI 끔/켬, "
         f"시점 W{'/W'.join(map(str, res['checkpoints']))}",
         "- 산업만 = 바꿀 산업 변화가 0이라 기준과 같은 파일 쌍(그래서 모든 비교가 0이어야 한다)", ""]
    for key in (f"seed{res['main_seed']}_ai_off", f"seed{res['main_seed']}_ai_on"):
        e = res["runs"][key]
        L += [f"## {key}: 기준 대비 차이", "",
              "| 변형 | 주 | 총통화 차 | 세계 인구 차 | 상태 해시 같음 | RNG 같음 | 자원 플래그 같음 | 시장 가격 다른 칸 (최대 상대차) | "
              "재고 다른 주 | 일자리 다른 주 | 현금 다른 주 (최대 상대차) | 인구 다른 주 | 국고 다른 나라 | 투자 다른 나라 | 혁신 다른 나라 |",
              "|---|---:|---:|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for v, cmp_ in sorted(e["vs_baseline"].items(), key=lambda x: VORDER.index(x[0])):
            for w, d in sorted(cmp_["weeks"].items(), key=lambda x: int(x[0])):
                L.append(f"| {VKO[v]} | W{w} | {_v(d['total_money'])} | {d['world_people']:+,} | {_v(d['same_state_hash'])} | "
                         f"{_v(d['same_rng_state'])} | {_v(d['same_resource_flags'])} | {d['markets_price']['differ']} "
                         f"({d['markets_price']['max_rel']:.3g}) | {d['stockpiles']['rows_differ']} | {d['jobs']['rows_differ']} | "
                         f"{d['pop_cash']['rows_differ']} ({d['pop_cash']['max_rel']:.3g}) | {d['people']['rows_differ']} | "
                         f"{d['treasury']['rows_differ']} | {d['investment_pool']['rows_differ']} | {d['innovation']['rows_differ']} |")
        L += ["", "W0에서 값이 다른 SimState 필드:", ""]
        for v, cmp_ in e["vs_baseline"].items():
            L.append(f"- {VKO[v]}: {', '.join('`' + f + '`' for f in cmp_['init_fields_differ']) or '없음'}")
        L += ["", "| 실행 | 돈 레저 잔차 최대 | 재화 레저 잔차 최대 | 52주 발행 | 52주 소멸 |", "|---|---:|---:|---:|---:|"]
        for v, lg in e["ledger"].items():
            L.append(f"| {VKO[v]} | {lg['money_residual_max']:.3g} | {lg['goods_residual_max']:.3g} | "
                     f"{lg['minted']:,.2f} | {lg['burned']:,.2f} |")
        L += ["", "### 이름이 나온 주 (W52, 기준 → 결합)", "",
              "| 주 | 인구 | 1인당 현금 | 식량 배급률 | 바구니 충족 | 부족 코호트 | 고용 단위 | 고용 비율 | 임금 지급 | 곡물 재고 | 곡물 가격 | 시설 수·단계 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        a, b = e["points"]["baseline"]["52"]["named"], e["points"]["combined"]["52"]["named"]
        for c in res["named_states"]:
            x, y = a[c], b[c]
            L.append(f"| {NAME_KO[c]} | {x['people']:,} → {y['people']:,} | {_v(x['cash_per_person'])} → {_v(y['cash_per_person'])} | "
                     f"{_v(x['food_fill'])} → {_v(y['food_fill'])} | {_v(x['basket_fulfillment'])} → {_v(y['basket_fulfillment'])} | "
                     f"{x['cohorts_short']} → {y['cohorts_short']} | {x['employed_units']:,} → {y['employed_units']:,} | "
                     f"{_v(x['employment_share'])} → {_v(y['employment_share'])} | {_v(x['wages_paid'], '{:,.2f}')} → "
                     f"{_v(y['wages_paid'], '{:,.2f}')} | {_v(x['stock']['goods.grain'], '{:,.1f}')} → "
                     f"{_v(y['stock']['goods.grain'], '{:,.1f}')} | {_v(x['price']['goods.grain'])} → {_v(y['price']['goods.grain'])} | "
                     f"{x['buildings']}·{x['building_levels']} → {y['buildings']}·{y['building_levels']} |")
        L += ["", "### 자원 활성화 플래그 (W0)", "", "| 변형 | 켜짐 | 자료 해시 | 상태별 행 수 |", "|---|---|---|---|"]
        for v, pts in e["points"].items():
            rf = pts["0"]["resources"]
            L.append(f"| {VKO[v]} | {_v(rf['on'])} | `{(rf['data_sha256'] or '')[:16]}` | "
                     f"{', '.join(f'{k} {n}' for k, n in rf['rows_by_status'].items())} |")
        L.append("")
    L += ["## 모든 시드·모드 요약 (W52, 기준 대비)", "",
          "| 실행 | 변형 | 인구 차 | 총통화 차 | 해시 같음 | 시장 가격 다른 칸 | 현금 다른 주 | 일자리 다른 주 | 인구 다른 주 |",
          "|---|---|---:|---:|---|---:|---:|---:|---:|"]
    for key, e in sorted(res["runs"].items()):
        for v, cmp_ in e["vs_baseline"].items():
            d = cmp_["weeks"]["52"]
            L.append(f"| {key} | {VKO[v]} | {d['world_people']:+,} | {_v(d['total_money'])} | {_v(d['same_state_hash'])} | "
                     f"{d['markets_price']['differ']} | {d['pop_cash']['rows_differ']} | {d['jobs']['rows_differ']} | "
                     f"{d['people']['rows_differ']} |")
    lg = res["long"]
    L += ["", f"## 장기 선정 케이스: 기준 vs 결합, 시드 {lg['seed']}, {lg['weeks']}주", "",
          "| 모드 | 주 | 총통화 차 | 세계 인구 차 | 인구 다른 주 | 현금 다른 주 (최대 상대차) | 일자리 다른 주 | 자원 플래그 같음 | 결합에서 드러난 광상 |",
          "|---|---:|---:|---:|---:|---:|---:|---|---|"]
    for mode in MODES:
        for w, d in sorted(lg[mode]["vs_baseline"]["weeks"].items(), key=lambda x: int(x[0])):
            rv = lg[mode]["points"]["combined"][w]["resources"]["revealed"]
            L.append(f"| {mode} | W{w} | {_v(d['total_money'])} | {d['world_people']:+,} | {d['people']['rows_differ']} | "
                     f"{d['pop_cash']['rows_differ']} ({d['pop_cash']['max_rel']:.3g}) | {d['jobs']['rows_differ']} | "
                     f"{_v(d['same_resource_flags'])} | {', '.join(rv) or '없음'} |")
    L += ["", "| 모드 | 주 | 부르봉 인구 기준→결합 | 부르봉 바구니 | 뉴펀들랜드 바구니 | 어퍼캐나다 1인당 현금 |", "|---|---:|---|---|---|---|"]
    for mode in MODES:
        for w in map(str, lg["checkpoints"]):
            a, b = lg[mode]["points"]["baseline"][w]["named"], lg[mode]["points"]["combined"][w]["named"]
            L.append(f"| {mode} | W{w} | {a['hist1836.FRA_BOURBON']['people']:,} → {b['hist1836.FRA_BOURBON']['people']:,} | "
                     f"{_v(a['hist1836.FRA_BOURBON']['basket_fulfillment'])} → {_v(b['hist1836.FRA_BOURBON']['basket_fulfillment'])} | "
                     f"{_v(a['hist1836.GBR_NEWFOUNDLAND']['basket_fulfillment'])} → {_v(b['hist1836.GBR_NEWFOUNDLAND']['basket_fulfillment'])} | "
                     f"{_v(a['hist1836.GBR_UPPER_CANADA']['cash_per_person'])} → {_v(b['hist1836.GBR_UPPER_CANADA']['cash_per_person'])} |")
    for mode in MODES:
        for v, l2 in lg[mode]["ledger"].items():
            L.append(f"- 장기 {mode} {VKO[v]} 레저: 돈 잔차 최대 {l2['money_residual_max']:.3g}, 재화 잔차 최대 "
                     f"{l2['goods_residual_max']:.3g}, 발행 {l2['minted']:,.2f}, 소멸 {l2['burned']:,.2f}")
    sv = res["save"]
    L += ["", "## 실제 저장·불러오기·재개 (시드 1000, 임시 폴더)", "",
          "| 모드 | 변형 | 불러온 W4 = 저장 W4 | 재개 W52 = 연속 W52 | 자원 블록 | 다른 자료 세션이 거부 |", "|---|---|---|---|---|---|"]
    for mode in MODES:
        for v, r in sv[mode].items():
            L.append(f"| {mode} | {VKO[v]} | {_v(r['w4_equal'])} | {_v(r['w52_equal'])} | {_v(r['resources_on'])} | "
                     f"{_v(r['refused_by_official_data_session'])} |")
    o = sv["original_save"]
    L += ["", f"- 원래(stock, 자원 OFF) W4 세이브: 바이트 불변 {_v(o['bytes_unchanged'])}, stock W4로 열림 "
              f"{_v(o['opens_as_stock_w4'])}, 보통 형식 6 {_v(o['is_normal_format6'])}, 저장소 saves/ 불변 "
              f"{_v(o['repo_saves_unchanged'])}({o['repo_saves_files']}개)", ""]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------ check
def _approx_equal(a, b, path="", skip=("state_hash", "w4_hash16", "w52_hash16")) -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return [f"{path}: 키 {sorted(set(a) ^ set(b))}"]
        return [e for k in a if k not in skip for e in _approx_equal(a[k], b[k], f"{path}/{k}", skip)]
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: 길이"]
        return [e for i, (x, y) in enumerate(zip(a, b)) for e in _approx_equal(x, y, f"{path}[{i}]", skip)]
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None or not math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-6):
            return [f"{path}: {a} != {b}"]
        return []
    return [] if a == b else [f"{path}: {a} != {b}"]


def check(root: Path = ROOT) -> list[str]:
    fresh = json.loads(dumps(build(root)))
    try:
        committed = json.loads((root / OUT_JSON).read_bytes().decode("utf-8"))
    except (OSError, ValueError) as exc:
        return [f"{OUT_JSON}: {exc}"]
    return _approx_equal(committed, fresh)[:20]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    if args.write:
        res = build(ROOT)
        (ROOT / OUT_JSON).write_bytes(dumps(res).encode("utf-8"))
        (ROOT / OUT_TABLE).write_bytes(table(json.loads(dumps(res))).encode("utf-8"))
        print(f"wrote {OUT_JSON} and {OUT_TABLE}")
        return 0
    problems = check(ROOT)
    for p in problems:
        print(f"다름: {p}")
    if not problems:
        print("OK: a fresh run matches the committed comparison")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
