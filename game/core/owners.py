"""Building owner references: what each owner points at, and whether it can point there (M42-012).

An owner is ``bldg_owner_entity_id[b]`` = (type, index) encoded by ``encode_owner_entity_id``. Scenario
files name POP owners by the pop's permanent id ({"pop_id": id}); the loader turns that into the pop's
row, and pop rows are only ever appended (hiring targets, splits), never removed or reordered, so a row
stays valid for the whole game and in saves.

Foreign ownership is allowed: a building may belong to another country or to a pop of another country.
``classify_owners`` reports it so an audit can tell a deliberate foreign owner from a broken reference;
``owner_errors`` only refuses owners that point at nothing.
"""

from __future__ import annotations

from game.core.constants import OWNER_CORP, OWNER_COUNTRY, OWNER_POP, decode_owner_entity_id

OWNER_TYPE_NAMES = {OWNER_COUNTRY: "COUNTRY", OWNER_POP: "POP", OWNER_CORP: "CORP"}


def entity_ref_error(state, entity_id: int) -> str | None:
    """Why an encoded owner / payer entity points at nothing (None when it points at a real row)."""
    limit = {OWNER_COUNTRY: int(state.country_id.shape[0]), OWNER_POP: int(state.pop_id.shape[0]),
             OWNER_CORP: int(state.corp_capital.shape[0])}
    etype, eidx = decode_owner_entity_id(int(entity_id))
    if etype not in limit:
        return f"종류 {etype}을 알 수 없습니다"
    if not 0 <= eidx < limit[etype]:
        return f"{OWNER_TYPE_NAMES[etype]} {eidx}가 없습니다(0~{limit[etype] - 1})"
    return None


def owner_errors(state) -> list[str]:
    """Owners that point at nothing: unknown type, or a country / pop / corporation row that does not exist."""
    n_c, n_p, n_k = int(state.country_id.shape[0]), int(state.pop_id.shape[0]), int(state.corp_capital.shape[0])
    limit = {OWNER_COUNTRY: n_c, OWNER_POP: n_p, OWNER_CORP: n_k}
    errors: list[str] = []
    for b in range(int(state.bldg_id.shape[0])):
        etype, eidx = decode_owner_entity_id(int(state.bldg_owner_entity_id[b]))
        key = state.bldg_idx_to_key[b] if b < len(state.bldg_idx_to_key) else f"#{b}"
        if etype not in limit:
            errors.append(f"건물 {key}(행 {b})의 소유자 종류 {etype}을 알 수 없습니다")
        elif not 0 <= eidx < limit[etype]:
            errors.append(f"건물 {key}(행 {b})의 소유자 {OWNER_TYPE_NAMES[etype]} {eidx}가 없습니다(0~{limit[etype] - 1})")
    return errors


def classify_owners(state) -> list[dict]:
    """One row per building: its region and country, the owner, and how the owner relates to it.

    relation: "own_country", "foreign_country", "pop_same_region", "pop_same_country_other_region",
    "pop_foreign_country", "corp", or "invalid".
    """
    codes = list(state.country_idx_to_code)
    out: list[dict] = []
    bad = {int(e.split("(행 ")[1].split(")")[0]) for e in owner_errors(state)}
    for b in range(int(state.bldg_id.shape[0])):
        r = int(state.bldg_region_id[b])
        c = int(state.region_owner_country_id[r])
        etype, eidx = decode_owner_entity_id(int(state.bldg_owner_entity_id[b]))
        row = {"building": state.bldg_idx_to_key[b] if b < len(state.bldg_idx_to_key) else f"#{b}",
               "region": state.region_idx_to_code[r] if r < len(state.region_idx_to_code) else str(r),
               "country": codes[c] if 0 <= c < len(codes) else str(c),
               "owner_type": OWNER_TYPE_NAMES.get(etype, str(etype)), "owner_index": eidx}
        if b in bad:
            row["relation"] = "invalid"
        elif etype == OWNER_COUNTRY:
            row["owner"] = codes[eidx] if eidx < len(codes) else str(eidx)
            row["relation"] = "own_country" if eidx == c else "foreign_country"
        elif etype == OWNER_POP:
            pr = int(state.pop_region_id[eidx])
            pc = int(state.region_owner_country_id[pr])
            row["owner"] = f"pop {int(state.pop_id[eidx])}"
            row["relation"] = ("pop_same_region" if pr == r else
                               "pop_same_country_other_region" if pc == c else "pop_foreign_country")
        else:
            row["relation"] = "corp"
        out.append(row)
    return out
