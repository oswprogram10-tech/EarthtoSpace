"""F-06 / FX-N01: a semantic state hash keyed by permanent identifiers, owners included.

The official ``SimState.compute_state_hash`` (unchanged: the reference hashes depend on it) hashes
arrays in dense order and leaves building owners out. This hash is a separate verification metric:

  * every entity is visited in permanent-UID order (countries by country_uid, regions by region_uid,
    buildings by bldg_uid, pops by pop_uid), so two states that differ only in how rows are laid out
    hash the same;
  * every reference is written as a permanent UID: a pop's or building's region, a region's owner and
    market owner country, and each building's owner as (owner type, owner UID); a dangling owner is
    written as such, so it changes the hash instead of being skipped;
  * values are written as exact little-endian bytes (no rounding): equal means bit-identical.

It covers the economy and population (money, goods, people, employment, ownership), not caches, UI
names or per-week scratch arrays.
"""

from __future__ import annotations

import hashlib

import numpy as np

from game.core.constants import OWNER_CORP, OWNER_COUNTRY, OWNER_POP
from game.core.owners import corp_uids

_COUNTRY = ("country_treasury", "country_investment_pool", "country_laws", "country_tax_level",
            "country_tech_owned", "country_tech_progress", "country_ig_clout", "country_ig_approval",
            "country_institution_levels", "country_emergency_supply_flag")
_REGION = ("region_stockpile", "region_stockpile_max", "region_turmoil", "region_local_goods",
           "region_edu_inst_lvl", "region_uni_levels")
_BLDG = ("bldg_level", "bldg_cash_reserve", "bldg_reserved_cash", "bldg_wage_rate", "bldg_job_slots",
         "bldg_employed_by_prof", "bldg_is_bankrupt", "bldg_throttle")
_POP = ("pop_profession", "pop_culture", "pop_religion", "pop_generation", "pop_size", "pop_cash", "pop_wealth",
        "pop_sol", "pop_literacy", "pop_radical_ratio", "pop_loyalist_ratio", "pop_residency_years")


def _put(h, arr: np.ndarray) -> None:
    a = np.ascontiguousarray(arr)
    h.update(a.dtype.str.encode("ascii"))
    h.update(np.asarray(a.shape, dtype="<i8").tobytes())
    h.update(a.astype(a.dtype.newbyteorder("<")).tobytes())


def owner_uid_pairs(state) -> np.ndarray:
    """int64[B, 2]: (owner type, owner permanent UID) per building; UID -1 for a dangling reference."""
    ids = state.bldg_owner_entity_id.astype(np.int64)
    etype = (ids >> np.int64(56)) & np.int64(0xFF)
    idx = ids & np.int64(0xFFFFFFFF)
    out = np.stack([etype, np.full(ids.shape[0], -1, dtype=np.int64)], axis=1)
    for t, uids in ((OWNER_COUNTRY, state.country_uid), (OWNER_POP, state.pop_uid)):
        m = (etype == t) & (idx < uids.shape[0])
        out[m, 1] = uids[idx[m]]
    m = (etype == OWNER_CORP) & (idx < state.corp_id.shape[0])
    if m.any():
        # the saved corp_id; equal to the row in every shipped scenario and save, so those hashes are unchanged.
        # A corporation without a usable id stays distinct (-2 - row): two of them never hash as one.
        uids = corp_uids(state)[idx[m]]
        out[m, 1] = np.where(uids >= 0, uids, -2 - idx[m])
    return out


def compute_semantic_hash(state) -> str:
    h = hashlib.sha256(b"e2s-semantic-v1")
    h.update(np.int64(state.current_week).tobytes())
    c_ord = np.argsort(state.country_uid, kind="stable")
    r_ord = np.argsort(state.region_uid, kind="stable")
    b_ord = np.argsort(state.bldg_uid, kind="stable")
    p_ord = np.argsort(state.pop_uid, kind="stable")
    _put(h, state.country_uid[c_ord])
    for name in _COUNTRY:
        _put(h, getattr(state, name)[c_ord])
    _put(h, state.region_uid[r_ord])
    owner = state.region_owner_country_id[r_ord]
    _put(h, np.where(owner >= 0, state.country_uid[np.maximum(owner, 0)], -1))
    mkt_owner = state.market_owner_country_id[state.region_market_id[r_ord]]
    _put(h, state.country_uid[mkt_owner])
    for name in _REGION:
        _put(h, getattr(state, name)[r_ord])
    _put(h, state.bldg_uid[b_ord])
    _put(h, state.region_uid[state.bldg_region_id[b_ord]])
    _put(h, owner_uid_pairs(state)[b_ord])
    for name in _BLDG:
        _put(h, getattr(state, name)[b_ord])
    _put(h, state.pop_uid[p_ord])
    _put(h, state.region_uid[state.pop_region_id[p_ord]])
    for name in _POP:
        _put(h, getattr(state, name)[p_ord])
    m_ord = np.argsort(state.country_uid[state.market_owner_country_id], kind="stable")
    _put(h, state.country_uid[state.market_owner_country_id[m_ord]])
    _put(h, state.market_current_price[m_ord])
    return h.hexdigest()
