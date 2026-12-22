"""ETS-M46-RESOURCE-DISCOVERY-R1: 1836 resource visibility and yearly hidden-deposit discovery (OFF by default).

User decision (21:17 KST): at the 1836 start the map shows deposits that were already known at the time, including
known but undeveloped ones; hidden deposits get one random discovery check per game year. This module is the
runtime and the map/detail connection only. The historical rows (the R3 evidence, being reclassified in a separate
data session) are applied row by row through the data contract below: the official data file
(data/history/1836/resource_deposits.json) holds only sourced rows (R2: 12 rows); tests and the UI check also use a
synthetic fixture that says so (``"synthetic": true``) and is shown as synthetic.

OFF unless an isolated run opts in (``resource_discovery=True`` on the loader / ``SimulationCore.load_scenario``, or
``ETS_M46_RESOURCE_DISCOVERY=1`` read at scenario load; the data file is ``resource_data=`` /
``ETS_M46_RESOURCE_DATA``, default the official file). When OFF, ``SimState.m46_resources`` is an empty dict:
nothing is computed, saved or hashed, and every 1836/1957/2035 game and save is byte for byte what it was.

Data contract (schema ``ets.m46.resource_deposits.v1``), one row per deposit:

* identity: ``deposit_id`` (permanent, unique, never reused), the file's ``scenario_id`` and, per part, the
  scenario's permanent state UID (``state_uid``, with ``state_code`` as a cross-check);
* ``status``: ``producing`` (known and worked at the start), ``known_undeveloped`` (known at the start, not worked),
  ``hidden_post_start`` (exists, unknown at the start, may be found later) or ``unknown`` (no verified existence:
  never shown, never checked, never turned into a deposit);
* ``parts``: one or more states with a ``share`` each (sum 1); an integer ``amount`` is split by the largest
  remainder so the parts add up exactly; ``amount`` null means "unknown" (never 0);
* ``discovery`` (``hidden_post_start`` only): ``annual_probability`` (0..1; null = unknown, then the deposit is
  never checked), and optional gates ``earliest_year`` / ``requires_tech`` that apply only when the row gives them
  with their ``*_basis`` text (null = no gate; a year 0 is refused, it is not "unknown").

Known / discovered means shown only: no building, stock, production or money is created (R1).

Yearly check: at every game-year boundary (``start_year + current_week // 52``; the start year itself is never
checked) each eligible hidden deposit is checked once for that year: found when
``u(seed, year, deposit_id) < annual_probability``, where ``u`` is a SHA-256 hash value in [0, 1). It reads no RNG
stream and changes no state but this block, so the existing AI / economy random numbers and their order are
unchanged; the same save always gives the same result (reloading cannot draw again), and each deposit records the
last year it was checked so no year is checked twice.

R2 (ETS-M46-RESOURCE-DISCOVERY-R2-DATA): parts name states of the authoritative 1836 state bindings
(assets/maps/history/bindings/<TEAM>/state_binding_1836.json, each team file checked against its approved content
hash in data/review/sb05_bindings_manifest.json): 1,295 states, the 178 play states (link "game", which must be the
running game's own states with the same UID and code) and 1,117 read-only historical states (link "readonly", never
simulated: no market, owner, workforce or facility is made for them; they are only shown in their read-only
detail). Sourced rows also say whether a producing deposit is attested production or an inferred continuation
(``production_basis``; no assurance of current output) and give their source URLs (``evidence.ref``).

R3 (ETS-M46-RESOURCE-R3-SAVE-AND-SPLIT): a hidden deposit without a tech gate has fixed eligibility, so a loaded
record must be exactly the one the yearly check leaves through the completed year (``expected_record``); a
tech-gated deposit depends on play and only what follows from the data is checked. Part quantities are split in
exact rational arithmetic over the normalized shares, so they add up to the amount for every allowed share set.

Saved only inside its own experimental envelope (``EXPERIMENT_SAVE_FORMAT``) with the data's hash and the player by
permanent country UID; only a session that runs this pilot with the same data opens it.
"""

from __future__ import annotations

import copy
import hashlib
import html
import io
import json
import logging
import math
import os
import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M46_RESOURCE_DISCOVERY"
ENV_DATA = "ETS_M46_RESOURCE_DATA"
SCHEMA = "ets.m46.resource_deposits.v1"
SUPPORTED_SCENARIOS = ("scenario_1836",)
OFFICIAL_DATA = Path(__file__).resolve().parents[2] / "data" / "history" / "1836" / "resource_deposits.json"
WEEKS_PER_YEAR = 52  # the game's fixed year (game.core.state_diff._format_week_date)
BLOCK_VERSION = 1

PRODUCING, KNOWN, HIDDEN, UNKNOWN = "producing", "known_undeveloped", "hidden_post_start", "unknown"
STATUSES = (PRODUCING, KNOWN, HIDDEN, UNKNOWN)
STATUS_KO = {PRODUCING: "생산 중", KNOWN: "알려짐·미개발", HIDDEN: "발견됨"}
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal")

EXPERIMENT_SAVE_FORMAT = 4602  # never a normal format number; normal saves are format 6
EXPERIMENT_TAG = "ets.experiment.m46.resource_discovery"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m46_resources"

_ID = re.compile(r"^[a-z0-9][a-z0-9_.\-]{0,127}$")
_ROW_KEYS = {"deposit_id", "resource", "resource_name_ko", "name_ko", "status", "parts", "amount", "amount_unit",
             "production_basis",
             "discovery", "evidence"}
_ROW_REQUIRED = {"deposit_id", "resource", "resource_name_ko", "name_ko", "status", "parts", "amount", "evidence"}
_PART_KEYS = {"state_uid", "state_code", "share"}
_DISC_KEYS = {"annual_probability", "probability_basis", "earliest_year", "earliest_year_basis", "requires_tech",
              "requires_tech_basis"}
_EVID_KEYS = {"status", "source", "ref"}
_FILE_KEYS = {"schema", "scenario_id", "synthetic", "note", "deposits"}
# R2: what "producing" rests on for a sourced row (shown with it; never an assurance of current output)
HIST_PRODUCTION, INFERRED_CONTINUATION = "historical_production", "inferred_continuation"
PRODUCTION_BASES = (HIST_PRODUCTION, INFERRED_CONTINUATION)
PRODUCTION_KO = {HIST_PRODUCTION: "역사 기록상 생산", INFERRED_CONTINUATION: "추정 지속"}
_URL = re.compile(r"^https?://\S+$")
SHARE_TOLERANCE = Fraction(1e-9)  # |sum of shares - 1|, compared exactly (order of the parts does not matter)
MAX_AMOUNT = 2 ** 63 - 1  # the save format's (msgpack) largest integer
BINDING_YEAR = 1836
LINK_GAME, LINK_READONLY = "game", "readonly"


class ResourcePilotError(ValueError):
    """The pilot cannot be switched on here, its data breaks the contract, or its saved block is damaged."""


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x) -> bool:
    return (isinstance(x, (int, float)) and not isinstance(x, bool)) and math.isfinite(float(x))


def is_on(state) -> bool:
    return bool(getattr(state, "m46_resources", None))


def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def game_year(start_year: int, week: int) -> int:
    return int(start_year) + int(week) // WEEKS_PER_YEAR


# ------------------------------------------------------------------------------------- 1836 state geography
_BINDING_CACHE: dict[tuple, dict[int, dict]] = {}


def binding_states() -> dict[int, dict]:
    """The authoritative 1836 states: permanent region UID -> {code, link, name_ko, entity_key}, read from the five
    regional team files, each one checked against its approved content hash (status areas are not states).
    Raises ResourcePilotError when a file is missing, damaged or not the approved one."""
    from game.geo import state_bindings as sb

    approved = sb.manifest().get("years", {}).get(str(BINDING_YEAR)) or {}
    key = (str(sb.FOLDER), tuple(sorted(approved.items())))
    if key in _BINDING_CACHE:
        return _BINDING_CACHE[key]
    out: dict[int, dict] = {}
    for team in sb.TEAMS:
        p = sb.FOLDER / team / f"state_binding_{BINDING_YEAR}.json"
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ResourcePilotError(f"1836 주 편성 자료({team})를 읽을 수 없습니다: {exc}") from exc
        if doc.get("schema") != sb.SCHEMA or doc.get("year") != BINDING_YEAR or doc.get("team") != team \
                or not approved.get(team) or sb.content_sha(doc) != doc.get("content_sha256") \
                or doc.get("content_sha256") != approved[team]:
            raise ResourcePilotError(f"1836 주 편성 자료({team})가 승인본이 아닙니다(내용 해시)")
        for r in doc.get("states", []):
            uid, code, link = int(r.get("region_uid", -1)), str(r.get("code", "")), str(r.get("link", ""))
            if uid <= 0 or not code or link not in (LINK_GAME, LINK_READONLY) or uid in out:
                raise ResourcePilotError(f"1836 주 편성 자료({team})의 주 {code or uid}가 손상되었습니다")
            out[uid] = {"code": code, "link": link, "name_ko": str(r.get("name_ko", "")),
                        "entity_key": str(r.get("entity_key", ""))}
    _BINDING_CACHE[key] = out
    return out


def part_codes(state) -> dict[int, str]:
    """UID -> code of every state a deposit part may name in this game: the approved 1836 states, after checking
    that their play states are this game's states (same UID, same code). Raises ResourcePilotError otherwise."""
    states = binding_states()
    sim = {int(u): str(c) for u, c in zip(np.asarray(state.region_uid).tolist(), state.region_idx_to_code)}
    for uid, b in states.items():
        if b["link"] == LINK_GAME and sim.get(uid) != b["code"]:
            raise ResourcePilotError(f"1836 주 편성의 플레이 주 {b['code']}(UID {uid})가 이 게임의 주와 다릅니다")
        if b["link"] == LINK_READONLY and uid in sim:
            raise ResourcePilotError(f"1836 읽기 전용 주 {b['code']}(UID {uid})가 이 게임에서 플레이 주입니다")
    return {uid: b["code"] for uid, b in states.items()}


# ------------------------------------------------------------------------------------------------ data contract
def data_sha256(raw: dict) -> str:
    """Hash of the data's content (key order and whitespace do not matter)."""
    return hashlib.sha256(json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def share_sum(parts: list[dict]) -> Fraction:
    """The exact sum of the parts' shares (each float taken at its exact binary value): order-independent."""
    return sum((Fraction(float(p["share"])) for p in parts), Fraction(0))


def split_amount(amount: int | None, parts: list[dict]) -> list[int | None]:
    """Each part's quantity, conserved exactly (R3). The shares are normalized by their exact sum (the contract
    allows a sum within 1e-9 of 1), each part gets floor(amount * share / sum) in exact rational arithmetic, and the
    remainder (fewer than the number of parts) goes one by one to the largest fractional parts, ties by state UID.
    So the parts always add up to the amount, and the same parts in any order get the same quantities.
    Unknown amount -> unknown for every part (never 0)."""
    if amount is None:
        return [None] * len(parts)
    total = share_sum(parts)
    quota = [amount * Fraction(float(p["share"])) / total for p in parts]
    base = [math.floor(q) for q in quota]
    rest = amount - sum(base)
    order = sorted(range(len(parts)), key=lambda i: (-(quota[i] - base[i]), int(parts[i]["state_uid"])))
    for i in order[:rest]:
        base[i] += 1
    return base


def contract_errors(raw: Any, region_codes_by_uid: dict[int, str] | None = None,
                    tech_ids: set[str] | None = None) -> list[str]:
    """Every way the data breaks the contract (empty = sound). With ``region_codes_by_uid`` each part must name a
    state of that scenario by its permanent UID and code; with ``tech_ids`` a tech gate must be a runtime tech."""
    out: list[str] = []
    if not isinstance(raw, dict):
        return ["자료 파일이 객체가 아닙니다"]
    if set(raw) - _FILE_KEYS or not {"schema", "scenario_id", "synthetic", "deposits"} <= set(raw):
        return [f"자료 파일 항목이 규격과 다릅니다(필수 schema·scenario_id·synthetic·deposits, 허용 {sorted(_FILE_KEYS)})"]
    if raw["schema"] != SCHEMA:
        out.append(f"schema가 {SCHEMA}가 아닙니다")
    if not isinstance(raw["scenario_id"], str) or not raw["scenario_id"]:
        out.append("scenario_id가 없습니다")
    if not isinstance(raw["synthetic"], bool):
        out.append("synthetic은 true/false여야 합니다")
    rows = raw["deposits"]
    if not isinstance(rows, list):
        return out + ["deposits가 목록이 아닙니다"]
    synthetic = raw["synthetic"] is True
    seen: set[str] = set()
    sig_seen: dict[tuple, str] = {}
    for n, row in enumerate(rows):
        where = f"{n}번째 광상"
        if not isinstance(row, dict):
            out.append(f"{where}이 객체가 아닙니다")
            continue
        did = row.get("deposit_id")
        where = f"광상 {did!r}" if isinstance(did, str) else where
        if set(row) - _ROW_KEYS or not _ROW_REQUIRED <= set(row):
            out.append(f"{where}: 항목이 규격과 다릅니다(빠짐 {sorted(_ROW_REQUIRED - set(row))}, "
                       f"모르는 항목 {sorted(set(row) - _ROW_KEYS)})")
            continue
        if not isinstance(did, str) or not _ID.match(did):
            out.append(f"{where}: deposit_id 형식이 잘못되었습니다(소문자·숫자·_.- , 128자 이하)")
        elif did in seen:
            out.append(f"{where}: deposit_id가 중복됩니다")
        else:
            seen.add(did)
        status = row["status"]
        if status not in STATUSES:
            out.append(f"{where}: status는 {STATUSES} 중 하나여야 합니다")
            continue
        for k in ("resource", "resource_name_ko", "name_ko"):
            if not isinstance(row[k], str) or not row[k].strip():
                out.append(f"{where}: {k}가 비어 있습니다")
        if isinstance(row["resource"], str) and not _ID.match(row["resource"]):
            out.append(f"{where}: resource 키 형식이 잘못되었습니다")
        ev = row["evidence"]
        if not isinstance(ev, dict) or set(ev) != _EVID_KEYS or ev["status"] not in ("sourced", "synthetic") \
                or not isinstance(ev["source"], str) or not ev["source"].strip() \
                or not (ev["ref"] is None or isinstance(ev["ref"], str) or (
                    isinstance(ev["ref"], list) and ev["ref"] and all(isinstance(x, str) for x in ev["ref"]))):
            out.append(f"{where}: evidence는 status(sourced|synthetic)·source·ref(문자열·문자열 목록 또는 null)여야 합니다")
        elif (ev["status"] == "synthetic") != synthetic:
            out.append(f"{where}: evidence.status({ev['status']})가 파일의 synthetic({synthetic})과 맞지 않습니다"
                       "(정식 자료에 합성 행을 넣을 수 없음)")
        elif ev["status"] == "sourced":
            refs = [ev["ref"]] if isinstance(ev["ref"], str) else (ev["ref"] or [])
            if not refs or not all(_URL.match(x) for x in refs):
                out.append(f"{where}: 출처 자료 행은 evidence.ref에 출처 URL(http/https)이 하나 이상 있어야 합니다")
        if "production_basis" in row:
            if status != PRODUCING:
                out.append(f"{where}: production_basis는 producing에만 있습니다")
            elif row["production_basis"] not in PRODUCTION_BASES:
                out.append(f"{where}: production_basis는 {PRODUCTION_BASES} 중 하나여야 합니다")
        elif status == PRODUCING and isinstance(ev, dict) and ev.get("status") == "sourced":
            out.append(f"{where}: 출처 자료의 producing 행은 production_basis(역사 기록상 생산/추정 지속)가 있어야 합니다")
        parts = row["parts"]
        if not isinstance(parts, list) or (status != UNKNOWN and not parts):
            out.append(f"{where}: parts가 없습니다(unknown만 비울 수 있음)")
            continue
        bad_parts = False
        uids = []
        for p in parts:
            if not isinstance(p, dict) or set(p) != _PART_KEYS or not _int(p["state_uid"]) or p["state_uid"] <= 0 \
                    or not isinstance(p["state_code"], str) or not _num(p["share"]) or not (0.0 < float(p["share"]) <= 1.0):
                out.append(f"{where}: part는 state_uid(양의 정수)·state_code·share(0 초과 1 이하)여야 합니다")
                bad_parts = True
                break
            uids.append(int(p["state_uid"]))
            if region_codes_by_uid is not None:
                code = region_codes_by_uid.get(int(p["state_uid"]))
                if code is None:
                    out.append(f"{where}: 영구 주 UID {p['state_uid']}가 1836 승인 주 편성(시나리오 주 포함)에 없습니다")
                elif code != p["state_code"]:
                    out.append(f"{where}: 영구 주 UID {p['state_uid']}의 코드가 다릅니다({p['state_code']} != {code})")
        if bad_parts:
            continue
        if len(set(uids)) != len(uids):
            out.append(f"{where}: 같은 주가 parts에 두 번 있습니다")
        if parts and abs(share_sum(parts) - 1) > SHARE_TOLERANCE:
            out.append(f"{where}: share 합이 1이 아닙니다(허용 오차 1e-9)")
        amt = row["amount"]
        if amt is not None and (not _int(amt) or amt < 0 or amt > MAX_AMOUNT):
            out.append(f"{where}: amount는 0 이상 {MAX_AMOUNT} 이하의 정수 또는 null(미상)이어야 합니다")
        unit = row.get("amount_unit")
        if amt is not None and (not isinstance(unit, str) or not unit.strip()):
            out.append(f"{where}: amount가 있으면 amount_unit이 있어야 합니다")
        if amt is None and unit is not None:
            out.append(f"{where}: amount가 미상(null)이면 amount_unit도 null이어야 합니다")
        disc = row.get("discovery")
        if status != HIDDEN:
            if "discovery" in row:
                out.append(f"{where}: discovery는 hidden_post_start에만 있습니다")
        else:
            if not isinstance(disc, dict) or set(disc) != _DISC_KEYS:
                out.append(f"{where}: hidden_post_start는 discovery {sorted(_DISC_KEYS)}가 모두 있어야 합니다(값은 null 가능)")
            else:
                p = disc["annual_probability"]
                if p is not None and (not _num(p) or not (0.0 <= float(p) <= 1.0)):
                    out.append(f"{where}: annual_probability는 0~1 또는 null(미상)이어야 합니다")
                y = disc["earliest_year"]
                if y is not None and (not _int(y) or y <= 0):
                    out.append(f"{where}: earliest_year는 양의 정수 또는 null입니다(0은 '미상'이 아님, 미상은 null)")
                t = disc["requires_tech"]
                if t is not None and (not isinstance(t, str) or (tech_ids is not None and t not in tech_ids)):
                    out.append(f"{where}: requires_tech {t!r}가 게임 기술이 아닙니다")
                for val, basis in ((p, "probability_basis"), (y, "earliest_year_basis"), (t, "requires_tech_basis")):
                    b = disc[basis]
                    if val is not None and (not isinstance(b, str) or not b.strip()):
                        out.append(f"{where}: {basis}가 없습니다(값이 있으면 근거 필수)")
                    if val is None and b is not None:
                        out.append(f"{where}: 값이 null인데 {basis}가 있습니다")
        if status != UNKNOWN and isinstance(did, str):
            sig = (row["resource"], tuple(sorted(uids)), str(row["name_ko"]).strip())
            if sig in sig_seen:
                out.append(f"{where}: {sig_seen[sig]!r}와 자원·주·이름이 같습니다(같은 광상을 두 번 만들 수 없음)")
            else:
                sig_seen[sig] = did
    return out


def normalize(raw: dict) -> dict:
    """The block's deposit definitions (unknown rows excluded): deposit_id -> definition, part amounts split."""
    defs: dict[str, dict] = {}
    for row in raw["deposits"]:
        if row["status"] == UNKNOWN:
            continue
        parts = sorted(row["parts"], key=lambda p: int(p["state_uid"]))
        amounts = split_amount(row["amount"], parts)
        disc = row.get("discovery")
        defs[row["deposit_id"]] = {
            "resource": row["resource"], "resource_name_ko": row["resource_name_ko"], "name_ko": row["name_ko"],
            "status": row["status"], "amount": row["amount"], "amount_unit": row.get("amount_unit"),
            "parts": [{"state_uid": int(p["state_uid"]), "state_code": p["state_code"], "share": float(p["share"]),
                       "amount": a} for p, a in zip(parts, amounts)],
            "discovery": None if disc is None else {
                "annual_probability": None if disc["annual_probability"] is None else float(disc["annual_probability"]),
                "earliest_year": disc["earliest_year"], "requires_tech": disc["requires_tech"]},
            "evidence": row["evidence"]["status"],
        }
        if "production_basis" in row:
            defs[row["deposit_id"]]["production_basis"] = row["production_basis"]
        if row["evidence"]["status"] == "sourced":
            defs[row["deposit_id"]]["source"] = row["evidence"]["source"]
    return defs


_DEFS_BY_HASH: dict[str, dict] = {}  # deposit definitions of data files this process loaded (by content hash)


def load_data(path: str | Path, state) -> tuple[dict, str]:
    """(raw data, its hash) checked against the approved 1836 states (the running game's play states plus the
    read-only historical states) and the runtime techs."""
    from game.space.tech import TECH_INDEX_BY_ID

    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ResourcePilotError(f"자원 자료 파일을 읽을 수 없습니다({p.name}: {exc})") from exc
    errs = contract_errors(raw, part_codes(state), set(TECH_INDEX_BY_ID))
    if errs:
        raise ResourcePilotError(f"자원 자료가 규격과 다릅니다({p.name}): " + "; ".join(errs[:3])
                                 + (f" 외 {len(errs) - 3}건" if len(errs) > 3 else ""))
    sha = data_sha256(raw)
    _DEFS_BY_HASH[sha] = normalize(raw)
    return raw, sha


# ------------------------------------------------------------------------------------------------ switching on
def maybe_enable(state, requested: bool | None, scenario_id: str, data_path: str | Path | None = None) -> None:
    """Loader hook. ``requested`` None reads the environment flag; explicit True refuses a wrong setting."""
    explicit = requested is not None
    want = env_requested() if requested is None else bool(requested)
    if not want:
        return
    why = ""
    if scenario_id not in SUPPORTED_SCENARIOS:
        why = f"자원 발견 시험판은 {SUPPORTED_SCENARIOS} 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif any(getattr(state, n, None) for n in OTHER_BLOCKS):
        why = "자원 발견 시험판은 다른 시험 설정과 함께 켤 수 없습니다"
    if why:
        if explicit:
            raise ResourcePilotError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    path = data_path or os.environ.get(ENV_DATA, "") or OFFICIAL_DATA
    enable(state, scenario_id, path)


def enable(state, scenario_id: str, path: str | Path) -> None:
    raw, sha = load_data(path, state)
    if Path(path).resolve() == OFFICIAL_DATA.resolve() and raw["synthetic"] is not False:
        raise ResourcePilotError("정식 자원 자료 경로에 합성 자료가 있습니다(정식 지도에 가짜 광상을 넣지 않음)")
    if raw["scenario_id"] != scenario_id:
        raise ResourcePilotError(f"자원 자료의 시나리오({raw['scenario_id']})가 실행 시나리오({scenario_id})와 다릅니다")
    defs = copy.deepcopy(_DEFS_BY_HASH[sha])
    sy = int(state.start_year)
    state.m46_resources = {
        "version": BLOCK_VERSION, "scenario_id": scenario_id, "data_sha256": sha, "synthetic": bool(raw["synthetic"]),
        "start_year": sy, "judged_through_year": game_year(sy, int(state.current_week)),
        "unknown_rows": sum(1 for r in raw["deposits"] if r["status"] == UNKNOWN),
        "defs": defs,
        "records": {did: {"last_judged_year": -1, "rolls": 0, "revealed_year": -1, "revealed_week": -1}
                    for did in sorted(defs) if defs[did]["status"] == HIDDEN},
    }


# ------------------------------------------------------------------------------------------------ yearly check
def draw(seed: int, year: int, deposit_id: str) -> float:
    """u in [0, 1) from the game seed, the game year and the permanent deposit id; no RNG stream is read."""
    digest = hashlib.sha256(f"ets.m46.resource_discovery|{int(seed)}|{int(year)}|{deposit_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2.0 ** 64


def _region_rows(state) -> dict[int, int]:
    return {int(u): i for i, u in enumerate(np.asarray(state.region_uid).tolist())}


def eligible(state, did: str, year: int) -> bool:
    """A hidden, not yet found deposit with a known probability, past its gates (only gates the data gives)."""
    d = state.m46_resources
    df, rec = d["defs"][did], d["records"][did]
    disc = df["discovery"]
    if rec["revealed_year"] >= 0 or disc is None or disc["annual_probability"] is None:
        return False
    if rec["last_judged_year"] >= year:
        return False
    if disc["earliest_year"] is not None and year < int(disc["earliest_year"]):
        return False
    if disc["requires_tech"] is not None:
        from game.space.tech import TECH_INDEX_BY_ID

        t = TECH_INDEX_BY_ID[disc["requires_tech"]]
        rows = _region_rows(state)
        owners = {int(state.region_owner_country_id[rows[p["state_uid"]]]) for p in df["parts"] if p["state_uid"] in rows}
        if not any(0 <= c < state.country_tech_owned.shape[0] and int(state.country_tech_owned[c, t]) != 0
                   for c in owners):
            return False
    return True


def advance_week(state) -> list[dict]:
    """Right after the week counter moved: for every game year entered since the last check, each eligible hidden
    deposit is checked once. Found deposits are only revealed (no building, stock, production or money)."""
    d = state.m46_resources
    now_year = game_year(d["start_year"], int(state.current_week))
    out: list[dict] = []
    rows = _region_rows(state)
    for year in range(int(d["judged_through_year"]) + 1, now_year + 1):
        week = (year - int(d["start_year"])) * WEEKS_PER_YEAR
        for did in sorted(d["records"]):
            if not eligible(state, did, year):
                continue
            rec = d["records"][did]
            rec["last_judged_year"] = year
            rec["rolls"] += 1
            if draw(int(state.seed), year, did) < float(d["defs"][did]["discovery"]["annual_probability"]):
                rec["revealed_year"], rec["revealed_week"] = year, week
                regions = [rows[p["state_uid"]] for p in d["defs"][did]["parts"] if p["state_uid"] in rows]
                out.append({"type": "M46_RESOURCE_DISCOVERED", "deposit_id": did, "year": year, "week": week,
                            "region_ids": regions,
                            "state_uids": [int(p["state_uid"]) for p in d["defs"][did]["parts"]],
                            "owner_ids": sorted({int(state.region_owner_country_id[r]) for r in regions})})
        d["judged_through_year"] = year
    return out


# -------------------------------------------------------------------------------------- save / hash / checks
def encode(state) -> dict:
    return copy.deepcopy(state.m46_resources)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise ResourcePilotError("자원 발견 블록이 사전이 아닙니다")
    d = copy.deepcopy(raw)
    keep = state.m46_resources
    state.m46_resources = d
    try:
        errs = errors(state)
    finally:
        state.m46_resources = keep
    if errs:
        raise ResourcePilotError("; ".join(errs[:3]))
    return d


def hash_update(h, state) -> None:
    h.update(b"m46_resource_discovery")
    h.update(json.dumps(state.m46_resources, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def fixed_eligibility(disc: dict) -> bool:
    """True when a hidden deposit's yearly eligibility never depends on play (no tech gate): its probability and its
    year gate are fixed data, so its whole record follows from the seed, the start year and the current game year."""
    return disc.get("requires_tech") is None


def expected_record(seed: int, start_year: int, now_year: int, deposit_id: str, disc: dict) -> dict:
    """The record ``advance_week`` leaves for a deposit of fixed eligibility once every game year up to
    ``now_year`` has been checked: one check a year from the first year past the start (and past ``earliest_year``)
    until found; never checked when the probability is unknown."""
    rec = {"last_judged_year": -1, "rolls": 0, "revealed_year": -1, "revealed_week": -1}
    p = disc.get("annual_probability")
    if p is None:
        return rec
    first = start_year + 1 if disc.get("earliest_year") is None else max(start_year + 1, int(disc["earliest_year"]))
    for year in range(first, now_year + 1):
        rec["last_judged_year"] = year
        rec["rolls"] += 1
        if draw(seed, year, deposit_id) < float(p):
            rec["revealed_year"], rec["revealed_week"] = year, (year - start_year) * WEEKS_PER_YEAR
            break
    return rec


_BLOCK_KEYS = {"version", "scenario_id", "data_sha256", "synthetic", "start_year", "judged_through_year",
               "unknown_rows", "defs", "records"}
_REC_KEYS = {"last_judged_year", "rolls", "revealed_year", "revealed_week"}


def errors(state) -> list[str]:
    """Problems with the block (empty when OFF or sound). Checked between weeks (saves, loads): the deposits name
    the scenario's states by permanent UID, part quantities add up, every check lies in the past and agrees with the
    seed, and the block has checked exactly through the current game year, so a reload never draws again."""
    d = getattr(state, "m46_resources", None)
    if not d:
        return []
    try:
        if not isinstance(d, dict) or set(d) != _BLOCK_KEYS or not _int(d["version"]) or d["version"] != BLOCK_VERSION \
                or d["scenario_id"] not in SUPPORTED_SCENARIOS or not isinstance(d["synthetic"], bool) \
                or not isinstance(d["data_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", d["data_sha256"]) \
                or not _int(d["unknown_rows"]) or d["unknown_rows"] < 0:
            return ["자원 발견 블록의 판/시나리오/자료 표시가 맞지 않습니다"]
        sy = d["start_year"]
        if not _int(sy) or not _int(state.start_year) or sy != int(state.start_year):
            return [f"자원 발견 블록의 시작 연도({sy!r})가 게임({state.start_year!r})과 다릅니다"]
        now_year = game_year(sy, int(state.current_week))
        if not _int(d["judged_through_year"]) or d["judged_through_year"] != now_year:
            return [f"자원 발견 판정이 현재 연도({now_year})까지 되어 있지 않습니다({d['judged_through_year']!r})"
                    " — 불러오기에서 다시 판정하지 않습니다"]
        defs, recs = d["defs"], d["records"]
        if not isinstance(defs, dict) or not isinstance(recs, dict):
            return ["자원 발견 블록의 광상 목록이 손상되었습니다"]
        try:
            codes = part_codes(state)
        except ResourcePilotError as exc:
            return [str(exc)]
        out: list[str] = []
        for did in sorted(defs):
            df = defs[did]
            if not isinstance(did, str) or not _ID.match(did) or not isinstance(df, dict) \
                    or df.get("status") not in (PRODUCING, KNOWN, HIDDEN) or not isinstance(df.get("parts"), list) \
                    or not df["parts"]:
                out.append(f"광상 {did!r}의 정의가 손상되었습니다")
                continue
            amt = df.get("amount")
            if not all(isinstance(p, dict) and _num(p.get("share")) and 0.0 < float(p["share"]) <= 1.0
                       for p in df["parts"]) or abs(share_sum(df["parts"]) - 1) > SHARE_TOLERANCE \
                    or (amt is not None and (not _int(amt) or amt < 0 or amt > MAX_AMOUNT)):
                out.append(f"광상 {did}: 지분·수량이 규격과 다릅니다")
                continue
            for p in df["parts"]:
                if codes.get(p.get("state_uid")) != p.get("state_code"):
                    out.append(f"광상 {did}: 영구 주 UID {p.get('state_uid')}가 1836 승인 주 편성의 같은 주가 아닙니다")
            pa = [p.get("amount") for p in df["parts"]]
            if (amt is None and any(a is not None for a in pa)) or (amt is not None and (
                    any(not _int(a) for a in pa) or sum(pa) != amt or pa != split_amount(amt, df["parts"]))):
                out.append(f"광상 {did}: 주별 수량 합이 전체 수량과 맞지 않습니다")
        hidden = {k for k, v in defs.items() if isinstance(v, dict) and v.get("status") == HIDDEN}
        if set(recs) != hidden:
            out.append("자원 발견 기록이 숨은 광상 목록과 다릅니다")
            return out
        seed = int(state.seed)
        for did in sorted(recs):
            rec, disc = recs[did], defs[did].get("discovery")
            if not isinstance(rec, dict) or set(rec) != _REC_KEYS or not all(_int(rec[k]) for k in _REC_KEYS) \
                    or not isinstance(disc, dict):
                out.append(f"광상 {did}: 발견 기록이 손상되었습니다")
                continue
            last, rolls, ry, rw = rec["last_judged_year"], rec["rolls"], rec["revealed_year"], rec["revealed_week"]
            p = disc.get("annual_probability")
            if fixed_eligibility(disc):
                # R3: fixed probability and fixed eligibility (e.g. Oignies): every year through the completed year
                # was checked once until found, so a missing year, a wrong count or a contradicting result is refused
                if rec != expected_record(seed, sy, now_year, did, disc):
                    out.append(f"광상 {did}: 판정 완료 연도({now_year})와 발견 기록이 맞지 않습니다"
                               "(고정 조건 광상은 매년 한 번씩 판정됩니다)")
                continue
            # a tech gate depends on play: which past years were eligible is not known, so only what follows
            # from the data is checked (no guess about the past)
            first = sy + 1 if disc.get("earliest_year") is None else max(sy + 1, int(disc["earliest_year"]))
            if (last == -1) != (rolls == 0) or rolls < 0 or (last != -1 and not (first <= last <= now_year)) \
                    or (last != -1 and rolls > last - first + 1):
                out.append(f"광상 {did}: 판정 연도·횟수가 맞지 않습니다")
            elif rolls and p is None:
                out.append(f"광상 {did}: 확률 미상인데 판정 기록이 있습니다")
            elif ry != -1 and (ry != last or rw != (ry - sy) * WEEKS_PER_YEAR or rw > int(state.current_week)
                               or not draw(seed, ry, did) < float(p)
                               or (disc.get("earliest_year") is not None and ry < int(disc["earliest_year"]))):
                out.append(f"광상 {did}: 발견 기록이 시드·연도·확률과 맞지 않습니다")
            elif ry == -1 and (rw != -1 or (rolls and draw(seed, last, did) < float(p))):
                out.append(f"광상 {did}: 미발견 기록이 시드·연도·확률과 맞지 않습니다")
        return out
    except (KeyError, TypeError, ValueError, AttributeError, ZeroDivisionError, OverflowError) as exc:
        return [f"자원 발견 블록이 손상되었습니다 ({exc})"]


# ------------------------------------------------------------------------------------------ save envelope
MSG_NEEDS_OPT_IN = ("M4-6 자원 발견 시험판 저장입니다. 같은 자료로 자원 발견 시험판을 켠 1836 실행에서만 열 수 "
                    "있습니다(현재 게임은 그대로)")
MSG_PLAIN_BLOCK = "자원 발견 시험판 블록이 다른 저장 형식에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"
# ETS-M46-R2-23: the player's guidance when a pilot save was written with other resource data (its data hash differs
# from this run's). The hash check itself is unchanged: such a save is refused, never bypassed or converted. Only this
# one case carries this text (kind DATA_MISMATCH_KIND, both hashes as attributes); every other refusal keeps its own.
MSG_DATA_MISMATCH = ("현재 버전의 자원 데이터와 맞지 않는 저장입니다. 저장할 때 사용한 이전 빌드에서 열거나 "
                     "새 게임을 시작하세요")
DATA_MISMATCH_KIND = "m46_resource_data_mismatch"
# Exactly 64 lowercase hex digits, nothing before or after: used with fullmatch (a "$" anchor would also accept a
# trailing newline, and such a damaged record must be reported as damage, never as an older data version).
_SHA_HEX = re.compile(r"[0-9a-f]{64}")
_ENV_KEYS = {"__save_format__", "__experiment__", "__experiment_version__", "base_format", "scenario_id",
             "geo_map_id", "data_sha256", "player", "state"}


def raw_marks_envelope(raw: bytes) -> bool:
    """True if any top-level envelope marker in the raw bytes carries this pilot's value. Never raises."""
    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if key in ("__experiment__", "__save_format__"):
                val = up.unpack()
                if (key == "__experiment__" and val == EXPERIMENT_TAG) \
                        or (key == "__save_format__" and _int(val) and val == EXPERIMENT_SAVE_FORMAT):
                    return True
            else:
                up.skip()
    except Exception:
        return False
    return False


class _RepeatedKey(Exception):
    pass


def _no_repeated_keys(pairs: list) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        seen: set = set()
        raise _RepeatedKey(next(k for k, _v in pairs if k in seen or seen.add(k)))
    return out


def strict_unpack(raw: bytes) -> dict:
    import msgpack
    from game.core.persistence import SaveLoadError

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except _RepeatedKey as exc:
        raise SaveLoadError(f"자원 발견 시험판 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상). "
                            "열지 않고 파일도 바꾸지 않습니다") from None
    except Exception as exc:
        raise SaveLoadError("자원 발견 시험판 저장 데이터를 해독할 수 없습니다(손상)") from exc


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st = core.state
    if not is_on(st):
        raise SaveLoadError("자원 발견 시험판 저장은 시험판을 켠 실행에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 자원 발견 시험판 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": st.m46_resources["scenario_id"], "geo_map_id": str(st.geo_map_id),
            "data_sha256": st.m46_resources["data_sha256"],
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != CONTEXT_KIND:
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("__experiment__") != EXPERIMENT_TAG or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError("알 수 없는 자원 발견 시험판 저장 형식입니다")
    if not _int(env.get("__experiment_version__")) or env.get("__experiment_version__") != EXPERIMENT_VERSION \
            or not _int(env.get("base_format")) or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError("지원하지 않는 자원 발견 시험판 저장 판입니다")
    if set(env) != _ENV_KEYS:
        raise SaveLoadError("자원 발견 시험판 저장의 항목 구성이 맞지 않습니다(손상)")
    for key in ("scenario_id", "geo_map_id"):  # R2-23: a padded identifier (e.g. a trailing newline) is damage
        v = env.get(key)
        if not isinstance(v, str) or v != v.strip():
            raise SaveLoadError(f"자원 발견 시험판 저장의 식별값 기록({key})이 올바르지 않습니다(손상)")
    if env.get("scenario_id") != ctx.scenario_id:
        raise SaveLoadError(f"다른 시나리오의 자원 발견 시험판 저장입니다({env.get('scenario_id')!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError("다른 지도의 자원 발견 시험판 저장입니다")
    sha = getattr(ctx, "data_sha256", "")
    if not sha:
        raise SaveLoadError("다른 자원 자료로 만든 자원 발견 시험판 저장입니다(현재 실행의 자료와 해시가 다름)")
    saved = env.get("data_sha256")
    if not isinstance(saved, str) or _SHA_HEX.fullmatch(saved) is None:
        raise SaveLoadError("자원 발견 시험판 저장의 자료 해시 기록이 올바르지 않습니다(손상)")
    if saved != sha:  # a well-formed save of other resource data: refused as before, with the player's guidance
        err = SaveLoadError(MSG_DATA_MISMATCH)
        err.kind, err.saved_data_sha256, err.current_data_sha256 = DATA_MISMATCH_KIND, saved, sha
        raise err
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or not _int(inner.get("__save_format__")) \
            or inner.get("__save_format__") != BASE_FORMAT or not isinstance(inner.get("m46_resources"), dict) \
            or any(n in inner for n in OTHER_BLOCKS):
        raise SaveLoadError("자원 발견 시험판 저장의 게임 상태가 형식 6 + 시험판 블록이 아닙니다(손상)")
    blk = inner["m46_resources"]
    if blk.get("data_sha256") != sha or blk.get("defs") != _DEFS_BY_HASH.get(sha):
        raise SaveLoadError("자원 발견 시험판 저장의 광상 정의가 현재 실행의 자료와 다릅니다(손상)")
    if not isinstance(player, dict) or set(player) != {"uid", "code"} or not _int(player.get("uid")) \
            or not isinstance(player.get("code"), str):
        raise SaveLoadError("자원 발견 시험판 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"자원 발견 시험판 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return int(rows[0])


# ------------------------------------------------------------------------------------------ read-only view
@dataclass(frozen=True, slots=True)
class ResourceLine:
    deposit_id: str
    name: str
    resource: str
    status: str  # producing / known_undeveloped / hidden_post_start (= found)
    status_text: str
    amount: int | None  # this state's part (None = unknown)
    amount_unit: str | None
    share: float  # this state's share of the whole deposit
    revealed_year: int  # -1 unless found after the start
    source: str = ""  # R2: the row's own Korean evidence summary; kept in the data, never shown in the tab (R2-23)


@dataclass(frozen=True, slots=True)
class ResourceView:
    synthetic: bool
    data_label: str
    judged_through_year: int
    by_region: dict  # region row -> tuple[ResourceLine, ...] (only deposits shown now)
    by_state_uid: dict  # R2: read-only 1836 state UID -> tuple[ResourceLine, ...] (shown now, never simulated)

    def lines(self, region_id: int) -> tuple:
        return self.by_region.get(int(region_id), ())

    def state_lines(self, state_uid: int) -> tuple:
        """Lines of a read-only historical state (by its permanent UID; play states use ``lines``)."""
        return self.by_state_uid.get(int(state_uid), ())


def view(state) -> ResourceView | None:
    if not is_on(state):
        return None
    d = state.m46_resources
    rows = _region_rows(state)
    by_region: dict[int, list[ResourceLine]] = {}
    by_uid: dict[int, list[ResourceLine]] = {}
    for did in sorted(d["defs"]):
        df = d["defs"][did]
        ry = d["records"][did]["revealed_year"] if df["status"] == HIDDEN else -1
        if df["status"] == HIDDEN and ry < 0:
            continue  # still hidden: nothing about it is shown
        text = STATUS_KO[df["status"]] + (f" ({ry}년 발견)" if ry >= 0 else "")
        if df.get("production_basis") in PRODUCTION_KO:
            text += f"({PRODUCTION_KO[df['production_basis']]} · 현재 산출량 보장 없음)"
        for p in df["parts"]:
            ln = ResourceLine(did, df["name_ko"], df["resource_name_ko"], df["status"], text, p["amount"],
                              df["amount_unit"], p["share"], ry, str(df.get("source", "")))
            r = rows.get(p["state_uid"])
            if r is not None:
                by_region.setdefault(r, []).append(ln)
            else:  # a read-only historical state (the block's check proved it is one of the approved 1836 states)
                by_uid.setdefault(int(p["state_uid"]), []).append(ln)
    label = ("합성 시험 자료(역사 근거 아님)" if d["synthetic"] else "역사 자료") + f" · 자료 해시 {d['data_sha256'][:12]}"
    return ResourceView(bool(d["synthetic"]), label, int(d["judged_through_year"]),
                        {r: tuple(v) for r, v in by_region.items()}, {u: tuple(v) for u, v in by_uid.items()})


def line_text(ln: ResourceLine) -> str:
    amt = "매장량 미상" if ln.amount is None else f"{ln.amount:,} {ln.amount_unit or ''}".rstrip()
    share = "" if ln.share >= 1.0 else f" · 이 주 몫 {ln.share * 100:.0f}%"
    # ETS-M46-R2-23: the player's tab shows the deposit's name, resource, development status and amount only; its
    # evidence (ln.source), sources and research notes stay in the data file and the review documents, never here.
    return f"<b>{html.escape(ln.name)}</b> — {html.escape(ln.resource)} · {ln.status_text} · {amt}{share}"
