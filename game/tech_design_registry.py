"""M4-3A offline technology registry pilot: the 124 design rows next to the 20 runtime techs (ETS-M43-A).

Read only by tools and tests. The engine, saves, snapshot, UI and AI never import this module, and nothing here
changes the 20-slot runtime (ids, slot order, costs, prerequisites, effects, save arrays).

* ``data/tech/m43_design_registry_124.json``: the canon's 124 technology rows (design v4.4 5.3-5.5). Name, era and
  track are confirmed; permanent id, exact prerequisites, cost, effects and realism tier are not (null). Each row
  has a temporary ``review_key`` that is never a play or save id.
* ``data/tech/m43_runtime_crosswalk.json``: each runtime tech with a frozen copy of its definition, its class
  (confirmed same / candidate / 1:N / N:1 / runtime-only) and the design rows it may stand for.

``validate_*`` return Korean error strings (empty list = valid). ``runtime_effect_probe`` measures which runtime
techs change game behaviour by flipping ownership on a real loaded scenario; a helper function whose value changes
counts as an effect only when some game code outside its own module calls it (``game_call_sites``). Helpers with no
such caller (``UNWIRED_HELPERS``) are reported apart by ``unwired_helper_probe`` as unconnected side calculations.
``propulsion_paths`` separates where the propulsion tier is read (UI display) from the weekly settlement.
``scenario_report`` is the per-country record (owned / researchable now / effects / unsupported) through the real
loader.
"""

from __future__ import annotations

import copy
import json
import re
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "data" / "tech" / "m43_design_registry_124.json"
CROSSWALK_PATH = ROOT / "data" / "tech" / "m43_runtime_crosswalk.json"

TRACKS = ("production", "military", "society")
CLASSES = ("CONFIRMED_SAME", "CANDIDATE", "ONE_TO_MANY", "MANY_TO_ONE", "DESIGN_ONLY", "RUNTIME_ONLY")
EFFECT_STATUS = ("ACTIVE", "PREREQ_ONLY", "NONE")
EFFECT_KINDS = ("mission_gate", "mission_reliability", "advanced_pm_gate", "prereq_of", "reliability_on_complete",
                "launch_cost_mult", "propulsion_tier", "research_mult", "ai_rlv")
# Where an effect kind acts: the weekly simulation / commands, the AI only, or the player's screen only.
EFFECT_PATH_SCOPES = ("SIM", "AI", "UI_DISPLAY")
# Measured helper -> function. Its value changes with the tech, but no game code calls it: a side calculation.
UNWIRED_HELPERS = {"transfer_mult": "get_country_transfer_mult"}
UNCONFIRMED = ("permanent_id", "prereq_ids", "cost", "effects", "realism_tier")
REVIEW_KEY_RE = re.compile(r"^review\.e[1-6]\.(prd|mil|soc)\.\d{2}$")
SCENARIOS = ("data/scenario_1836.json", "data/scenario_1957.json", "data/scenario_2035.json")


@lru_cache(maxsize=1)
def load_registry() -> dict:
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_crosswalk() -> dict:
    return json.loads(CROSSWALK_PATH.read_text(encoding="utf-8"))


def _runtime_specs():
    import game.core  # noqa: F401  (import order: game.space imports back into game.core)
    from game.space.tech import TECH_SPECS

    return TECH_SPECS


# ----------------------------------------------------------------------------------------------- validation
def validate_registry(doc: dict) -> list[str]:
    out: list[str] = []
    rows = doc.get("rows", [])
    exp = doc.get("expected", {})
    if len(rows) != int(exp.get("total", -1)) or len(rows) != 124:
        out.append(f"설계 행 수 {len(rows)} (기대 124)")
    for era, n in exp.get("per_era", {}).items():
        got = sum(1 for r in rows if r.get("era") == int(era))
        if got != n:
            out.append(f"Era {era}: {got}행 (기대 {n})")
    if [exp.get("per_era", {}).get(str(e)) for e in range(1, 7)] != [18, 18, 20, 24, 23, 21]:
        out.append("시대별 기대값이 정본 18/18/20/24/23/21이 아님")
    for tr, n in exp.get("per_track", {}).items():
        got = sum(1 for r in rows if r.get("track") == tr)
        if got != n:
            out.append(f"분야 {tr}: {got}행 (기대 {n})")
    if exp.get("per_track") != {"production": 36, "society": 36, "military": 52}:
        out.append("분야별 기대값이 정본 36/36/52가 아님")
    for era in range(1, 7):  # base 6 per era and track; military additions only from 5.5
        for tr in TRACKS:
            base = [r for r in rows if r.get("era") == era and r.get("track") == tr and r.get("source_section") != "5.5"]
            if len(base) not in ((6,) if (tr != "military" or era in (1, 2, 5, 6)) else (8, 12)):
                out.append(f"Era {era} {tr}: 기본 표 {len(base)}행")
    adds = [r for r in rows if r.get("v36_military_addition") is not None]
    nums = sorted(int(r["v36_military_addition"]) for r in adds)
    if nums != list(range(1, 17)):
        out.append(f"§5.5 추가 16종 번호가 1~16이 아님: {nums}")
    per = {e: sum(1 for r in adds if r["era"] == e) for e in (3, 4, 5, 6)}
    if per != {3: 2, 4: 6, 5: 5, 6: 3} or any(r["track"] != "military" for r in adds):
        out.append(f"§5.5 추가 분포 {per} (기대 3:2 4:6 5:5 6:3, 모두 우주·군사)")
    if any(r.get("source_section") == "5.5" and r["era"] in (3, 4) for r in rows):
        out.append("Era 3~4 §5.5 추가가 §5.3 표와 중복 등록됨")
    keys = [r.get("review_key", "") for r in rows]
    names = [r.get("name_ko", "") for r in rows]
    if len(set(keys)) != len(keys):
        out.append("review_key 중복")
    if len(set(names)) != len(names):
        out.append("표시명 중복")
    runtime_ids = {t.tech_id for t in _runtime_specs()}
    for r in rows:
        k = r.get("review_key", "")
        if not REVIEW_KEY_RE.match(k) or k.startswith("tech.") or k in runtime_ids:
            out.append(f"{k!r}: 임시 검토키 형식이 아님(영구 ID처럼 보이면 안 됨)")
        if r.get("track") not in TRACKS or not (1 <= int(r.get("era", 0)) <= 6) or not r.get("name_ko"):
            out.append(f"{k}: 시대·분야·표시명 누락")
        if bool(r.get("is_speculative")) != (r.get("era") == 6):
            out.append(f"{k}: is_speculative는 Era 6에서만 참(§5.4)")
        for f in UNCONFIRMED:
            if r.get(f) is not None:
                out.append(f"{k}: 미확정 필드 {f}에 값이 들어 있음")
    return out


def validate_crosswalk(cw: dict, reg: dict) -> list[str]:
    out: list[str] = []
    specs = _runtime_specs()
    rt = cw.get("runtime", [])
    if [e.get("slot") for e in rt] != list(range(len(specs))) or len(rt) != 20:
        out.append("런타임 20 슬롯 순서가 대조표와 다름")
    keys = {r["review_key"]: r for r in reg["rows"]}
    for e, t in zip(rt, specs):
        frozen = (e.get("runtime_id"), e.get("name_ko"), e.get("era"), float(e.get("cost", -1)),
                  tuple(e.get("prerequisites", ())), e.get("track"))
        live = (t.tech_id, t.name, t.era, float(t.cost), tuple(t.prerequisites), t.track)
        if frozen != live:
            out.append(f"슬롯 {t.idx}: 런타임 정의가 대조표 고정값과 다름 {live} != {frozen}")
        cls = e.get("class")
        if cls not in CLASSES or cls == "DESIGN_ONLY":
            out.append(f"슬롯 {t.idx}: 런타임 분류가 아님 {cls!r}")
        cands = e.get("design_candidates", [])
        for c in cands:
            row = keys.get(c.get("review_key"))
            if row is None or row["name_ko"] != c.get("name_ko"):
                out.append(f"슬롯 {t.idx}: 없는 설계 행 {c}")
        if cls == "RUNTIME_ONLY" and cands:
            out.append(f"슬롯 {t.idx}: 기존 전용인데 설계 후보가 있음")
        if cls in ("CANDIDATE", "MANY_TO_ONE", "CONFIRMED_SAME") and len(cands) != 1:
            out.append(f"슬롯 {t.idx}: {cls}는 설계 1행이어야 함")
        if cls == "ONE_TO_MANY" and len(cands) < 2:
            out.append(f"슬롯 {t.idx}: 1:N은 설계 2행 이상")
        ev = e.get("evidence", {})
        if cls == "CONFIRMED_SAME" and not all(ev.get(k) == "same" for k in ("name", "effect", "prereq", "save")):
            out.append(f"슬롯 {t.idx}: 확정 동일은 이름·효과·선행·저장 근거가 모두 'same'이어야 함")
        if e.get("runtime_effect_status") not in EFFECT_STATUS or any(k not in EFFECT_KINDS for k in e.get("runtime_effects", [])):
            out.append(f"슬롯 {t.idx}: 효과 상태/종류가 목록에 없음")
        for h in e.get("unwired_helpers", []):
            if h.get("kind") not in UNWIRED_HELPERS or h.get("function") != UNWIRED_HELPERS.get(h.get("kind")):
                out.append(f"슬롯 {t.idx}: 미연결 보조 계산 {h}이 목록에 없음")
            if h.get("kind") in e.get("runtime_effects", []):
                out.append(f"슬롯 {t.idx}: 미연결 보조 계산 {h.get('kind')}을 실제 효과로 적음")
    paths = cw.get("effect_kind_paths", {})
    for k in sorted({k for e in rt for k in e.get("runtime_effects", [])}):
        if paths.get(k, {}).get("scope") not in EFFECT_PATH_SCOPES:
            out.append(f"효과 종류 {k}: 작동 경로(SIM/AI/UI_DISPLAY)가 적혀 있지 않음")
    if paths.get("propulsion_tier", {}).get("settlement") != "UNCONFIRMED":
        out.append("propulsion_tier: 정산 효과는 근거가 확인되지 않음(UNCONFIRMED)으로 적어야 함")
    # N:1 consistency: a design row named by several runtime techs must be marked N:1 on each of them
    named: dict[str, list[int]] = {}
    for e in rt:
        for c in e.get("design_candidates", []):
            named.setdefault(c["review_key"], []).append(int(e["slot"]))
    for k, slots in named.items():
        if len(slots) > 1 and any(rt[s]["class"] != "MANY_TO_ONE" for s in slots):
            out.append(f"{k}: 런타임 {slots}가 함께 가리키는데 N:1로 표시되지 않음")
    return out


def design_row_classes(cw: dict | None = None, reg: dict | None = None) -> dict[str, dict]:
    """review_key -> {"class", "runtime_slots"} for all 124 design rows (DESIGN_ONLY when no runtime names it)."""
    cw = load_crosswalk() if cw is None else cw
    reg = load_registry() if reg is None else reg
    out = {r["review_key"]: {"class": "DESIGN_ONLY", "runtime_slots": []} for r in reg["rows"]}
    for e in cw["runtime"]:
        for c in e["design_candidates"]:
            out[c["review_key"]]["runtime_slots"].append(int(e["slot"]))
            out[c["review_key"]]["class"] = e["class"]
    return out


def summary_counts(cw: dict | None = None, reg: dict | None = None) -> dict:
    cw = load_crosswalk() if cw is None else cw
    rows = design_row_classes(cw, reg)
    rt = {c: sum(1 for e in cw["runtime"] if e["class"] == c) for c in CLASSES}
    ds = {c: sum(1 for v in rows.values() if v["class"] == c) for c in CLASSES}
    eff = {s: sum(1 for e in cw["runtime"] if e["runtime_effect_status"] == s) for s in EFFECT_STATUS}
    return {"runtime_by_class": rt, "design_by_class": ds, "runtime_by_effect_status": eff}


# ----------------------------------------------------------------------------------------------- effect probe
def _load(scenario: str, seed: int = 1000):
    from game.core.engine import SimulationCore

    return SimulationCore.load_scenario(str(ROOT / scenario), seed=seed)


def game_call_sites(func_name: str) -> list[str]:
    """``file:line`` of every call of ``func_name(`` in game/ and build/, outside its own definition (source scan).

    Tests, tools and this registry module are not game paths. Imports and ``__all__`` entries are not calls.
    """
    pat = re.compile(rf"(?<![\w.]){re.escape(func_name)}\(|\.{re.escape(func_name)}\(")
    out: list[str] = []
    for top in ("game", "build"):
        for p in sorted((ROOT / top).rglob("*.py")):
            if p.name == "tech_design_registry.py":
                continue
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if pat.search(line) and not line.lstrip().startswith("def "):
                    out.append(f"{p.relative_to(ROOT).as_posix()}:{i}")
    return out


@lru_cache(maxsize=1)
def _probe() -> tuple[dict[int, frozenset[str]], dict[int, dict[str, float]]]:
    import game.core  # noqa: F401
    from game.ai.profiles import RLV_TECH_IDX
    from game.economy.logistics import get_country_propulsion_tier
    from game.space.missions import ALL_MISSION_SPECS
    from game.space.tech import (
        TECH_SPECS, advance_research_week, get_country_launch_cost_mult, get_country_research_mult,
        get_country_transfer_mult,
    )

    core = _load("data/scenario_2035.json")
    st = core.state
    c = 0
    funcs = {"launch_cost_mult": get_country_launch_cost_mult, "transfer_mult": get_country_transfer_mult,
             "research_mult": get_country_research_mult, "propulsion_tier": get_country_propulsion_tier}
    wired = {k: bool(game_call_sites(f.__name__)) for k, f in funcs.items()}
    found: dict[int, set[str]] = {t.idx: set() for t in TECH_SPECS}
    unwired: dict[int, dict[str, float]] = {t.idx: {} for t in TECH_SPECS}
    for base in (0, 1):  # all off + one on, all on + one off
        for t in TECH_SPECS:
            st.country_tech_owned[c, :] = base
            ref = {k: f(st, c) for k, f in funcs.items()}
            st.country_tech_owned[c, t.idx] = 1 - base
            for k, f in funcs.items():
                if f(st, c) != ref[k]:
                    if wired[k]:
                        found[t.idx].add(k)
                    elif base == 0:  # value with only this tech owned
                        unwired[t.idx][k] = round(float(f(st, c)), 6)
    for t in TECH_SPECS:  # completing the tech: reliability bump beyond the common prestige +15
        s2 = copy.deepcopy(st)
        s2.country_tech_owned[c, :] = 0
        for p in t.prerequisites:
            s2.country_tech_owned[c, p] = 1
        s2.country_active_tech_id[c] = t.idx
        s2.country_tech_progress[c, t.idx] = 1e12
        r0 = float(s2.country_rocket_reliability[c])
        advance_research_week(s2)
        if int(s2.country_tech_owned[c, t.idx]) == 1 and float(s2.country_rocket_reliability[c]) != r0:
            found[t.idx].add("reliability_on_complete")
    for spec in ALL_MISSION_SPECS.values():
        for tid in spec.required_techs:
            found[int(tid)].add("mission_gate")
    for t in TECH_SPECS:
        for p in t.prerequisites:
            found[int(p)].add("prereq_of")
    found[RLV_TECH_IDX].add("ai_rlv")
    for idx in _literal_gate_indices()["pm_and_reliability_gate"]:
        found[idx].update({"advanced_pm_gate", "mission_reliability"})
    return {k: frozenset(v) for k, v in found.items()}, unwired


def runtime_effect_probe() -> dict[int, set[str]]:
    """Which runtime techs change behaviour, measured on the real 2035 state (era 5, every tech in era).

    Flip one tech on (everything else off) or off (everything else on) and compare the real functions; mission
    gates, PM gates and prerequisites come from the real definitions the engine checks. A helper's change counts
    only if game code calls that helper (see ``unwired_helper_probe`` for the rest).
    """
    return {k: set(v) for k, v in _probe()[0].items()}


def unwired_helper_probe() -> dict[int, dict[str, float]]:
    """slot -> {helper kind: value with only that tech owned} for helpers no game code calls (not an effect)."""
    return {k: dict(v) for k, v in _probe()[1].items()}


def propulsion_paths() -> dict:
    """Where the propulsion tier (base multiplier, synodic swing amplitude) is read, by source scan.

    ``ui_display``: callers of ``get_country_propulsion_tier`` (the logistics panel's edge cost and tier label).
    ``path_helper``: ``compute_multihop_path`` (the only other reader) and its game callers.
    ``settlement``: every ``compute_effective_surcharge`` call in market.py with its base/swing arguments; the
    weekly route cost and trade settlement use these, so a literal there means the tech does not reach settlement.
    """
    pat = re.compile(r"compute_effective_surcharge\(\s*float\(edge_delta_v\[\w+\]\),\s*\w+,\s*([^,]+),\s*([^,]+),")
    settle = []
    for i, line in enumerate((ROOT / "game/economy/market.py").read_text(encoding="utf-8").splitlines(), 1):
        if "compute_effective_surcharge(" in line and not line.lstrip().startswith("def "):
            m = pat.search(line)
            settle.append({"at": f"game/economy/market.py:{i}", "base_mult": m.group(1).strip() if m else None,
                           "swing_amp": m.group(2).strip() if m else None})
    literal = all(c["base_mult"] is not None and re.fullmatch(r"[\d.]+", c["base_mult"]) and
                  re.fullmatch(r"[\d.]+", c["swing_amp"] or "") for c in settle)
    tier = game_call_sites("get_country_propulsion_tier")
    helper = "game/economy/logistics.py:"  # compute_multihop_path's own read of the tier
    return {"ui_display": [x for x in tier if not x.startswith(helper)],
            "path_helper": {"reads_tier_at": [x for x in tier if x.startswith(helper)],
                            "game_callers": game_call_sites("compute_multihop_path")},
            "settlement": settle, "settlement_reads_tech": not (settle and literal)}


def _literal_gate_indices() -> dict[str, set[int]]:
    """Literal tech slots the code reads outside game/space/tech.py's own effect functions (source scan)."""
    pat = re.compile(r"country_tech_owned\[[^,\]]+,\s*(\d+)\]")
    out: dict[str, set[int]] = {"all": set(), "pm_and_reliability_gate": set()}
    for p in sorted((ROOT / "game").rglob("*.py")):
        if p.name == "tech_design_registry.py":
            continue
        for m in pat.finditer(p.read_text(encoding="utf-8")):
            out["all"].add(int(m.group(1)))
            if p.name in ("engine.py", "layers.py", "missions.py"):
                out["pm_and_reliability_gate"].add(int(m.group(1)))
    return out


# ----------------------------------------------------------------------------------------------- scenario report
def scenario_report(scenario: str, seed: int = 1000) -> dict:
    """Per starting country, through the real loader: owned, researchable now, effects, unsupported rows."""
    import game.core  # noqa: F401
    from game.ai.layers import _select_best_tech_command
    from game.space.missions import ALL_MISSION_SPECS, can_country_launch_mission
    from game.space.tech import TECH_SPECS, effective_tech_cost, tech_research_block_reason

    core = _load(scenario, seed)
    st = core.state
    cw = load_crosswalk()
    reg = load_registry()
    classes = design_row_classes(cw, reg)
    era = int(st.era)
    snap = core.create_snapshot()
    countries = []
    for c in range(int(st.country_id.shape[0])):
        owned = [t.tech_id for t in TECH_SPECS if int(st.country_tech_owned[c, t.idx]) != 0]
        reasons = {t.tech_id: (tech_research_block_reason(st, c, t.idx) or "OK") for t in TECH_SPECS}
        can = [k for k, v in reasons.items() if v == "OK"]
        effects, helpers = [], []
        paths = cw["effect_kind_paths"]
        for e in cw["runtime"]:
            if e["runtime_id"] in owned and e["runtime_effect_status"] == "ACTIVE":
                effects.append({"runtime_id": e["runtime_id"], "effects": e["runtime_effects"],
                                "scopes": {k: paths[k]["scope"] for k in e["runtime_effects"]}})
            if e["runtime_id"] in owned and e.get("unwired_helpers"):
                helpers.append({"runtime_id": e["runtime_id"], "helpers": [h["kind"] for h in e["unwired_helpers"]]})
        missions = sorted(m for m in ALL_MISSION_SPECS if can_country_launch_mission(st, c, m)[0])
        mission_tech_blocked = sorted(m for m in ALL_MISSION_SPECS
                                      if can_country_launch_mission(st, c, m)[1].startswith("MISSING_TECH"))
        countries.append({
            "row": c, "code": st.country_idx_to_code[c], "uid": int(st.country_uid[c]),
            "innovation_per_week": float(st.country_innovation_per_week[c]),
            "owned": owned, "researchable_now": can,
            "researchable_cost": {k: round(effective_tech_cost(st, c, TECH_SPECS[i].idx), 2)
                                  for i, k in enumerate(t.tech_id for t in TECH_SPECS) if k in can},
            "blocked": {r: sorted(k for k, v in reasons.items() if v == r)
                        for r in sorted(set(reasons.values()) - {"OK"})},
            "owned_active_effects": effects, "owned_unwired_helpers": helpers,
            "missions_launchable_now": missions, "missions_blocked_by_tech": mission_tech_blocked,
            "ai_would_select": getattr(_select_best_tech_command(snap, c, _profile(st, c), 0), "tech_id", None),
        })
    design_in_era = [r for r in reg["rows"] if r["era"] <= era]
    return {
        "scenario": scenario, "scenario_id": _raw(scenario).get("scenario_id", ""), "era": era,
        "start_year": _start_year(scenario), "frontier_cost_mult": float(st.research_frontier_cost_mult),
        "space_paths": {"m2_space_enabled": bool(st.m2_space_enabled), "m3_space_race_enabled": bool(st.m3_space_race_enabled)},
        "countries": countries,
        "design_rows_up_to_era": len(design_in_era),
        "design_rows_up_to_era_unsupported": sum(1 for r in design_in_era if classes[r["review_key"]]["class"] == "DESIGN_ONLY"),
        "design_rows_later_eras_plan_only": sum(1 for r in reg["rows"] if r["era"] > era),
    }


def _profile(st, c: int):
    from game.ai.profiles import get_country_profile

    return get_country_profile(st.country_idx_to_code[c])


def _raw(scenario: str) -> dict:
    return json.loads((ROOT / scenario).read_text(encoding="utf-8"))


def _start_year(scenario: str) -> int:
    return int(_raw(scenario).get("start_year", 0))


# ----------------------------------------------------------------------------------------------- isolated mask math
def pack_mask(bits: list[int] | set[int], n_tech: int) -> np.ndarray:
    """Isolated check of the design's prereq_mask[T, W] word layout (W = ceil(T/64)); not used by the engine."""
    w = (n_tech + 63) // 64
    out = np.zeros(w, dtype=np.uint64)
    for b in bits:
        if not (0 <= int(b) < n_tech):
            raise ValueError(f"bit {b} outside 0..{n_tech - 1}")
        out[int(b) // 64] |= np.uint64(1) << np.uint64(int(b) % 64)
    return out


def unpack_mask(words: np.ndarray, n_tech: int) -> list[int]:
    return [b for b in range(n_tech) if (int(words[b // 64]) >> (b % 64)) & 1]
