"""What the screen says about one building's waiting expansion orders. Display only: reads the queue, changes nothing."""

from __future__ import annotations

from game.core.constants import GOOD_DISPLAY_NAMES

_STALL_TEXT = {"PAUSED": "건설 일시 중지", "INSUFFICIENT_ESCROW": "공사비 부족", "NO_MATERIALS": "자재 부족"}


def projects_waiting_for_capacity(queue: list[dict], country_id: int, capacity: float, paused: bool) -> set[int]:
    """Queue ids of one country's projects that earlier ones leave no construction capacity (the engine hands it out
    in this order). They buy nothing yet, and the engine still records a missing material for them."""
    left, waiting = float(capacity), set()
    mine = [q for q in queue if int(q["country_id"]) == country_id]
    for q in sorted(mine, key=lambda x: (int(x.get("priority_slot", 1)), int(x.get("queue_id", 0)))):
        if paused and int(q.get("priority_slot", 1)) > 0:
            continue
        need = max(0.0, float(q["required_points"]) - float(q["points_done"]))
        if need > 1e-6 and left <= 0.0:
            waiting.add(int(q.get("queue_id", 0)))
        left = max(0.0, left - need)
    return waiting


def construction_note(projects: list[dict], waiting: set[int] = frozenset()) -> str:
    """One line per waiting order of a building: its progress and why it stands still ("" = no order)."""
    lines = []
    for q in projects:
        why = str(q.get("stalled_reason", ""))
        if int(q.get("queue_id", -1)) in waiting:
            why = "앞선 공사가 건설 능력을 모두 쓰는 중"
        elif why.startswith("MISSING_"):
            code = why[len("MISSING_"):]
            why = f"'{GOOD_DISPLAY_NAMES.get(code, code)}' 재화 부족"
        why = _STALL_TEXT.get(why, why)
        pct = 100.0 * float(q["points_done"]) / max(1e-9, float(q["required_points"]))
        lines.append(f"증설 공사 {min(100.0, pct):.0f}%" + (f" — 멈춤: {why}" if why else ""))
    return "\n".join(lines)
