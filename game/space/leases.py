"""M3 Equatorial Launch Site Lease Treaties (Master Plan §8.1.3)."""

from __future__ import annotations

import numpy as np

from game.core.constants import LAYER_EARTH
from game.core.state import SimState


def sign_lease_treaty(
    state: SimState,
    lessee_cid: int,
    host_cid: int,
    host_region_id: int,
    weekly_fee: float = 1500.0,
) -> dict | None:
    """Establish an equatorial launchpad lease treaty between lessee and host country."""
    n_c = int(state.country_id.shape[0])
    n_r = int(state.region_id.shape[0])
    if not (0 <= lessee_cid < n_c and 0 <= host_cid < n_c and 0 <= host_region_id < n_r):
        return None
    if lessee_cid == host_cid:
        return None
    if int(state.region_layer[host_region_id]) != LAYER_EARTH:
        return None
    if int(state.region_owner_country_id[host_region_id]) != host_cid:
        return None
    if float(state.region_turmoil[host_region_id]) > 0.45:
        return None

    for tr in state.lease_treaties:
        if int(tr["lessee_country_id"]) == lessee_cid and int(tr["host_region_id"]) == host_region_id:
            return tr

    lat_deg = float(np.rad2deg(float(state.region_latitude[host_region_id])))
    lat_mult = round(1.0 + 0.003 * abs(lat_deg), 3)
    entry = {
        "lessee_country_id": int(lessee_cid),
        "lessee_tag": state.country_idx_to_code[lessee_cid],
        "host_country_id": int(host_cid),
        "host_tag": state.country_idx_to_code[host_cid],
        "host_region_id": int(host_region_id),
        "host_region_name": state.region_display_names[host_region_id],
        "latitude_deg": lat_deg,
        "launch_mult": lat_mult,
        "weekly_fee": max(0.0, float(weekly_fee)),
        "signed_week": int(state.current_week),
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
            mult = round(1.0 + 0.003 * abs(lat_d), 3)
            name = state.region_display_names[r] if r < len(state.region_display_names) else state.region_idx_to_code[r]
            sites.append((r, name, lat_d, mult, False))

    for tr in state.lease_treaties:
        if int(tr["lessee_country_id"]) == country_idx:
            rid = int(tr["host_region_id"])
            if 0 <= rid < n_r:
                lat_d = float(tr["latitude_deg"])
                mult = float(tr["launch_mult"])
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
