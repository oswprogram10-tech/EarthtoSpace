"""M4-1-REGION-EDIT-01: player split and rename of its own land regions inside one save.

CONTRACT ONLY (filled in by task RE-A). Shared by the core (engine), the UI (read-only checks on a
StateSnapshot) and the verification tests (RE-C). Signatures, reason codes and return shapes here are
fixed; changing them needs the reviewer's approval.

Rules (from the request):
- Applies only inside the running save: scenario / history / base map files are never written.
- The acting country must be the real player country of the command and own the region; the region must
  be a land region bound to the map; the moved provinces must be a non-empty proper subset of the
  provinces the region really holds now, and must match the selection the player saw (stale check).
- Every check runs before any mutation; a refused command changes nothing and consumes no UID.
- Existing region uid / internal code and every province uid stay; only the new region gets a new uid.
  Owner country and market stay for both parts.
- Only real land/sea connections from the map are used for the new region; no invented LAND_RAIL link.
- If keeping or inheriting anything (POPs, buildings, political rights, stockpiles, cash, long contracts,
  cargo, queues, ...) is not certain, the whole split is refused with a concrete reason.
- Names: str.strip + unicodedata NFC, then safety checks; only region_display_names changes.
"""

from __future__ import annotations

from dataclasses import dataclass

# Refusal reason codes. The engine rejects with f"REGION_EDIT_{code}"; the UI shows REASON_TEXT_KO[code].
OK = "OK"
NOT_PLAYER = "NOT_PLAYER"  # command country is not the player country it claims to be
NO_REGION = "NO_REGION"  # region uid unknown (or removed)
NOT_OWNER = "NOT_OWNER"  # region owned by another country
NOT_LAND = "NOT_LAND"  # not a ground region on the Earth map (space / orbit / unmapped)
NO_GEOGRAPHY = "NO_GEOGRAPHY"  # scenario has no province map / connection data (1957, 2035): split unsupported
EMPTY_SELECTION = "EMPTY_SELECTION"
WHOLE_REGION = "WHOLE_REGION"  # selection is every province: not a proper subset
FOREIGN_PROVINCE = "FOREIGN_PROVINCE"  # a selected province is unknown or not in this region now
STALE_SELECTION = "STALE_SELECTION"  # region's provinces differ from what the player saw / name changed
DISCONNECTED = "DISCONNECTED"  # new part or remainder would not be connected by real map adjacency
CONNECTION_LOSS = "CONNECTION_LOSS"  # split would leave an existing connection without a real basis
UNCERTAIN_STATE = "UNCERTAIN_STATE"  # something whose keeping / inheritance is not certain (detail says what)
BAD_NAME = "BAD_NAME"  # empty after trim, too long, control / unsafe characters
DUPLICATE_NAME = "DUPLICATE_NAME"  # same display name as another region of the same country

REASON_CODES: tuple[str, ...] = (
    NOT_PLAYER, NO_REGION, NOT_OWNER, NOT_LAND, NO_GEOGRAPHY, EMPTY_SELECTION, WHOLE_REGION,
    FOREIGN_PROVINCE, STALE_SELECTION, DISCONNECTED, CONNECTION_LOSS, UNCERTAIN_STATE, BAD_NAME,
    DUPLICATE_NAME,
)

REASON_TEXT_KO: dict[str, str] = {
    NOT_PLAYER: "플레이어 국가의 명령이 아닙니다.",
    NO_REGION: "해당 주를 찾을 수 없습니다.",
    NOT_OWNER: "자국이 소유한 주가 아닙니다.",
    NOT_LAND: "지상 지도에 있는 주가 아닙니다.",
    NO_GEOGRAPHY: "이 시나리오에는 프로빈스 지도·연결 정보가 없어 주 분할을 지원하지 않습니다.",
    EMPTY_SELECTION: "떼어 낼 프로빈스를 하나 이상 고르세요.",
    WHOLE_REGION: "주의 모든 프로빈스를 고를 수는 없습니다. 원래 주에 하나 이상 남겨야 합니다.",
    FOREIGN_PROVINCE: "이 주에 속하지 않은 프로빈스가 선택되었습니다.",
    STALE_SELECTION: "선택한 뒤 주의 상태가 바뀌었습니다. 다시 선택하세요.",
    DISCONNECTED: "새 주나 남는 주가 지리적으로 이어지지 않습니다.",
    CONNECTION_LOSS: "이 분할은 기존 교통 연결의 실제 근거를 없앱니다.",
    UNCERTAIN_STATE: "보존·승계를 확실히 할 수 없는 항목이 있어 분할할 수 없습니다.",
    BAD_NAME: "사용할 수 없는 이름입니다.",
    DUPLICATE_NAME: "같은 나라에 이미 같은 이름의 주가 있습니다.",
}

MAX_NAME_LEN = 40  # TODO(balance): display-name length limit (characters after NFC)


@dataclass(frozen=True)
class Verdict:
    """Result of a check. ``code`` is OK or one of REASON_CODES; ``detail`` is a concrete Korean reason."""

    code: str
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.code == OK


def normalize_region_name(raw: str) -> tuple[str, Verdict]:
    """trim + NFC + safety checks. Returns (clean name, verdict). Pure function."""
    raise NotImplementedError("RE-A")


def split_support(view, country_id: int, region_uid: int) -> Verdict:
    """Can this country split this region at all (before choosing provinces)? ``view`` is a SimState or a
    StateSnapshot. Used by the UI to enable the split action or show the reason (NO_GEOGRAPHY on 1957/2035)."""
    raise NotImplementedError("RE-A")


def rename_support(view, country_id: int, region_uid: int) -> Verdict:
    """Can this country rename this region? Works without map geography (1957/2035) for own land regions."""
    raise NotImplementedError("RE-A")


def check_split(state, cmd, player_country_id: int) -> Verdict:
    """Every check of a SplitRegionCommand, without changing ``state``."""
    raise NotImplementedError("RE-A")


def apply_split(state, cmd, player_country_id: int) -> tuple[Verdict, int]:
    """Check, then split atomically. Returns (verdict, new region index or -1). Refused => state unchanged."""
    raise NotImplementedError("RE-A")


def check_rename(state, cmd, player_country_id: int) -> Verdict:
    """Every check of a RenameRegionCommand, without changing ``state``."""
    raise NotImplementedError("RE-A")


def apply_rename(state, cmd, player_country_id: int) -> Verdict:
    """Check, then set region_display_names[region]. Refused => state unchanged."""
    raise NotImplementedError("RE-A")
