"""v4.2 politics registry (design 8.3.3-8.3.10): 40 law categories, 157 options, 18 interest groups, 6 institutions.

The canon lives in data/politics/*.json; this module loads it once, checks the contract (counts, unique
IDs, slots that match game.core.constants) and offers lookups. Effects are not here: a 'registered'
category is stored and saved but nothing in the engine reads it yet (design 8.3.21 activation gates).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from game.core import constants as K

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "politics"
EXPECTED_COUNTS = {"categories": 40, "options": 157, "interest_groups": 18, "institutions": 6}


class PoliticsRegistryError(ValueError):
    """The politics data breaks its contract."""


@dataclass(frozen=True, slots=True)
class LawOption:
    id: str
    category_id: str
    slot: int
    value: int
    name_ko: str


@dataclass(frozen=True, slots=True)
class LawCategory:
    id: str
    slot: int
    key: str
    group: str
    name_ko: str
    stage: str
    implementation_status: str
    options: tuple[LawOption, ...]


@dataclass(frozen=True, slots=True)
class LegacyComposite:
    id: str
    slot: int
    value: int
    maps_to: tuple[LawOption, ...]


@dataclass(frozen=True, slots=True)
class Registry:
    categories: tuple[LawCategory, ...]  # ordered by slot
    options: dict[str, LawOption]
    composites: tuple[LegacyComposite, ...]
    aliases: dict[str, str]
    interest_groups: tuple[dict, ...]
    institutions: tuple[dict, ...]

    def category(self, ref: str | int) -> LawCategory:
        if isinstance(ref, int):
            return self.categories[ref]
        for c in self.categories:
            if c.id == ref or c.key == ref:
                return c
        raise KeyError(ref)

    def option(self, law_id: str) -> LawOption:
        return self.options[self.aliases.get(law_id, law_id)]

    def option_at(self, slot: int, value: int) -> LawOption | None:
        for o in self.categories[slot].options:
            if o.value == value:
                return o
        return None


def _read(name: str) -> dict:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def build_registry(laws: dict, igs: dict, insts: dict) -> Registry:
    errors: list[str] = []
    cats: list[LawCategory] = []
    options: dict[str, LawOption] = {}
    for c in laws["categories"]:
        slot = int(c["slot"])
        const = getattr(K, f"LAW_SLOT_{c['key'].upper()}", None)
        legacy_const = {"D02": K.LAW_SLOT_SPACE, "D04": K.LAW_SLOT_LIFE_SUPPORT, "D05": K.LAW_SLOT_AI,
                        "B06": K.LAW_SLOT_TRADE, "D03": K.LAW_SLOT_COLONY, "D06": K.LAW_SLOT_ENV}.get(c["id"])
        if (legacy_const if legacy_const is not None else const) != slot:
            errors.append(f"{c['id']}: slot {slot} does not match game.core.constants")
        opts = []
        for o in c["options"]:
            opt = LawOption(str(o["id"]), str(c["id"]), slot, int(o["value"]), str(o["name_ko"]))
            if opt.id in options:
                errors.append(f"duplicate law id {opt.id}")
            options[opt.id] = opt
            opts.append(opt)
        values = [o.value for o in opts]
        if len(set(values)) != len(values) or min(values) < 0:
            errors.append(f"{c['id']}: option values must be unique and >= 0")
        cats.append(LawCategory(str(c["id"]), slot, str(c["key"]), str(c["group"]), str(c["name_ko"]),
                                str(c["stage"]), str(c["implementation_status"]), tuple(opts)))
    cats.sort(key=lambda c: c.slot)
    if [c.slot for c in cats] != list(range(K.LAW_CATEGORY_COUNT)):
        errors.append("law slots must be exactly 0..39")
    if len({c.id for c in cats}) != len(cats):
        errors.append("duplicate category id")

    composites = []
    for lc in laws.get("legacy_composites", []):
        cat_id, value = lc["slot_value"]
        slot = next((c.slot for c in cats if c.id == cat_id), -1)
        if lc["id"] in options:
            errors.append(f"legacy composite {lc['id']} must not be a current option")
        missing = [m for m in lc["maps_to"] if m not in options]
        if slot < 0 or missing:
            errors.append(f"legacy composite {lc['id']}: unknown category or targets {missing}")
            continue
        if any(o.value == int(value) for o in cats[slot].options):
            errors.append(f"legacy composite {lc['id']}: value {value} is taken by a current option")
        composites.append(LegacyComposite(str(lc["id"]), slot, int(value), tuple(options[m] for m in lc["maps_to"])))
    aliases = {str(k): str(v) for k, v in laws.get("aliases", {}).items()}
    for k, v in aliases.items():
        if v not in options or k in options:
            errors.append(f"alias {k} -> {v} is not a valid alias")

    ig_rows = tuple(sorted(igs["interest_groups"], key=lambda r: r["slot"]))
    if [r["slot"] for r in ig_rows] != list(range(K.IG_COUNT)) or len({r["id"] for r in ig_rows}) != K.IG_COUNT:
        errors.append("interest groups must have slots 0..17 and unique ids")
    inst_rows = tuple(sorted(insts["institutions"], key=lambda r: r["slot"]))
    if [r["slot"] for r in inst_rows] != list(range(K.INSTITUTION_COUNT)) or len({r["id"] for r in inst_rows}) != K.INSTITUTION_COUNT:
        errors.append("institutions must have slots 0..5 and unique ids")

    counts = {"categories": len(cats), "options": len(options), "interest_groups": len(ig_rows), "institutions": len(inst_rows)}
    for k, n in EXPECTED_COUNTS.items():
        if counts[k] != n:
            errors.append(f"{k}: {counts[k]} registered, contract says {n}")
    if errors:
        raise PoliticsRegistryError("; ".join(errors))
    return Registry(tuple(cats), options, tuple(composites), aliases, ig_rows, inst_rows)


@lru_cache(maxsize=1)
def registry() -> Registry:
    return build_registry(_read("laws.json"), _read("interest_groups.json"), _read("institutions.json"))


def apply_legacy_composites(laws_row: np.ndarray) -> None:
    """Mirror a legacy composite law (UBI, terraforming) into its v4.2 categories, in place.

    The legacy slot keeps its M3 value (its existing effect is unchanged); only the other categories the
    composite splits into are filled, and only where they are still unset.
    """
    if laws_row.shape[0] < K.LAW_CATEGORY_COUNT:
        return
    for comp in registry().composites:
        if int(laws_row[comp.slot]) != comp.value:
            continue
        for opt in comp.maps_to:
            if opt.slot != comp.slot and int(laws_row[opt.slot]) == K.LAW_VALUE_UNSET:
                laws_row[opt.slot] = np.int16(opt.value)


def widen_country_laws(old: np.ndarray) -> np.ndarray:
    """(C, n<=40) -> (C, 40): old columns kept, new ones unset, legacy composites mirrored."""
    n_c = old.shape[0]
    out = np.full((n_c, K.LAW_CATEGORY_COUNT), K.LAW_VALUE_UNSET, dtype=np.int16)
    out[:, : old.shape[1]] = old
    for c in range(n_c):
        apply_legacy_composites(out[c])
    return out


def widen_columns(old: np.ndarray, width: int) -> np.ndarray:
    """(N, n<=width) -> (N, width), new columns zero."""
    out = np.zeros((old.shape[0], width), dtype=old.dtype)
    out[:, : old.shape[1]] = old
    return out


AUTHORITY_CODES = {"national": 0, "federal_delegation": 1, "regional_autonomy": 2, "special_zone": 3, "emergency": 4}
LAWOVR_COLUMNS = ("lawovr_region_uid", "lawovr_slot", "lawovr_value", "lawovr_authority", "lawovr_basis",
                  "lawovr_since_week", "lawovr_until_week")
BASIS_CODES = {"constitution": 0, "statute": 1, "charter": 2, "treaty": 3, "decree": 4}


def load_country_politics(state, c_idx: int, cfg: dict) -> None:
    """Scenario country keys "law_categories" {category id: option id} and "institutions" {id: level}.

    The six M3 slots keep coming from the "laws" block; naming one of them here is an error, so a
    scenario cannot give one slot two values.
    """
    reg = registry()
    for cat_ref, law_id in (cfg.get("law_categories") or {}).items():
        cat = reg.category(str(cat_ref))
        if cat.slot < K.LEGACY_LAW_SLOT_COUNT:
            raise PoliticsRegistryError(f"law_categories: {cat.id} is an M3 slot, set it in 'laws'")
        opt = reg.option(str(law_id))
        if opt.slot != cat.slot:
            raise PoliticsRegistryError(f"law_categories: {law_id} is not an option of {cat.id}")
        state.country_laws[c_idx, cat.slot] = np.int16(opt.value)
    inst_slot = {r["id"]: r["slot"] for r in reg.institutions}
    for inst_id, level in (cfg.get("institutions") or {}).items():
        if inst_id not in inst_slot or not (0 <= int(level) <= K.INSTITUTION_MAX_LEVEL):
            raise PoliticsRegistryError(f"institutions: bad entry {inst_id}={level}")
        state.country_institution_levels[c_idx, inst_slot[inst_id]] = np.int8(int(level))
    apply_legacy_composites(state.country_laws[c_idx])


def load_law_overrides(state, rows: list, region_code_to_idx: dict[str, int]) -> None:
    """Scenario "law_overrides": [{region, category, option, authority, basis, since_week, until_week}]."""
    reg = registry()
    out: list[tuple] = []
    seen: set[tuple[int, int]] = set()
    for r in rows:
        code = str(r["region"])
        if code not in region_code_to_idx:
            raise PoliticsRegistryError(f"law_overrides: unknown region {code}")
        cat = reg.category(str(r["category"]))
        opt = reg.option(str(r["option"]))
        if opt.slot != cat.slot:
            raise PoliticsRegistryError(f"law_overrides: {opt.id} is not an option of {cat.id}")
        uid = int(state.region_uid[region_code_to_idx[code]])
        if (uid, cat.slot) in seen:
            raise PoliticsRegistryError(f"law_overrides: two overrides for {code} {cat.id}")
        seen.add((uid, cat.slot))
        out.append((uid, cat.slot, opt.value, AUTHORITY_CODES[str(r.get("authority", "national"))],
                    BASIS_CODES[str(r.get("basis", "statute"))], int(r.get("since_week", 0)), int(r.get("until_week", -1))))
    out.sort()
    cols = list(zip(*out)) if out else [()] * 7
    state.lawovr_region_uid = np.array(cols[0], dtype=np.int64)
    state.lawovr_slot = np.array(cols[1], dtype=np.int16)
    state.lawovr_value = np.array(cols[2], dtype=np.int16)
    state.lawovr_authority = np.array(cols[3], dtype=np.int8)
    state.lawovr_basis = np.array(cols[4], dtype=np.int8)
    state.lawovr_since_week = np.array(cols[5], dtype=np.int32)
    state.lawovr_until_week = np.array(cols[6], dtype=np.int32)


def allowed_law_values(slot: int) -> frozenset[int]:
    """Values a country or override may hold in a slot: its options, the legacy composite value of that
    slot (UBI, terraforming), and "unset" (-1) outside the six M3 slots."""
    reg = registry()
    vals = {o.value for o in reg.categories[slot].options}
    vals |= {c.value for c in reg.composites if c.slot == slot}
    if slot >= K.LEGACY_LAW_SLOT_COUNT:
        vals.add(K.LAW_VALUE_UNSET)
    return frozenset(vals)


def politics_errors(state) -> list[str]:
    """M42-003: value / reference / duplicate checks of the format-4 politics arrays of a loaded save.

    Shapes and dtypes are checked by persistence before this; here every value must mean something."""
    errors: list[str] = []
    laws = state.country_laws
    for slot in range(min(laws.shape[1], K.LAW_CATEGORY_COUNT)):
        ok = allowed_law_values(slot)
        col = laws[:, slot]
        bad = sorted({int(v) for v in col.tolist()} - ok)
        if bad:
            errors.append(f"country_laws 칸 {slot}: 없는 법 선택지 값 {bad[:3]}")
    lv = state.country_institution_levels
    if lv.size and (int(lv.min()) < 0 or int(lv.max()) > K.INSTITUTION_MAX_LEVEL):
        errors.append(f"country_institution_levels: 0~{K.INSTITUTION_MAX_LEVEL} 밖의 값 ({int(lv.min())}~{int(lv.max())})")
    for name in ("country_ig_clout", "country_ig_approval", "country_ruling_ig_clout"):
        arr = getattr(state, name)
        if arr.size and not np.all(np.isfinite(arr)):
            errors.append(f"{name}: 숫자가 아닌 값(NaN/무한)이 있습니다")
    clout = state.country_ig_clout
    if clout.size and np.all(np.isfinite(clout)) and (float(clout.min()) < 0.0 or float(clout.max()) > 1.0 + 1e-6):
        errors.append("country_ig_clout: 0~1 밖의 영향력이 있습니다")
    n = int(state.lawovr_region_uid.shape[0])
    if n:
        uids = set(state.region_uid.tolist())
        auth, basis = set(AUTHORITY_CODES.values()), set(BASIS_CODES.values())
        seen: dict[tuple[int, int], list[tuple[int, int]]] = {}
        for k in range(n):
            uid, slot = int(state.lawovr_region_uid[k]), int(state.lawovr_slot[k])
            val, since, until = int(state.lawovr_value[k]), int(state.lawovr_since_week[k]), int(state.lawovr_until_week[k])
            where = f"지역 법 예외 {k}행"
            if uid not in uids:
                errors.append(f"{where}: 없는 지역 UID {uid}")
            if not (0 <= slot < K.LAW_CATEGORY_COUNT):
                errors.append(f"{where}: 없는 법 칸 {slot}")
                continue
            if val == K.LAW_VALUE_UNSET or val not in allowed_law_values(slot):
                errors.append(f"{where}: 칸 {slot}에 없는 선택지 값 {val}")
            if int(state.lawovr_authority[k]) not in auth:
                errors.append(f"{where}: 없는 관할 코드 {int(state.lawovr_authority[k])}")
            if int(state.lawovr_basis[k]) not in basis:
                errors.append(f"{where}: 없는 근거 코드 {int(state.lawovr_basis[k])}")
            if since < 0 or (until != -1 and until <= since) or until < -1:
                errors.append(f"{where}: 기간이 맞지 않습니다 ({since}~{until})")
            for s2, u2 in seen.get((uid, slot), []):  # same region and slot: periods must not overlap
                end1 = until if until >= 0 else 2**31
                end2 = u2 if u2 >= 0 else 2**31
                if since < end2 and s2 < end1:
                    errors.append(f"{where}: 같은 지역·법 칸의 예외가 겹칩니다 (UID {uid}, 칸 {slot})")
                    break
            seen.setdefault((uid, slot), []).append((since, until))
    return errors


def end_region_law(state, region_idx: int, slot: int) -> None:
    """End a region's own law in one slot from this week on: past rows stay as history, an active row is closed at this
    week, rows that would start now or later are removed."""
    week = int(state.current_week)
    mine = (state.lawovr_region_uid == int(state.region_uid[region_idx])) & (state.lawovr_slot == slot)
    active = mine & (state.lawovr_since_week < week) & ((state.lawovr_until_week < 0) | (state.lawovr_until_week > week))
    state.lawovr_until_week[active] = week
    keep = ~(mine & (state.lawovr_since_week >= week))
    for name in LAWOVR_COLUMNS:
        setattr(state, name, getattr(state, name)[keep])


def set_region_law(state, region_idx: int, slot: int, value: int, authority: str, basis: str) -> None:
    """Give one region its own law from this week on (open-ended); its previous own law in that slot ends."""
    end_region_law(state, region_idx, slot)
    row = (int(state.region_uid[region_idx]), slot, value, AUTHORITY_CODES[authority], BASIS_CODES[basis],
           int(state.current_week), -1)
    for name, v in zip(LAWOVR_COLUMNS, row):
        arr = getattr(state, name)
        setattr(state, name, np.append(arr, np.array([v], dtype=arr.dtype)))


def effective_law(state, region_idx: int, slot: int) -> int:
    """The law value that applies in a region: an active override, else its owner's national law. ``state`` is the
    SimState or a StateSnapshot (same column names)."""
    uids = state.region_uid if hasattr(state, "region_uid") else state.region_uids  # the snapshot's name for it
    uid = int(uids[region_idx]) if uids.shape[0] > region_idx else -1
    week = int(state.current_week)
    hit = np.nonzero((state.lawovr_region_uid == uid) & (state.lawovr_slot == slot))[0]
    for k in hit:
        if int(state.lawovr_since_week[k]) <= week and (int(state.lawovr_until_week[k]) < 0 or week < int(state.lawovr_until_week[k])):
            return int(state.lawovr_value[k])
    owner = int(state.region_owner_country_id[region_idx])
    return int(state.country_laws[owner, slot]) if owner >= 0 else K.LAW_VALUE_UNSET
