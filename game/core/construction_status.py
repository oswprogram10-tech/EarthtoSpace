"""What the screen says about one building's waiting expansion orders. Display only: reads the queue, changes nothing."""

from __future__ import annotations

from game.core.constants import GOOD_DISPLAY_NAMES

_STALL_TEXT = {"PAUSED": "건설 일시 중지", "INSUFFICIENT_ESCROW": "공사비 부족", "NO_MATERIALS": "자재 부족",
               "WAITING_CAPACITY": "앞선 공사가 건설 능력을 모두 쓰는 중"}


def projects_waiting_for_capacity(queue: list[dict], country_id: int, capacity: float, paused: bool,
                                  for_sale) -> set[int]:
    """Queue ids of one country's projects that a save of an older version records as short of a good that is in fact
    for sale (``for_sale(region, good code)``): the older engine let earlier projects reserve all the capacity and
    wrote down a missing material for the rest. The present engine records WAITING_CAPACITY itself, from the first
    week played on."""
    left, waiting = float(capacity), set()
    mine = [q for q in queue if int(q["country_id"]) == country_id]
    for q in sorted(mine, key=lambda x: (int(x.get("priority_slot", 1)), int(x.get("queue_id", 0)))):
        if paused and int(q.get("priority_slot", 1)) > 0:
            continue
        need = max(0.0, float(q["required_points"]) - float(q["points_done"]))
        why = str(q.get("stalled_reason", ""))
        if need > 1e-6 and left <= 0.0 and why.startswith("MISSING_") and for_sale(int(q["region_id"]), why[8:]):
            waiting.add(int(q.get("queue_id", 0)))
        left = max(0.0, left - need)
    return waiting


def construction_note(projects: list[dict], waiting: set[int] = frozenset()) -> str:
    """One line per waiting order of a building: its progress and why it stands still ("" = no order)."""
    lines = []
    for q in projects:
        why = str(q.get("stalled_reason", ""))
        if int(q.get("queue_id", -1)) in waiting:
            why = "WAITING_CAPACITY"
        elif why.startswith("MISSING_"):
            code = why[len("MISSING_"):]
            why = f"'{GOOD_DISPLAY_NAMES.get(code, code)}' 재화 부족"
        why = _STALL_TEXT.get(why, why)
        pct = 100.0 * float(q["points_done"]) / max(1e-9, float(q["required_points"]))
        lines.append(f"증설 공사 {min(100.0, pct):.0f}%" + (f" — 멈춤: {why}" if why else ""))
    return "\n".join(lines)
