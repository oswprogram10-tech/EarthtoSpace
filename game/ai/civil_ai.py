"""ETS-M44-CIVIL-TRANSITION: how an AI government answers its own political movements (isolated test setting;
nothing runs when OFF).

The AI reads only the snapshot's ``CivilView``. Whether an answer is allowed is never decided here: the view carries
the codes of ``game.politics.civil_transition.response_block``, the rule the engine applies the command with and the
UI shows. The AI's own preference on top of an allowed answer (TODO(balance), a placeholder, not an adopted model):

1. AMENDMENT of every unresolved clause when it is allowed and the projected vote under the constitution in force
   (the same interest-group proxy and test rule the vote will use) would pass;
2. otherwise a temporary AGREEMENT when it is allowed (not a HARD existence demand, budget and staff available);
3. otherwise MAINTAIN.

It answers only when its movement is awaiting an answer (once per round), in movement-id order, so no country
acts because of its row number. It never answers another country's movement.
"""

from __future__ import annotations

from game.core.commands import PRIORITY_L3, Command, RespondMovementCommand


def evaluate_civil_responses(snapshot, cid: int) -> list[Command]:
    view = getattr(snapshot, "civil", None)
    if view is None:
        return []
    out: list[Command] = []
    for m in sorted(view.movements, key=lambda r: int(r["id"])):
        if int(m["country"]) != cid:
            continue
        mid = int(m["id"])
        proj = view.projected.get(mid)
        if view.codes.get((mid, "AMENDMENT")) == "OK" and proj is not None and proj["outcome"] == "APPROVED":
            resp = "AMENDMENT"
        elif view.codes.get((mid, "AGREEMENT")) == "OK":
            resp = "AGREEMENT"
        elif view.codes.get((mid, "MAINTAIN")) == "OK":
            resp = "MAINTAIN"
        else:
            continue
        out.append(RespondMovementCommand(country_id=cid, movement_id=mid, response=resp, priority=PRIORITY_L3))
        break  # one answer per week: a submitted amendment blocks the country's other amendments anyway
    return out
