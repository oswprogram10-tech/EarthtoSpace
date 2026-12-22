"""ETS-M5C-CORP-OWNER-IDENTITY-R1: who owns, operates, governs and was delegated what, as separate permanent references.

Design v4.4: R2D-APP-02 (ownership, extraction, permits, delegation and sovereignty are different things), UD-08 (a
delegation has a basis, parties, scope, period and end), CORP-08 (owning facilities never brings power to govern).

A read-only adapter over records the game already keeps; it adds no state, no command and no rule:

  owner         bldg_owner_entity_id, as a permanent reference (game.core.owners)
  owner's home  the owner country itself / the country governing the owning pop's region / the corporation's HQ country
  jurisdiction  region_owner_country_id: the country that governs the region the facility stands in
  delegations   lawovr_* rows of that region whose authority is not "national" (the only delegation record there is)

Nothing keeps an operator, a sovereign, or the two parties of a delegation: those are always MISSING. One right is never
derived from another, so an owner is not reported as the operator and a facility gives its owner no jurisdiction.
References are permanent ids; they may be compared across weeks, saves and row layouts.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.core import constants as K
from game.core.owners import owner_ref
from game.politics.registry import AUTHORITY_CODES, BASIS_CODES, registry

KNOWN, NONE, MISSING, INVALID = "KNOWN", "NONE", "MISSING", "INVALID"  # recorded / recorded as nobody / no record / broken
ACTIVE, EXPIRED, NOT_STARTED = "ACTIVE", "EXPIRED", "NOT_STARTED"
_AUTHORITY = {v: k for k, v in AUTHORITY_CODES.items()}
_BASIS = {v: k for k, v in BASIS_CODES.items()}


@dataclass(frozen=True, slots=True)
class Party:
    status: str
    ref: str = ""  # "country:<uid>" / "pop:<uid>" / "corp:<corp_id>", only when KNOWN


_NO_RECORD = Party(MISSING)


@dataclass(frozen=True, slots=True)
class Delegation:
    region: str
    law_category: str  # the scope: this law, in this region only
    law_value: int
    authority: str
    basis: str
    since_week: int
    until_week: int  # first week it no longer applies; -1 = open-ended
    status: str
    delegator: Party = _NO_RECORD
    delegatee: Party = _NO_RECORD


@dataclass(frozen=True, slots=True)
class FacilityRights:
    facility: str
    region: str
    owner: Party
    owner_home: Party
    operator: Party
    jurisdiction: Party
    sovereignty: Party
    delegations: tuple[Delegation, ...]

    @property
    def foreign_owned(self) -> bool | None:
        """The owner's recorded home differs from the governing country; None when either is not known."""
        if self.owner_home.status != KNOWN or self.jurisdiction.status != KNOWN:
            return None
        return self.owner_home.ref != self.jurisdiction.ref


def _country(st, c: int) -> Party:
    if c == -1:
        return Party(NONE)
    return Party(KNOWN, f"country:{int(st.country_uid[c])}") if 0 <= c < st.country_uid.shape[0] else Party(INVALID)


def _owner_home(st, entity_id: int) -> Party:
    etype, i = K.decode_owner_entity_id(entity_id)
    if etype == K.OWNER_COUNTRY:
        return _country(st, i)
    if etype == K.OWNER_POP:
        return _country(st, int(st.region_owner_country_id[st.pop_region_id[i]]))
    return _country(st, int(st.corp_hq_country_id[i]))


def jurisdiction(st, region_row: int) -> Party:
    return _country(st, int(st.region_owner_country_id[region_row]))


def delegations(st, region_row: int) -> tuple[Delegation, ...]:
    """Every recorded delegation of a region, ended ones included (``status``), oldest first. Empty = none recorded."""
    uid, week, out = int(st.region_uid[region_row]), int(st.current_week), []
    for k in np.flatnonzero(st.lawovr_region_uid == uid).tolist():
        # a record without its authority or basis is broken, not "national"
        authority = _AUTHORITY.get(int(st.lawovr_authority[k]), "") if k < st.lawovr_authority.shape[0] else ""
        if authority == "national":
            continue  # the country's own law for this region: an exception, not a delegation
        since, until = int(st.lawovr_since_week[k]), int(st.lawovr_until_week[k])
        basis = _BASIS.get(int(st.lawovr_basis[k]), "") if k < st.lawovr_basis.shape[0] else ""
        slot = int(st.lawovr_slot[k])
        if not authority or not basis or not 0 <= slot < K.LAW_CATEGORY_COUNT:
            status = INVALID
        elif week < since:
            status = NOT_STARTED
        else:
            status = EXPIRED if 0 <= until <= week else ACTIVE
        category = registry().category(slot).id if 0 <= slot < K.LAW_CATEGORY_COUNT else ""
        out.append(Delegation(f"region:{uid}", category, int(st.lawovr_value[k]), authority, basis, since, until, status))
    return tuple(sorted(out, key=lambda d: (d.since_week, d.law_category)))


def facility_rights(st, facility_uid: int) -> FacilityRights | None:
    """The separate rights around one facility by its permanent id (``bldg_uid``); None when no facility has that id."""
    hit = np.flatnonzero(st.bldg_uid == int(facility_uid))
    if hit.size != 1:
        return None
    b = int(hit[0])
    r, entity_id = int(st.bldg_region_id[b]), int(st.bldg_owner_entity_id[b])
    ref = owner_ref(st, entity_id)
    return FacilityRights(
        facility=f"facility:{int(facility_uid)}", region=f"region:{int(st.region_uid[r])}",
        owner=Party(KNOWN, str(ref)) if ref else Party(INVALID),
        owner_home=_owner_home(st, entity_id) if ref else Party(INVALID),
        operator=_NO_RECORD, jurisdiction=jurisdiction(st, r), sovereignty=_NO_RECORD, delegations=delegations(st, r))
