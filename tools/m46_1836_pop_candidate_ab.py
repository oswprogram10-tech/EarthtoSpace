"""ETS-M46-1836-POP-CANDIDATE-R1: same-seed comparison of the stock 1836 start (A) with the population candidates (B).

Runs the real engine (SimulationCore.load_scenario on the files, the normal weekly tick, the normal AI when on) for
A = data/scenario_1836.json and B = review/m46_1836_pop_candidate_r1/*.json, seeds 42 / 777 / 1000, AI off and on,
and records at weeks 0 / 4 / 13 / 52, for the three changed states, their markets and the whole world:

  food prices (grain, packaged food), rationing (food allocated / ordered) and shortage (basket fulfilment, cohorts
  short), wages and employment, cash per person, stockpiles, population, total money, and both ledgers every week
  (money: change == minted - burned; goods: change == produced - consumed - lost), plus how many other states differ.

It also checks a temporary save and resume of B (week 4 -> 52 equals the uninterrupted run), that an original save
made from A is not touched and still opens as A, and that the opt-in annual resource discovery judges the same way
in A and B. Differences are written as they are; nothing is hidden or rounded away.

    python tools/m46_1836_pop_candidate_ab.py            # check: committed comparison == a fresh run
    python tools/m46_1836_pop_candidate_ab.py --write    # rerun and write the JSON and the table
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

OUT_JSON = Path("review/m46_1836_pop_candidate_r1/ab_compare_r1.json")
OUT_TABLE = Path("docs/m46_1836_pop_candidate_r1_ab_table.md")
SCHEMA = "ets.m46.1836_pop_candidate_ab.v1"
CHECKPOINTS = (0, 4, 13, 52)
WEEKS = 52
SEEDS = (42, 777, 1000)
MODES = ("ai_off", "ai_on")
MAIN_SEED = 1000
RESOURCE_WEEKS = 157  # three game-year boundaries (1837, 1838, 1839)
FOOD = ("goods.grain", "goods.packaged_food")


def _cand():
    spec = importlib.util.spec_from_file_location("m46_1836_pop_candidate", ROOT / "tools" / "m46_1836_pop_candidate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def scenarios(root: Path = ROOT) -> dict[str, Path]:
    pc = _cand()
    return {"A_stock": root / pc.STOCK_REL, "B_generator_tie": pc.candidate_path("generator_tie", root),
            "B_half_up_tie": pc.candidate_path("half_up_tie", root)}


# ------------------------------------------------------------------------------------------------ measuring
def _f(x: float) -> float:
    """Floats as written (12 significant digits): the comparison is about real differences, not the last bit."""
    return float(f"{float(x):.12g}")


def measure(core, targets: tuple[str, ...]) -> dict:
    from game.core.constants import GOOD_ID_BY_CODE, STOCKPILE_OFFSET

    st = core.state
    ppu = 10
    out = {"week": int(st.current_week), "total_money": _f(st.total_system_money()),
           "world_people": int(st.pop_size.sum()) * ppu, "state_hash": st.compute_state_hash()[:16], "states": {}}
    food_ids = [GOOD_ID_BY_CODE[g] for g in FOOD]
    for code in targets:
        r = st.region_code_to_idx[code]
        pm = st.pop_region_id == r
        bm = st.bldg_region_id == r
        size = st.pop_size[pm].astype(np.int64)
        people = int(size.sum()) * ppu
        m = int(st.region_market_id[r]) if hasattr(st, "region_market_id") else None
        ordered = float(st.pop_order_good_qty[pm][:, food_ids].sum())
        alloc = float(st.pop_alloc_good_qty[pm][:, food_ids].sum())
        ful = st.pop_basket_fulfillment[pm]
        employed = int(st.bldg_employed_by_prof[bm].sum())
        lv = st.bldg_level[bm].astype(np.float64)
        rec = {
            "people": people,
            "cash_total": _f(st.pop_cash[pm].sum()),
            "cash_per_person": _f(st.pop_cash[pm].sum() / people) if people else None,
            "food_ordered": _f(ordered), "food_allocated": _f(alloc),
            "food_fill": _f(alloc / ordered) if ordered > 0 else None,
            "basket_fulfillment": _f(float((ful * size).sum() / size.sum())) if size.sum() else None,
            "cohorts_short": int((ful < 0.999).sum()),
            "employed_units": employed,
            "employment_share": _f(employed / int(size.sum())) if size.sum() else None,
            "wages_paid": _f(st.bldg_wages_paid[bm].sum()),
            "wage_rate_mean": _f(float((st.bldg_wage_rate[bm] * lv).sum() / lv.sum())) if lv.sum() else None,
            "buildings": int(bm.sum()), "building_levels": int(st.bldg_level[bm].sum()),
            "stock": {g: _f(st.region_stockpile[r, GOOD_ID_BY_CODE[g] - STOCKPILE_OFFSET]) for g in FOOD},
        }
        if m is not None:
            rec["market"] = m
            rec["price"] = {g: _f(st.market_current_price[m, GOOD_ID_BY_CODE[g]]) for g in FOOD}
        out["states"][code] = rec
    return out


def _step(core, ai: bool) -> tuple[float, float]:
    """One week; returns (money ledger residual, goods ledger residual max)."""
    from game.ai import evaluate_all_ai_countries
    from game.core.constants import GOOD_CODE_BY_ID

    st = core.state
    if ai:
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(int(st.country_id.shape[0]))))
        core.enqueue_commands(cmds)
    m0 = st.total_system_money()
    g0 = st.snapshot_all_goods().copy()
    prod, cons, lost = core.step_week_with_metrics()
    g1 = st.snapshot_all_goods()
    flow = np.array([prod[k] - cons[k] - lost[k] for k in GOOD_CODE_BY_ID])
    return (st.total_system_money() - (m0 + st.tick_money_minted - st.tick_money_burned),
            float(np.abs(g1 - (g0 + flow)).max()))


def run(path: Path, seed: int, ai: bool, targets: tuple[str, ...], weeks: int = WEEKS) -> dict:
    from game.core.engine import SimulationCore

    core = SimulationCore.load_scenario(str(path), seed=seed)
    points = {0: measure(core, targets)}
    money_res, goods_res, minted, burned = 0.0, 0.0, 0.0, 0.0
    region_pop = []
    for w in range(1, weeks + 1):
        mr, gr = _step(core, ai)
        money_res = max(money_res, abs(mr))
        goods_res = max(goods_res, gr)
        minted += float(core.state.tick_money_minted)
        burned += float(core.state.tick_money_burned)
        if w in CHECKPOINTS:
            points[w] = measure(core, targets)
            st = core.state
            region_pop.append((w, np.bincount(st.pop_region_id, weights=st.pop_size, minlength=st.region_id.shape[0]),
                               np.bincount(st.pop_region_id, weights=st.pop_cash, minlength=st.region_id.shape[0])))
    return {"points": points, "ledger": {"money_residual_max": money_res, "goods_residual_max": goods_res,
                                         "minted": _f(minted), "burned": _f(burned)},
            "_region": region_pop, "_core": core}


def _diff(a, b):
    if isinstance(a, dict):
        return {k: _diff(a[k], b[k]) for k in a if k in b and k not in ("state_hash", "week", "market")}
    if a is None or b is None:
        return None
    return _f(b - a) if isinstance(a, float) or isinstance(b, float) else b - a


def other_state_spill(ra: dict, rb: dict, st, targets: tuple[str, ...]) -> dict:
    """At each checkpoint: how many states other than the targets differ in people / cash between A and B."""
    tset = {st.region_code_to_idx[c] for c in targets}
    out = {}
    for (w, pa, ca), (_, pb, cb) in zip(ra["_region"], rb["_region"]):
        others = [i for i in range(len(pa)) if i not in tset]
        out[w] = {"people_differ": int(sum(pa[i] != pb[i] for i in others)),
                  "cash_differ": int(sum(not math.isclose(ca[i], cb[i], rel_tol=1e-12, abs_tol=1e-9) for i in others)),
                  "max_cash_rel_diff": _f(max((abs(cb[i] - ca[i]) / max(abs(ca[i]), 1.0) for i in others), default=0.0))}
    return out


# ------------------------------------------------------------------------------------------------ save / resume / isolation
def _file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save_resume(paths: dict[str, Path], targets: tuple[str, ...], ai: bool, seed: int = MAIN_SEED) -> dict:
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    def advance(core, n):
        for _ in range(n):
            _step(core, ai)

    out = {}
    with tempfile.TemporaryDirectory(prefix="m46_pop_cand_") as tmp:
        tmp = Path(tmp)
        # an "original" save of the stock game, made first and watched for the whole check
        a = SimulationCore.load_scenario(str(paths["A_stock"]), seed=seed)
        advance(a, 4)
        orig = save_simulation(a, tmp / "original_stock_w4.sgs")
        orig_sha, a_w4 = _file_sha(orig), a.state.compute_state_hash()
        repo_saves = sorted((ROOT / "saves").rglob("*")) if (ROOT / "saves").is_dir() else []
        repo_before = {str(p): _file_sha(p) for p in repo_saves if p.is_file()}
        for name in ("B_generator_tie", "B_half_up_tie"):
            full = SimulationCore.load_scenario(str(paths[name]), seed=seed)
            advance(full, 4)
            b_w4 = full.state.compute_state_hash()
            advance(full, 9)
            h13 = full.state.compute_state_hash()
            advance(full, 39)
            h52 = full.state.compute_state_hash()
            part = SimulationCore.load_scenario(str(paths[name]), seed=seed)
            advance(part, 4)
            sp = save_simulation(part, tmp / f"candidate_{name}_w4.sgs")
            res = load_simulation(sp)
            r_w4 = res.state.compute_state_hash()
            advance(res, 9)
            r13 = res.state.compute_state_hash()
            advance(res, 39)
            r52 = res.state.compute_state_hash()
            out[name] = {"w4_equal_after_load": r_w4 == b_w4, "w13_equal": r13 == h13, "w52_equal": r52 == h52,
                         "differs_from_stock_w4": b_w4 != a_w4, "save_dir_is_temporary": True}
        reopened = load_simulation(orig)
        repo_after = {str(p): _file_sha(p) for p in (sorted((ROOT / "saves").rglob("*"))
                                                    if (ROOT / "saves").is_dir() else []) if p.is_file()}
        out["original_save"] = {"bytes_unchanged": _file_sha(orig) == orig_sha,
                                "opens_as_stock_w4": reopened.state.compute_state_hash() == a_w4,
                                "repo_saves_unchanged": repo_before == repo_after, "repo_saves_files": len(repo_before)}
    return out


def resource_discovery_same(paths: dict[str, Path], seed: int = MAIN_SEED) -> dict:
    """Opt-in annual discovery (official data) in A and each B: the same judgement records after three years."""
    from game.core.engine import SimulationCore
    from game.history import resource_discovery as rd

    blocks = {}
    for name, p in paths.items():
        core = SimulationCore.load_scenario(str(p), seed=seed, resource_discovery=True)
        for _ in range(RESOURCE_WEEKS):
            core.step_week()
        blk = rd.encode(core.state)
        blocks[name] = {"records": blk.get("records"), "judged_through_year": blk.get("judged_through_year"),
                        "errors": rd.errors(core.state)}
    a = blocks["A_stock"]
    return {"weeks": RESOURCE_WEEKS, "judged_through_year": a["judged_through_year"],
            "revealed": sorted(k for k, v in (a["records"] or {}).items() if v.get("revealed_year") is not None),
            **{name: {"same_records_as_A": b["records"] == a["records"],
                      "same_judged_year": b["judged_through_year"] == a["judged_through_year"], "errors": b["errors"]}
               for name, b in blocks.items() if name != "A_stock"},
            "A_errors": a["errors"]}


# ------------------------------------------------------------------------------------------------ build
def build(root: Path = ROOT) -> dict:
    pc = _cand()
    problems = pc.check(root)
    if problems:
        raise RuntimeError("후보 파일이 최신이 아닙니다: " + "; ".join(problems))
    paths = scenarios(root)
    targets = pc.TARGET_CODES
    runs: dict = {}
    for seed in SEEDS:
        for mode in MODES:
            res = {name: run(p, seed, mode == "ai_on", targets) for name, p in paths.items()}
            a = res["A_stock"]
            entry = {"ledger": {n: r["ledger"] for n, r in res.items()}}
            for name in ("B_generator_tie", "B_half_up_tie"):
                b = res[name]
                entry[name] = {
                    "diff_vs_A": {w: _diff(a["points"][w], b["points"][w]) for w in CHECKPOINTS},
                    "other_states": other_state_spill(a, b, a["_core"].state, targets),
                    "same_hash_as_A": {w: a["points"][w]["state_hash"] == b["points"][w]["state_hash"] for w in CHECKPOINTS},
                }
            if seed == MAIN_SEED:
                entry["points"] = {n: r["points"] for n, r in res.items()}
            runs[f"seed{seed}_{mode}"] = entry
    sr = {mode: save_resume(paths, targets, mode == "ai_on") for mode in MODES}
    return {
        "schema": SCHEMA,
        "note": "Generated by tools/m46_1836_pop_candidate_ab.py --write. Real engine, real loader, same seed. Floats "
                "rounded to 12 significant digits; nothing else is rounded or left out.",
        "base_main_sha": pc.BASE_MAIN_SHA, "candidates": {n: str(p.relative_to(root).as_posix()) for n, p in paths.items()},
        "checkpoints": list(CHECKPOINTS), "seeds": list(SEEDS), "modes": list(MODES), "main_seed": MAIN_SEED,
        "targets": list(targets), "runs": runs, "save_resume": sr, "resource_discovery": resource_discovery_same(paths),
    }


def dumps(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


NAME_KO = {"hist1836.FRA_BOURBON": "부르봉섬", "hist1836.GBR_UPPER_CANADA": "어퍼캐나다",
           "hist1836.GBR_NEWFOUNDLAND": "뉴펀들랜드"}


def _v(x, fmt="{:,.4f}"):
    if x is None:
        return "—"
    if isinstance(x, int):
        return f"{x:+,}" if fmt.startswith("{:+") else f"{x:,}"
    return fmt.format(x)


def table(res: dict) -> str:
    L = ["# ETS-M46-1836-POP-CANDIDATE-R1 — A(stock)·B(후보) 같은 시드 비교 (자동 생성)", "",
         "`python tools/m46_1836_pop_candidate_ab.py --write`로 만든다. 손으로 고치지 않는다. 실제 엔진·로더·주간 틱, "
         "AI는 끈 경우와 켠 경우. 수치는 12자리 유효숫자로만 적고, 차이를 숨기거나 버리지 않는다.", "",
         f"- 기준 main `{res['base_main_sha']}`, 시드 {', '.join(map(str, res['seeds']))}, 시점 W{'/W'.join(map(str, res['checkpoints']))}",
         "- B_generator_tie = 뉴펀들랜드 7,370단위(기존 생성기 규칙, 기본), B_half_up_tie = 7,371단위(대안)", ""]
    main = {m: res["runs"][f"seed{res['main_seed']}_{m}"] for m in res["modes"]}
    for mode, entry in main.items():
        L += [f"## 시드 {res['main_seed']}, {'AI 끔' if mode == 'ai_off' else 'AI 켬'} — 세 주의 값(A → B_generator_tie, B−A)", ""]
        for code in res["targets"]:
            L += [f"### {NAME_KO[code]} `{code}`", "",
                  "| 주 | 인구 A | 인구 B | 1인당 현금 A | B | 식량 배급률 A | B | 바구니 충족 A | B | 부족 코호트 A | B | "
                  "고용 단위 A | B | 고용 비율 A | B | 임금 지급 A | B | 곡물 재고 A | B | 가공식품 재고 A | B | 곡물 가격 A | B | 가공식품 가격 A | B |",
                  "|---:|" + "---:|" * 26]
            for w in res["checkpoints"]:
                a = entry["points"]["A_stock"][str(w)]["states"][code]
                b = entry["points"]["B_generator_tie"][str(w)]["states"][code]
                cells = [_v(a["people"]), _v(b["people"]), _v(a["cash_per_person"]), _v(b["cash_per_person"]),
                         _v(a["food_fill"]), _v(b["food_fill"]), _v(a["basket_fulfillment"]), _v(b["basket_fulfillment"]),
                         _v(a["cohorts_short"]), _v(b["cohorts_short"]), _v(a["employed_units"]), _v(b["employed_units"]),
                         _v(a["employment_share"]), _v(b["employment_share"]), _v(a["wages_paid"], "{:,.2f}"),
                         _v(b["wages_paid"], "{:,.2f}"), _v(a["stock"]["goods.grain"], "{:,.1f}"),
                         _v(b["stock"]["goods.grain"], "{:,.1f}"), _v(a["stock"]["goods.packaged_food"], "{:,.1f}"),
                         _v(b["stock"]["goods.packaged_food"], "{:,.1f}"), _v(a["price"]["goods.grain"]),
                         _v(b["price"]["goods.grain"]), _v(a["price"]["goods.packaged_food"]),
                         _v(b["price"]["goods.packaged_food"])]
                L.append(f"| W{w} | " + " | ".join(cells) + " |")
            L.append("")
        L += ["### 전체(세계)와 레저", "",
              "| 주 | 총통화 A | 총통화 B_gen | 차이 | 세계 인구 A | B_gen | 차이 | B_half 인구 차이 | 다른 주 인구 차이(주 수) | 다른 주 현금 차이(주 수) | 다른 주 현금 최대 상대차 | 상태 해시 같음 |",
              "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
        for w in res["checkpoints"]:
            a = entry["points"]["A_stock"][str(w)]
            b = entry["points"]["B_generator_tie"][str(w)]
            h = entry["points"]["B_half_up_tie"][str(w)]
            o = entry["B_generator_tie"]["other_states"].get(str(w), {})
            L.append(f"| W{w} | {a['total_money']:,.2f} | {b['total_money']:,.2f} | {b['total_money'] - a['total_money']:+,.4f} | "
                     f"{a['world_people']:,} | {b['world_people']:,} | {b['world_people'] - a['world_people']:+,} | "
                     f"{h['world_people'] - a['world_people']:+,} | {o.get('people_differ', '—')} | {o.get('cash_differ', '—')} | "
                     f"{o.get('max_cash_rel_diff', '—')} | {'예' if a['state_hash'] == b['state_hash'] else '아니오'} |")
        L += ["", "| 실행 | 돈 레저 잔차 최대 | 재화 레저 잔차 최대 | 52주 발행 | 52주 소멸 |", "|---|---:|---:|---:|---:|"]
        for n, lg in entry["ledger"].items():
            L.append(f"| {n} | {lg['money_residual_max']:.3g} | {lg['goods_residual_max']:.3g} | {lg['minted']:,.2f} | {lg['burned']:,.2f} |")
        L.append("")
    L += ["## 모든 시드·모드의 B−A 차이 요약(W52, 세 주 합)", "",
          "| 실행 | 변형 | 인구 차 | 1인당 현금 차(부르봉/어퍼/뉴펀) | 식량 배급률 차(최대 절댓값) | 부족 코호트 차(합) | 고용 단위 차(합) | 곡물 가격 차(최대 절댓값) | 총통화 차 | 다른 주 인구 차(주 수) |",
          "|---|---|---:|---|---:|---:|---:|---:|---:|---:|"]
    for key, entry in res["runs"].items():
        for name in ("B_generator_tie", "B_half_up_tie"):
            d = entry[name]["diff_vs_A"]["52"]
            sts = d["states"]
            cpp = " / ".join(_v(sts[c]["cash_per_person"]) for c in res["targets"])
            fill = max((abs(sts[c]["food_fill"]) for c in res["targets"] if sts[c]["food_fill"] is not None), default=0.0)
            pr = max(abs(sts[c]["price"]["goods.grain"]) for c in res["targets"])
            L.append(f"| {key} | {name} | {sum(sts[c]['people'] for c in res['targets']):+,} | {cpp} | {fill:.6g} | "
                     f"{sum(sts[c]['cohorts_short'] for c in res['targets']):+d} | {sum(sts[c]['employed_units'] for c in res['targets']):+,} | "
                     f"{pr:.6g} | {d['total_money']:+,.4f} | {entry[name]['other_states']['52']['people_differ']} |")
    L += ["", "## 임시 저장·재개와 원래 세이브 격리(시드 1000)", "",
          "| 모드 | 변형 | 불러온 W4 = 원래 W4 | 재개 W13 = 연속 W13 | 재개 W52 = 연속 W52 | stock W4와 구별됨 |", "|---|---|---|---|---|---|"]
    yn = {True: "예", False: "아니오"}
    for mode, sr in res["save_resume"].items():
        for name in ("B_generator_tie", "B_half_up_tie"):
            x = sr[name]
            L.append(f"| {mode} | {name} | {yn[x['w4_equal_after_load']]} | {yn[x['w13_equal']]} | {yn[x['w52_equal']]} | "
                     f"{yn[x['differs_from_stock_w4']]} |")
        o = sr["original_save"]
        L.append(f"| {mode} | 원래(stock) 세이브 | 바이트 불변 {yn[o['bytes_unchanged']]} | stock W4로 열림 {yn[o['opens_as_stock_w4']]} | "
                 f"저장소 saves/ 불변 {yn[o['repo_saves_unchanged']]}({o['repo_saves_files']}개) | — |")
    rd = res["resource_discovery"]
    L += ["", "## 연 1회 자원 발견(opt-in, 공식 자료) 보존", "",
          f"- {rd['weeks']}주(판정 {rd['judged_through_year']}년까지), A에서 드러난 광상: {', '.join(rd['revealed']) or '없음'}",
          *[f"- {n}: 판정 기록 A와 같음 {yn[rd[n]['same_records_as_A']]}, 판정 연도 같음 {yn[rd[n]['same_judged_year']]}, "
            f"오류 {len(rd[n]['errors'])}" for n in ("B_generator_tie", "B_half_up_tie")]]
    return "\n".join(L) + "\n"


def _approx_equal(a, b, path="") -> list[str]:
    """Committed vs fresh: integers, strings, booleans and hashes exactly; floats to 1e-9 relative."""
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return [f"{path}: 키 {sorted(set(a) ^ set(b))}"]
        return [e for k in a for e in _approx_equal(a[k], b[k], f"{path}/{k}")]
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: 길이"]
        return [e for i, (x, y) in enumerate(zip(a, b)) for e in _approx_equal(x, y, f"{path}[{i}]")]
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
        res = json.loads(dumps(build(ROOT)))
        (ROOT / OUT_JSON).write_text(dumps(res), encoding="utf-8", newline="\n")
        (ROOT / OUT_TABLE).write_text(table(res), encoding="utf-8", newline="\n")
        print(f"wrote {OUT_JSON} and {OUT_TABLE}")
        return 0
    problems = check(ROOT)
    for p in problems:
        print(f"차이: {p}")
    if not problems:
        print("OK: a fresh same-seed run matches the committed comparison")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
