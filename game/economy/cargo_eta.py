"""What the cargo table may truthfully say about one shipment in transit (read-only, presentation only).

The stored ``escrow_eta_week`` means "the week the current leg arrives" only while the cargo is moving. A cargo that
reached a hub and waits for the next leg's launch window (``escrow_waiting_window == 1``) keeps the old leg's
arrival week, which is in the past. So the table must not print it as an ETA. Here the two cases are told apart,
using only the rules game.economy.escrow applies at stage 1 of the next weekly tick:

* moving: the current leg ``k/n`` arrives in its stored week. If later legs remain, the final arrival is not known
  yet (each later leg waits for its own window and capacity).
* waiting: the next leg leaves in the first week its phase penalty is below the window threshold *and* the leg has
  room for the whole cargo. The window week follows from the leg's own phase rule
  (game.economy.logistics.compute_next_window_weeks, the same formula and threshold the escrow uses); the room in
  that week is not known in advance, so the departure is "at the earliest", and the arrival is not given.
* a waiting cargo whose leg is closed (no capacity) is lost at the next tick; that is said, not hidden.

``short`` is the same statement cut to what a narrow table cell can show (the leading fact and every "not known");
the full ``text`` goes with it as the cell's tooltip.

Nothing is stored, nothing in the state is changed, and no week is invented: when something is not known the text
says so. ``current_week`` is the week the next tick simulates (the top bar's week).
"""

from __future__ import annotations

from dataclasses import dataclass

from game.core.constants import MAX_ROUTE_HOPS
from game.core.week_label import week_date
from game.economy.logistics import compute_next_window_weeks

MOVING = "moving"
WAITING = "waiting"
BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class CargoEta:
    state: str  # MOVING / WAITING / BLOCKED
    hop: int  # the current leg, 1-based
    hops: int
    leg_arrival_week: int | None  # internal week the current leg arrives (MOVING only)
    window_week: int | None  # internal week the next leg's window is open (WAITING only)
    text: str
    short: str = ""  # the cell text: the leading fact of ``text``, its unknowns kept ("최종 미정", "용량 조건")


def _leg_edge(st, i: int) -> int:
    hop = int(st.escrow_current_hop[i])
    if 0 <= hop < MAX_ROUTE_HOPS and int(st.escrow_path_edges[i, hop]) >= 0:
        return int(st.escrow_path_edges[i, hop])
    return int(st.escrow_edge_id[i])


def _region_name(st, r: int) -> str:
    """The name the route tables give the place (ETS-M5B-EXPLORED-SITE-DISPLAY-R1: the same display-only helper, so an
    explored site loses the scenario's "(미탐사)" label here too; an unexplored one keeps it)."""
    from game.core.display_names import region_display_name

    return region_display_name(st, r) if 0 <= r < len(st.region_display_names) else str(r)


def cargo_eta(st, i: int) -> CargoEta:
    """The truthful status of escrow row ``i`` (which must be in transit)."""
    now, start = int(st.current_week), int(st.start_year)
    hops = max(1, int(st.escrow_path_len[i]))
    hop = min(max(0, int(st.escrow_current_hop[i])), hops - 1) + 1
    leg = f"구간 {hop}/{hops}"
    eid = _leg_edge(st, i)
    n_edges = int(st.edge_capacity_max.shape[0])
    if int(st.escrow_waiting_window[i]) == 1:
        if not 0 <= eid < n_edges or float(st.edge_capacity_max[eid]) <= 0.0:
            return CargoEta(BLOCKED, hop, hops, None, None,
                            f"{leg} 출발 대기 중 경로가 막힘 — 다음 주 처리 때 손실로 정리됨", "경로 막힘 · 다음 주 손실")
        hub = _region_name(st, int(st.edge_from_region[eid]))
        tw = max(1, int(st.edge_transit_weeks[eid]))
        is_open, wait = compute_next_window_weeks(now, int(st.edge_window_offset[eid]), int(st.edge_synodic_weeks[eid]))
        when = now if is_open else now + wait
        head = (f"{hub}에서 {leg} 창 대기 — 창 열림, {week_date(now, start)}부터 출발 가능" if is_open
                else f"{hub}에서 {leg} 창 대기 — 다음 창 {week_date(when, start)}")
        short = "창 대기 · 지금 출발 가능(용량 조건)" if is_open else f"창 대기 · 다음 창 {week_date(when, start)}"
        return CargoEta(WAITING, hop, hops, None, when,
                        f"{head} (그 주 수송 용량이 남아야 출발, 출발하면 {tw}주 걸림 · 도착 주 미정)", short)
    eta = int(st.escrow_eta_week[i])
    if hop < hops and 0 <= eid < n_edges:
        place = f"중계지 {_region_name(st, int(st.edge_to_region[eid]))}"
        tail, short_place, short_tail = " · 다음 구간은 그곳의 창·용량에 따라 출발 (최종 도착 주 미정)", "중계지 ", " · 최종 미정"
    else:
        place, tail, short_place, short_tail = "목적지", "", "", ""
    if eta > now:
        word = f"{week_date(eta, start)} {place} 도착 예정"
        short = f"{week_date(eta, start)} {short_place}도착 예정"
    elif eta == now:
        word = f"이번 주({week_date(eta, start)}) {place} 도착 처리"
        short = f"이번 주 {short_place}도착 처리"
    else:  # not expected: a moving leg is handled in its arrival week
        word = f"{place} 도착 처리 대기 (예정 주 {week_date(eta, start)} 지남)"
        short = f"{short_place}도착 처리 대기"
    return CargoEta(MOVING, hop, hops, eta, None, f"{leg} {word}{tail}", short + short_tail)
