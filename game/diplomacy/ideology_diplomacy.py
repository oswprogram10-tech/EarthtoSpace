"""ETS-M44 action-wise ideology diplomacy (DIP-07/08, design 8.3.19 / 8.3.29). Isolated test setting, OFF by default.

What the canon asks (master v4.4):

* 8.3.19: every diplomatic action is scored on its own, ``Score_a = sum_k w_(a,k) x_k - C_a``. Trade is centred on
  trade, markets and transport, with ideology only a support term. A fixed 65/35 split is forbidden, and so is
  "same ideology -> automatic alliance" or "different ideology -> automatic hostility". No free influence.
* 8.3.29: ``d(i,j) = sum_common w |v_i - v_j| / (4 sum_common w)``. With no common axis the distance is
  undefined and is never treated as 0. Ideology multipliers per action: trade/market .2, defence alliance 1,
  regime conflict 1.5, federation 1.8. ``Cost_ideo = m_a d_AB (1 - .7 H_a)``, with H the real common threat,
  used only for security cooperation (H = 0 elsewhere). When the distance is undefined the term is left out and the
  action is judged on its real programmes, interests, security and trust.
* DIP-08: information has a source, an observation time and a reliability. No automatic reading of private state
  and no AI privilege: the AI and the player use the same verified inputs.

What this module connects (narrowly) and nothing more:

* the one bilateral trade clause of the treaty pilot (``game.diplomacy.treaties``): the sign/decline preference of a
  country that receives a proposal, and the same evaluation shown to the player for proposals and for each open
  proposal. ``Score = x_econ - Cost_ideo`` with ``x_econ`` the existing measured export-duty preference (same sign as
  the old ``pays >= collects``) and ``Cost_ideo = 0.2 d`` (H = 0: trade is not security cooperation).
* Public observation only: a country's representative ideology is the publicly declared ideology of the leader of
  its most powerful interest group that has declared one (power = census population of its professions, a public
  statistic). The private ideology distribution, participation, radicalism and every internal exact value of the
  political runtime are never read. No declared leader (real 1836: no IG leader data at all), zero power or a tie
  between different declared ideologies -> UNMEASURED, and the term is left out (never a guessed neutral).
* AI and UI read the same record (``IdeologyView``), built here from the same ``TreatyView`` the action codes come
  from; the record carries its inputs and its reason text, and the AI acts only on the record's decision.

Not connected (reported, never invented): customs unions (no canonical rule for adding many pairs), mediation (no
dispute or mediation object in the engine, no canonical multiplier), defence alliance, regime conflict, federation
(no such engine actions). No relation value, money or influence is created; the module only reads.

Switch: both the M4-2.1B/C political experiment and the treaty pilot on, plus the explicit
``ideology_diplomacy=True`` (loader / ``SimulationCore.load_scenario``) or ``ETS_M44_IDEOLOGY_DIPLOMACY=1``. That
switch is the only way the two pilots run together; the session is then saved in the M4-2.1B/C experimental
envelope with its own version and kind (``ENVELOPE_VERSION`` / ``CONTEXT_KIND``), which no other session opens.
The module keeps no state of its own: everything is derived each time from the saved political and treaty blocks.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M44_IDEOLOGY_DIPLOMACY"
CONTEXT_KIND = "pol21_treaty"
ENVELOPE_VERSION = 3  # M4-2.1B/C envelope version for a political + treaty session (1: political only)
ENVELOPE_KIND_KEY = "__experiment_kind__"
DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "diplomacy" / "ideology_diplomacy_m44.json"

MEASURED, UNMEASURED, NOT_CONNECTED = "MEASURED", "UNMEASURED", "NOT_CONNECTED"
# ETS-M44 local integration (with game.diplomacy.peace_civil): stated, never scored
PEACE_NOT_CONNECTED_KO = ("평화협정(민간 이행): 미연결 — 정본 §8.3.29의 행동별 이념 배율에 평화협정이 없고, 점수는 "
                          "수출세 선호가 아님. 서명 평가 기록을 만들지 않으며 AI도 응답하지 않음")
SIGN, DECLINE = "sign", "decline"
ACTION_TRADE = "trade_market"
MSG_NEEDS_BOTH = ("이념 외교 시험은 1836에서 M4-2.1B/C 정치 실험과 조약 시험을 함께 켤 때만 쓸 수 있습니다"
                  "(ideology_diplomacy=True, pol21=True, treaty_pilot=True)")


class IdeologyDiplomacyError(ValueError):
    """The ideology diplomacy test setting cannot be switched on here, or its data file is damaged."""


# --------------------------------------------------------------------------------------------- switching on
def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def requested(flag: bool | None) -> bool:
    """Loader: explicit flag, or the environment flag when None."""
    return env_requested() if flag is None else bool(flag)


def is_on(state) -> bool:
    """On exactly when the political experiment and the treaty pilot run together (only this switch allows it)."""
    return bool(getattr(state, "pol21", None)) and bool(getattr(state, "m44_treaty", None))


def check_enabled(state, flag: bool | None) -> None:
    """Loader hook after both pilots were asked for: an explicit request that did not come true is an error."""
    if not requested(flag) or is_on(state):
        return
    if flag is not None:
        raise IdeologyDiplomacyError(MSG_NEEDS_BOTH)
    log.warning("%s ignored: %s", ENV_FLAG, MSG_NEEDS_BOTH)


# ------------------------------------------------------------------------------------------------ the data
@lru_cache(maxsize=1)
def config() -> dict:
    try:
        cfg = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise IdeologyDiplomacyError(f"이념 외교 자료를 읽을 수 없습니다: {exc}") from exc
    errs = config_errors(cfg)
    if errs:
        raise IdeologyDiplomacyError("이념 외교 자료가 잘못되었습니다: " + "; ".join(errs))
    return cfg


# The canonical multipliers of 8.3.29 (the data file must carry exactly these; a different number is refused).
CANON_M = {"trade_market": 0.2, "defense_alliance": 1.0, "regime_conflict": 1.5, "federation_integration": 1.8}


def config_errors(cfg) -> list[str]:
    if not isinstance(cfg, dict) or cfg.get("ideology_diplomacy_m44") != 1:
        return ["형식 표시(ideology_diplomacy_m44: 1)가 없습니다"]
    out: list[str] = []
    acts = cfg.get("actions")
    if not isinstance(acts, list) or [a.get("id") for a in acts if isinstance(a, dict)] != list(CANON_M):
        return ["actions는 정본 네 행동(통상, 방위동맹, 체제 갈등, 연방 통합)이어야 합니다"]
    for a in acts:
        if a.get("m") != CANON_M[a["id"]]:
            out.append(f"{a['id']} 배율 {a.get('m')!r}이 정본 {CANON_M[a['id']]}과 다릅니다")
        if not isinstance(a.get("connected"), bool) or not isinstance(a.get("security_cooperation"), bool):
            out.append(f"{a['id']}: connected / security_cooperation은 참·거짓이어야 합니다")
        if a["id"] != ACTION_TRADE and a.get("connected") is not False:
            out.append(f"{a['id']}: 엔진 행동이 없어 연결할 수 없습니다")
    if acts[0].get("connected") is not True or acts[0].get("security_cooperation") is not False:
        out.append("통상 행동은 연결된 비안보 협력이어야 합니다(H=0)")
    if cfg.get("distance", {}).get("axis_weight_rule") != "uniform":
        out.append("축 가중치 규칙은 uniform만 지원합니다")
    for k in ("mediation", "customs_union"):
        if cfg.get(k, {}).get("connected") is not False or not cfg.get(k, {}).get("why_ko"):
            out.append(f"{k}: 미연결 사유가 필요합니다")
    th = cfg.get("decision", {}).get("threshold")
    if not isinstance(th, (int, float)) or isinstance(th, bool) or not np.isfinite(th):
        out.append("decision.threshold는 유한한 수여야 합니다")
    return out


def _action(cfg: dict, aid: str) -> dict:
    return next(a for a in cfg["actions"] if a["id"] == aid)


# ------------------------------------------------------------------------------------------ public observation
@dataclass(frozen=True, slots=True)
class CountryObservation:
    country_row: int
    code: str
    status: str  # MEASURED / UNMEASURED
    ideology_index: int  # -1 when unmeasured
    ideology_name: str
    ig_name: str
    ig_power_share: float  # of the country's census IG power (public statistic); 0 when unmeasured
    observed_week: int  # the political runtime's last weekly update
    reason_ko: str

    def text(self) -> str:
        if self.status != MEASURED:
            return f"{self.code}: 대표 이념 미측정 — {self.reason_ko}"
        return (f"{self.code}: 대표 이념 {self.ideology_name} — {self.ig_name} 지도자 공개 선언, 세력 "
                f"{self.ig_power_share:.0%}, {self.observed_week}주 관측")


@lru_cache(maxsize=1)
def _registry():
    from game.politics.ideology_registry import ideology_registry

    return ideology_registry()


@lru_cache(maxsize=1)
def _ig_names() -> tuple[str, ...]:
    from game.politics.ideology_registry import _read

    by_id = {g["id"]: g["name_ko"] for g in _read("interest_groups.json")["interest_groups"]}
    return tuple(by_id.get(g, g) for g in _registry().ig_ids)


def observe(state, c: int) -> CountryObservation:
    """The country's publicly observable representative ideology (only declared IG leaders and census power)."""
    d = state.pol21
    code = str(state.country_idx_to_code[c])
    week = int(d["last_week"])
    leader = np.asarray(d["leader"][c], dtype=np.int64)
    power = np.asarray(d["ig_power"][c], dtype=np.float64)

    def none(why: str) -> CountryObservation:
        return CountryObservation(c, code, UNMEASURED, -1, "", "", 0.0, week, why)

    declared = leader >= 0
    if not declared.any():
        return none("공개 선언된 이익집단 지도자 이념이 없습니다(실제 자료 없음은 중립이 아님)")
    total = float(power.sum())
    if not (total > 0.0):
        return none("이익집단 세력(직업 인구 통계)이 0입니다")
    top = float(power[declared].max())
    if not (top > 0.0):
        return none("지도자를 선언한 이익집단의 세력이 0입니다")
    tops = np.nonzero(declared & (power == top))[0]
    if np.unique(leader[tops]).shape[0] > 1:
        return none("세력이 같은 최대 이익집단들이 서로 다른 이념을 선언했습니다(동률)")
    g = int(tops[0])
    k = int(leader[g])
    reg = _registry()
    return CountryObservation(c, code, MEASURED, k, reg.ideologies[k].name_ko, _ig_names()[g], top / total, week, "")


def distance(i: int, j: int) -> tuple[float | None, int]:
    """8.3.29 distance of two ideologies over their common axes (uniform w): (d or None when undefined, n common)."""
    reg = _registry()
    common = reg.vector_valid[i] & reg.vector_valid[j]
    n = int(common.sum())
    if n == 0:
        return None, 0
    diff = np.abs(reg.vectors_x2[i].astype(np.int64) - reg.vectors_x2[j].astype(np.int64))[common]
    return float(diff.sum()) / 2.0 / (4.0 * n), n  # codes are 2 x value; sum |v_i - v_j| / (4 n)


# ----------------------------------------------------------------------------------------- the one evaluation
@dataclass(frozen=True, slots=True)
class PreferenceRecord:
    """One country's evaluation of one trade object: the inputs, the result and the reason (AI and UI share it)."""

    country_row: int
    object_kind: str  # "treaty" / "customs_union" / "proposal"
    object_id: int  # treaty id / union id / partner row for a proposal preview
    other_rows: tuple[int, ...]
    pays: float | None  # measured export duty on its imports from the other(s) (charged + waived), None: unmeasured
    collects: float | None  # measured export duty on its exports to the other(s)
    x_econ: float | None
    own: CountryObservation | None
    other: CountryObservation | None
    d: float | None
    n_common: int
    m: float
    h: float
    cost: float | None  # Cost_ideo, None when the ideology term is left out
    ideology_status: str  # MEASURED / UNMEASURED / NOT_CONNECTED
    score: float | None
    decision: str | None  # SIGN / DECLINE / None (no decision on a guess)
    lines: tuple[str, ...] = field(default=())

    def text(self) -> str:
        return "<br>".join(self.lines)


def evaluate(cfg: dict, c: int, others: tuple[int, ...], pays: float | None, collects: float | None,
             own: CountryObservation | None, other: CountryObservation | None, *, kind: str, oid: int,
             ideology_connected: bool, why_not_connected: str = "") -> PreferenceRecord:
    """Score = x_econ - Cost_ideo (8.3.19 / 8.3.29). Unmeasured economy -> no decision. Unmeasured ideology -> the
    term is left out, which is exactly the old measured preference (pays >= collects)."""
    act = _action(cfg, ACTION_TRADE)
    m, h = float(act["m"]), 0.0  # H = 0: trade is not security cooperation (8.3.29)
    lines: list[str] = []
    d: float | None = None
    n_common = 0
    cost: float | None = None
    if not ideology_connected:
        status = NOT_CONNECTED
        lines.append(f"이념 항: 미연결 — {why_not_connected}")
    else:
        lines.append(own.text())
        lines.append(other.text())
        if own.status == MEASURED and other.status == MEASURED:
            d, n_common = distance(own.ideology_index, other.ideology_index)
        if d is None:
            status = UNMEASURED
            why = ("대표 이념 미측정" if own.status != MEASURED or other.status != MEASURED
                   else "두 이념의 공통 축이 없어 거리 미정(0으로 보지 않음)")
            lines.append(f"이념 항: 제외 — {why}. 실제 교역 근거만으로 판단")
        else:
            status = MEASURED
            cost = m * d * (1.0 - 0.7 * h)
            lines.append(f"이념 거리 d={d:.3f} (공통 축 {n_common}/10, 축 가중치 균등 근사) · {act['name_ko']} 배율 "
                         f"m={m:g}, 공동 위협 H=0 → 이념 비용 {cost:.3f}")
    if pays is None or collects is None:
        lines.append("경제 항: 지난주 실측 수출세 기록이 없어 미측정 — 이번 주는 판단하지 않음")
        return PreferenceRecord(c, kind, oid, others, pays, collects, None, own, other, d, n_common, m, h, cost,
                                status, None, None, tuple(lines))
    tot = pays + collects
    x = 0.0 if tot == 0.0 else (pays - collects) / tot
    score = x - (cost if cost is not None else 0.0)
    decision = SIGN if score >= float(cfg["decision"]["threshold"]) else DECLINE
    lines.append(f"경제 항(실측): 면제되면 우리 수입품이 덜 내는 수출세 {pays:,.1f} / 우리가 포기하는 수출세 "
                 f"{collects:,.1f} → x={x:+.3f}")
    lines.append(f"점수 {score:+.3f} → {'서명' if decision == SIGN else '거절'} 선호"
                 + (" (같은 이념이어도 자동 수락 아님, 다른 이념이어도 자동 거절 아님)" if status == MEASURED else ""))
    return PreferenceRecord(c, kind, oid, others, pays, collects, x, own, other, d, n_common, m, h, cost, status,
                            score, decision, tuple(lines))


# ------------------------------------------------------------------------------------------- read-only view
@dataclass(frozen=True, slots=True)
class IdeologyView:
    countries: tuple[CountryObservation, ...]
    # (country row, treaty id) for every party of a PROPOSED treaty
    treaties: dict = field(default_factory=dict)
    # (country row, union id) for every member of an open customs union
    unions: dict = field(default_factory=dict)
    # (country row, partner row): the evaluation that country would make of the default trade clause with partner
    proposals: dict = field(default_factory=dict)
    source_ko: str = ""
    unconnected: tuple[str, ...] = ()

    def treaty(self, c: int, tid: int) -> PreferenceRecord | None:
        return self.treaties.get((int(c), int(tid)))

    def union(self, c: int, uid: int) -> PreferenceRecord | None:
        return self.unions.get((int(c), int(uid)))

    def proposal(self, c: int, q: int) -> PreferenceRecord | None:
        return self.proposals.get((int(c), int(q)))


_CU_OTHERS = ("INVITED", "SIGNED", "RATIFIED", "IN_FORCE")


def view(state, tv) -> IdeologyView | None:
    """Built from the treaty view itself (its measured duties, rows and customs view), so the AI and the UI read
    the very inputs the permission codes come with."""
    if not is_on(state):
        return None
    cfg = config()
    n_c = int(state.country_id.shape[0])
    obs = tuple(observe(state, c) for c in range(n_c))
    treaties: dict = {}
    from game.diplomacy.treaties import CLAUSE_EXPORT_DUTY_WAIVER

    for row in tv.treaties:
        if row.status != "PROPOSED" or CLAUSE_EXPORT_DUTY_WAIVER not in row.clause_ids:
            # ETS-M44 local integration: only the trade clause is connected. A peace agreement (civil
            # implementation, game.diplomacy.peace_civil) gets no record: its score is not the export-duty
            # preference, the canon gives it no ideology multiplier, and the AI never answers one.
            continue
        a, b = row.party_ids
        for c, q in ((a, b), (b, a)):
            if c < 0 or q < 0:
                continue
            treaties[(c, int(row.treaty_id))] = evaluate(cfg, c, (q,), tv.law_duty(q, c), tv.law_duty(c, q), obs[c],
                                                         obs[q], kind="treaty", oid=int(row.treaty_id),
                                                         ideology_connected=True)
    proposals = {(c, q): evaluate(cfg, c, (q,), tv.law_duty(q, c), tv.law_duty(c, q), obs[c], obs[q],
                                  kind="proposal", oid=q, ideology_connected=True)
                 for c in range(n_c) for q in range(n_c) if c != q}
    unions: dict = {}
    cv = getattr(tv, "customs", None)
    for u in (cv.unions if cv is not None else ()):
        for me in u.members:
            c = int(me.country_row)
            if c < 0:
                continue
            others = tuple(int(m.country_row) for m in u.members
                           if m.country_row not in (c, -1) and m.status in _CU_OTHERS)
            pays = collects = 0.0
            measured = bool(others)
            for q in others:
                a_, b_ = tv.law_duty(q, c), tv.law_duty(c, q)
                if a_ is None or b_ is None:
                    measured = False
                    break
                pays += a_
                collects += b_
            rec = evaluate(cfg, c, others, pays if measured else None, collects if measured else None, obs[c], None,
                           kind="customs_union", oid=int(u.union_id), ideology_connected=False,
                           why_not_connected=cfg["customs_union"]["why_ko"])
            if not others:
                rec = _replace_lines(rec, "다른 회원국이 없어 판단하지 않음")
            unions[(c, int(u.union_id))] = rec
    unconnected = tuple([cfg["mediation"]["why_ko"]]
                        + [f"{a['name_ko']}(정본 배율 {a['m']:g}): 미연결 — {a['why_ko']}"
                           for a in cfg["actions"] if not a["connected"]]
                        + [PEACE_NOT_CONNECTED_KO])
    return IdeologyView(obs, treaties, unions, proposals, cfg["observation"]["source_ko"], unconnected)


def _replace_lines(rec: PreferenceRecord, extra: str) -> PreferenceRecord:
    from dataclasses import replace

    return replace(rec, decision=None, score=None, lines=rec.lines + (extra,))
