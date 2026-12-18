"""ETS-M44-A: how an AI country answers peacetime treaties (isolated test setting; nothing runs when OFF).

The AI reads only the snapshot's ``TreatyView``. Whether an action is allowed is never decided here: the view carries
the codes of ``game.diplomacy.treaties.action_block``, the same rule the engine applies the command with and the UI
shows. This module only adds the AI's own preference on top of an allowed action:

* sign or decline a proposal addressed to it: sign when the export duty the trade law put on its imports from the
  proposer is at least the duty it put on its exports to the proposer, both from last week's measured record (the
  cargo that actually departed in the settlement; planned route volumes are never read); otherwise decline.
  TODO(balance): a placeholder preference, not an adopted diplomacy model.
* no measured week yet (only right after loading a save written before the record existed): explicit shortfall,
  the AI neither signs nor declines that week and answers once a week has been measured.
* ratify a treaty it has signed (a signed treaty it did not want would have been declined).

The AI never proposes, withdraws or terminates in this pilot (limitation recorded in the report).

ETS-M44 ideology diplomacy (``view.ideology``, only when the political experiment runs with this pilot): the
sign/decline decision is the decision of the preference record ``game.diplomacy.ideology_diplomacy`` built for this
country and treaty (or union), the very record the treaty tab shows the player. With the ideology term unmeasured
the record decides exactly as the measured preference above; a record without a decision (unmeasured) means no
answer that week. Without ``view.ideology`` (the treaty pilot alone) the code below is unchanged.

ETS-M44 peace agreements (civil implementation): the AI has no adopted preference, so it never answers, ratifies,
proposes or withdraws one (a peace agreement with an AI party stays where it is; limitation in the report).

ETS-M44 multilateral customs union (``view.customs``, codes of ``customs_union.action_block``): an invited AI signs
when, summed over the other members still in the union, the export duty the trade law put on its measured imports
from them is at least the duty on its measured exports to them (same measured record, same placeholder preference,
TODO(balance)); otherwise it declines. Unmeasured: no answer that week. It ratifies a union it signed. It never
proposes, withdraws or gives notice.
"""

from __future__ import annotations

from game.core.commands import PRIORITY_L3, Command, CustomsUnionActionCommand, TreatyActionCommand
from game.diplomacy.treaties import CLAUSE_EXPORT_DUTY_WAIVER

_CU_OTHERS = ("INVITED", "SIGNED", "RATIFIED", "IN_FORCE")


def evaluate_treaty_responses(snapshot, cid: int) -> list[Command]:
    view = getattr(snapshot, "treaty", None)
    if view is None:
        return []
    out: list[Command] = []
    for row in view.treaties:
        if cid not in row.party_ids or CLAUSE_EXPORT_DUTY_WAIVER not in row.clause_ids:
            continue
        tid = int(row.treaty_id)
        if view.code(cid, tid, "sign") == "OK":
            iv = getattr(view, "ideology", None)
            if iv is not None:
                rec = iv.treaty(cid, tid)
                if rec is None or rec.decision is None:
                    continue  # unmeasured: no decision on a guess (the record says why)
                want = rec.decision == "sign"
                if want or view.code(cid, tid, "decline") == "OK":
                    out.append(TreatyActionCommand(country_id=cid, treaty_id=tid, action=rec.decision,
                                                   priority=PRIORITY_L3))
                continue
            other = row.party_ids[0] if row.party_ids[1] == cid else row.party_ids[1]
            pays = view.law_duty(other, cid)      # duty on its actual imports from the other, last measured week
            collects = view.law_duty(cid, other)  # duty on its actual exports to the other, last measured week
            if pays is None or collects is None:
                continue  # not measured: no decision on a guess
            want = pays >= collects
            if want or view.code(cid, tid, "decline") == "OK":
                out.append(TreatyActionCommand(country_id=cid, treaty_id=tid, action="sign" if want else "decline",
                                               priority=PRIORITY_L3))
        elif view.code(cid, tid, "ratify") == "OK":
            out.append(TreatyActionCommand(country_id=cid, treaty_id=tid, action="ratify", priority=PRIORITY_L3))
    out.extend(_customs_responses(view, cid))
    return out


def _customs_responses(view, cid: int) -> list[Command]:
    cv = getattr(view, "customs", None)
    if cv is None:
        return []
    out: list[Command] = []
    for u in cv.unions:
        uid = int(u.union_id)
        if cv.code(cid, uid, "cu_sign") == "OK":
            iv = getattr(view, "ideology", None)
            if iv is not None:
                rec = iv.union(cid, uid)
                if rec is None or rec.decision is None:
                    continue  # unmeasured or no other member: no decision (the record says why)
                want = rec.decision == "sign"
                if want or cv.code(cid, uid, "cu_decline") == "OK":
                    out.append(CustomsUnionActionCommand(country_id=cid, union_id=uid,
                                                         action="cu_sign" if want else "cu_decline",
                                                         priority=PRIORITY_L3))
                continue
            others = [m.country_row for m in u.members if m.country_row not in (cid, -1) and m.status in _CU_OTHERS]
            pays = collects = 0.0
            measured = True
            for q in others:
                a, b = view.law_duty(q, cid), view.law_duty(cid, q)
                if a is None or b is None:
                    measured = False
                    break
                pays += a
                collects += b
            if not measured or not others:
                continue  # not measured: no decision on a guess
            want = pays >= collects
            if want or cv.code(cid, uid, "cu_decline") == "OK":
                out.append(CustomsUnionActionCommand(country_id=cid, union_id=uid,
                                                     action="cu_sign" if want else "cu_decline",
                                                     priority=PRIORITY_L3))
        elif cv.code(cid, uid, "cu_ratify") == "OK":
            out.append(CustomsUnionActionCommand(country_id=cid, union_id=uid, action="cu_ratify",
                                                 priority=PRIORITY_L3))
    return out
