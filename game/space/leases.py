"""M3 Equatorial Launch Site Lease Treaties (Master Plan §8.1.3)."""

from __future__ import annotations

import numpy as np

from game.core.constants import (
    LAW_SLOT_SPACE,
    LAYER_EARTH,
    compute_latitude_multiplier_deg,
)
from game.core.state import SimState

MIN_LEASE_FEE = 400.0   # TODO(balance): baseline equatorial pad lease floor
MAX_LEASE_FEE = 15000.0  # TODO(balance): baseline equatorial pad lease cap
DEFAULT_LEASE_DURATION_WEEKS = 104


def compute_lease_fee_bounds(state: SimState, lessee_cid: int, host_region_id: int) -> tuple[float, float]:
    """Compute (min_fee, max_fee) scaled by lessee->host launchpad latitude advantage."""
    lat_deg = float(np.rad2deg(float(state.region_latitude[host_region_id])))
    host_mult = compute_latitude_multiplier_deg(lat_deg)
    lessee_mult = (
        float(state.country_launchpad_mult[lessee_cid])
        if 0 <= lessee_cid < state.country_launchpad_mult.shape[0]
        else 1.25
    )
    adv = max(0.02, lessee_mult - host_mult)
    min_fee = max(MIN_LEASE_FEE, round(2000.0 * adv, 1))
    return min_fee, MAX_LEASE_FEE


def evaluate_lease_consent(
    state: SimState,
    lessee_cid: int,
    host_cid: int,
    host_region_id: int,
    weekly_fee: float,
) -> tuple[bool, str]:
    """Check host consent, fee bounds, turmoil, and sovereignty criteria for a pad lease."""
    n_c = int(state.country_id.shape[0])
    n_r = int(state.region_id.shape[0])
    if not (0 <= lessee_cid < n_c and 0 <= host_cid < n_c and 0 <= host_region_id < n_r):
        return False, "INVALID_IDS"
    if lessee_cid == host_cid:
        return False, "SELF_LEASE"
    if int(state.region_layer[host_region_id]) != LAYER_EARTH:
        return False, "NOT_EARTH_REGION"
    if int(state.region_owner_country_id[host_region_id]) != host_cid:
        return False, "WRONG_HOST_OWNER"
    if float(state.region_turmoil[host_region_id]) > 0.45:
        return False, "HOST_TURMOIL_TOO_HIGH"

    min_fee, max_fee = compute_lease_fee_bounds(state, lessee_cid, host_region_id)
    fee = float(weekly_fee)
    if fee < min_fee or fee > max_fee:
        return False, "FEE_OUT_OF_BOUNDS"
    if float(state.country_treasury[lessee_cid]) < fee * 4.0:
        return False, "LESSEE_INSUFFICIENT_FUNDS"

    # Host space monopoly (slot 0 == 0) demands at least 1.5x minimum fee for strategic pad access
    if int(state.country_laws[host_cid, LAW_SLOT_SPACE]) == 0 and fee < min_fee * 1.5:
        return False, "HOST_MONOPOLY_REFUSAL"
    return True, "ACCEPTED"


def sign_lease_treaty(
    state: SimState,
    lessee_cid: int,
    host_cid: int,
    host_region_id: int,
    weekly_fee: float = 1500.0,
    duration_weeks: int = DEFAULT_LEASE_DURATION_WEEKS,
) -> dict | None:
    """Establish an equatorial launchpad lease treaty after host consent & fee validation."""
    ok, _reason = evaluate_lease_consent(state, lessee_cid, host_cid, host_region_id, weekly_fee)
    if not ok:
        return None

    for tr in state.lease_treaties:
        if int(tr["lessee_country_id"]) == lessee_cid and int(tr["host_region_id"]) == host_region_id:
            return tr

    lat_deg = float(np.rad2deg(float(state.region_latitude[host_region_id])))
    lat_mult = round(compute_latitude_multiplier_deg(lat_deg), 4)
    dur = max(12, int(duration_weeks))
    entry = {
        "lessee_country_id": int(lessee_cid),
        "lessee_tag": state.country_idx_to_code[lessee_cid],
        "host_country_id": int(host_cid),
        "host_tag": state.country_idx_to_code[host_cid],
        "host_region_id": int(host_region_id),
        "host_region_name": state.region_display_names[host_region_id],
        "latitude_deg": lat_deg,
        "launch_mult": lat_mult,
        "weekly_fee": float(weekly_fee),
        "signed_week": int(state.current_week),
        "expires_week": int(state.current_week) + dur,
    }
    state.lease_treaties.append(entry)
    return entry


def cancel_lease_treaty(state: SimState, lessee_cid: int, host_region_id: int) -> bool:
    """Cancel an existing equatorial launchpad lease treaty."""
    before = len(state.lease_treaties)
    state.lease_treaties = [
        tr
        for tr in state.lease_treaties
        if not (int(tr["lessee_country_id"]) == lessee_cid and int(tr["host_region_id"]) == host_region_id)
    ]
    return len(state.lease_treaties) < before


def is_country_authorized_for_launch_site(state: SimState, country_idx: int, site_id: int) -> bool:
    """Return True if site_id is an Earth launch region owned or actively leased by country_idx."""
    n_r = int(state.region_id.shape[0])
    if not (0 <= site_id < n_r):
        return False
    if int(state.region_layer[site_id]) != LAYER_EARTH and int(state.region_has_atmosphere[site_id]) == 0:
        return False
    if int(state.region_owner_country_id[site_id]) == country_idx:
        return True
    for tr in state.lease_treaties:
        if int(tr["lessee_country_id"]) == country_idx and int(tr["host_region_id"]) == site_id:
            return True
    return False


def get_country_launch_sites_with_leases(
    state: SimState,
    country_idx: int,
) -> list[tuple[int, str, float, float, bool]]:
    """Return owned Earth launch sites plus active leased equatorial launch sites."""
    sites: list[tuple[int, str, float, float, bool]] = []
    n_r = int(state.region_id.shape[0])
    for r in range(n_r):
        if int(state.region_layer[r]) == LAYER_EARTH and int(state.region_owner_country_id[r]) == country_idx:
            lat_d = float(np.rad2deg(float(state.region_latitude[r])))
            mult = round(compute_latitude_multiplier_deg(lat_d), 4)
            name = state.region_display_names[r] if r < len(state.region_display_names) else state.region_idx_to_code[r]
            sites.append((r, name, lat_d, mult, False))

    for tr in state.lease_treaties:
        if int(tr["lessee_country_id"]) == country_idx:
            rid = int(tr["host_region_id"])
            if 0 <= rid < n_r:
                lat_d = float(tr["latitude_deg"])
                mult = round(compute_latitude_multiplier_deg(lat_d), 4)
                name = f"[조차] {tr['host_region_name']}"
                sites.append((rid, name, lat_d, mult, True))

    return sites


def get_best_launch_site_for_country(state: SimState, country_idx: int) -> tuple[int, str, float, float]:
    """Return the lowest-latitude (lowest multiplier) launch site available via ownership or lease."""
    sites = get_country_launch_sites_with_leases(state, country_idx)
    if not sites:
        return (
            -1,
            state.country_launchpad_names[country_idx] if country_idx < len(state.country_launchpad_names) else "발사장",
            float(state.country_launchpad_lat_deg[country_idx]),
            float(state.country_launchpad_mult[country_idx]),
        )
    best = min(sites, key=lambda x: (x[3], x[0]))
    return best[0], best[1], best[2], best[3]


def advance_leases_week(state: SimState) -> list[dict]:
    """Settle zero-sum weekly lease payments and check turmoil nationalization revocations."""
    if not state.lease_treaties:
        return []

    events: list[dict] = []
    remaining: list[dict] = []
    ordered = sorted(
        state.lease_treaties,
        key=lambda t: (int(t["lessee_country_id"]), int(t["host_region_id"])),
    )

    for tr in ordered:
        lessee = int(tr["lessee_country_id"])
        host = int(tr["host_country_id"])
        rid = int(tr["host_region_id"])
        fee = float(tr["weekly_fee"])
        n_c = int(state.country_id.shape[0])
        if not (0 <= lessee < n_c and 0 <= host < n_c and 0 <= rid < state.region_id.shape[0]):
            continue

        # Nationalization crisis check on high host turmoil (Master Plan §8.1.3)
        if float(state.region_turmoil[rid]) > 0.45:
            events.append({
                "type": "LEASE_NATIONALIZATION",
                "lessee_country_id": lessee,
                "lessee_tag": tr["lessee_tag"],
                "host_country_id": host,
                "host_tag": tr["host_tag"],
                "host_region_id": rid,
                "host_region_name": tr["host_region_name"],
            })
            continue

        # Expiration check
        exp_week = int(tr.get("expires_week", 10**9))
        if int(state.current_week) >= exp_week:
            events.append({
                "type": "LEASE_EXPIRED",
                "lessee_country_id": lessee,
                "host_country_id": host,
                "host_region_id": rid,
                "host_region_name": tr["host_region_name"],
            })
            continue

        # Zero-sum treasury transfer if lessee has cash, otherwise suspend/revoke on default
        paid = min(fee, max(0.0, float(state.country_treasury[lessee])))
        if paid < fee * 0.5:
            events.append({
                "type": "LEASE_DEFAULT",
                "lessee_country_id": lessee,
                "host_region_id": rid,
                "host_region_name": tr["host_region_name"],
            })
            continue

        state.country_treasury[lessee] -= paid
        state.country_treasury[host] += paid
        remaining.append(tr)

    state.lease_treaties = remaining
    return events
