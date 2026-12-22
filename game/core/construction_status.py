"""What the screen says about one building's waiting expansion orders. Display only: reads the queue, changes nothing."""

from __future__ import annotations

from game.core.constants import GOOD_DISPLAY_NAMES

WAITING_TEXT = "앞선 공사에 건설 능력이 먼저 배정됨"
_STALL_TEXT = {"PAUSED": "건설 일시 중지", "INSUFFICIENT_ESCROW": "공사비 부족", "NO_MATERIALS": "자재 부족",
               "WAITING_CAPACITY": WAITING_TEXT}  # also recorded by the 1836 candidates


def _stall_text(why: str) -> str:
    if why.startswith("MISSING_"):
        code = why[len("MISSING_"):]
        return f"'{GOOD_DISPLAY_NAMES.get(code, code)}' 재화 부족"
    return _STALL_TEXT.get(why, why)


def _real_stall(q: dict, for_sale, paused: bool, capacity: float) -> str:
    """Why the project stands still. The queue records "missing" for every general good a project holds none of. When
    that good was sold in its market the same week, a project that had ordered it would hold some (sellers serve every
    buyer in proportion), so it bought nothing for another reason: no deposit money, or no construction capacity.

    A pause is recorded on every project it stops and, once lifted, replaced on each project whose turn comes. Where it
    is still recorded with construction running, that week's capacity was used up by the projects ahead. With no
    capacity at all there is no such turn to wait for: no reason is named."""
    why = str(q.get("stalled_reason", ""))
    if why == "PAUSED" and not paused:
        return "WAITING_CAPACITY" if capacity > 0.0 else ""
    if why.startswith("MISSING_") and for_sale(int(q["region_id"]), why[len("MISSING_"):]):
        return "INSUFFICIENT_ESCROW" if float(q.get("escrow_cash", 0.0)) <= 1e-9 else "WAITING_CAPACITY"
    return why


def construction_stall_texts(queue: list[dict], country_id: int, capacity: float, paused: bool, for_sale) -> dict[int, str]:
    """Queue id -> why it stands still ("" = it does not) for one country's projects.
    ``for_sale(region, good code)``: was this general good sold in the region's market this week.

    Capacity is set aside in queue order for the points each project wishes for, also for one that stands still. The
    text of a waiting project names what those ahead of it stand still for, so that it does not read as if they used
    the capacity up. Not so behind a lifted pause (really used up), nor in a save that records the wait itself (it comes
    from a candidate where stalled projects hold none)."""
    left, texts, stopped = float(capacity), {}, []
    mine = [q for q in queue if int(q["country_id"]) == country_id]
    for q in sorted(mine, key=lambda x: (int(x.get("priority_slot", 1)), int(x.get("queue_id", 0)))):
        recorded = str(q.get("stalled_reason", ""))
        why = _real_stall(q, for_sale, paused, float(capacity))
        text = _stall_text(why)
        if why == "WAITING_CAPACITY" and recorded.startswith("MISSING_") and stopped:
            text += f" (그중 멈춘 공사 {len(stopped)}건: {', '.join(dict.fromkeys(stopped))})"
        texts[int(q.get("queue_id", 0))] = text
        if paused and int(q.get("priority_slot", 1)) > 0:
            continue
        if left > 0.0 and why not in ("", "WAITING_CAPACITY"):
            stopped.append(_stall_text(why))
        left = max(0.0, left - max(0.0, float(q["required_points"]) - float(q["points_done"])))
    return texts


def construction_note(projects: list[dict], texts: dict[int, str]) -> str:
    """One line per waiting order of a building: its progress and why it stands still ("" = no order)."""
    lines = []
    for q in projects:
        why = texts.get(int(q.get("queue_id", 0)), "")
        pct = 100.0 * float(q["points_done"]) / max(1e-9, float(q["required_points"]))
        lines.append(f"증설 공사 {min(100.0, pct):.0f}%" + (f" — 멈춤: {why}" if why else ""))
    return "\n".join(lines)
