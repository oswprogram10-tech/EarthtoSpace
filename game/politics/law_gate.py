"""ETS-M5C-APPROVED-ERA-COMMAND-GATE-R1: one answer to "may this country start this law here?" for every path.

The screen's list, the AI, the StartLawCommand path, the weekly enactment step and loading a save all ask this module,
so hiding an option on the screen is never the only thing that stops it (design v4.4 8.3.10: every StartLawCommand path
checks proposal authority, unlock, compatibility and implementation status; no immediate-overwrite bypass).

Only conditions the approved design states and the game can measure today are checked:

- Subject (v4.4 8.3.5 "대상 없는 D07 등은 기본 숨김, 미래 미리보기 선택, AI 후보 제외"; D07 contract "적합 천체·기술·실제
  프로젝트 필요"). A law that sets the terraforming policy (D07) needs a celestial body other than Earth in the world.
  Today the only such law is the legacy composite ``law.env_terraforming`` (D06 value 1 + D07 value 2). 1836 has no
  body but Earth, so it is refused there; 1957 and 2035 have Mars and the Moon, so nothing changes there.

Not checked here, on purpose (HOLD, see docs/m5c_approved_era_command_gate_r1_report.md):

- Era: 8.3.5 says the era is a guide to plausibility, not a blanket year lock.
- Technology: 8.3.11 leaves each law's exact technology id to staged implementation; no id is approved for D07.
- Which body is "suitable", the real terraforming project, and whose jurisdiction it needs: not defined in data or code.

A law already in force stays in force (8.3.5: losing an unlock does not repeal a law). Pure: reads the state only.
"""

from __future__ import annotations

from game.core.constants import LAYER_EARTH

NO_SUBJECT = "LAW_NO_SUBJECT"
# What the player reads (status bar, load note): plain Korean, no design or code references.
REASON_KO = {NO_SUBJECT: "이 세계에는 지구 밖 천체가 없어 테라포밍 법을 제정할 수 없습니다"}
# Where the rule comes from: diagnostics, reports and tests only, never shown in the game.
BASIS = {NO_SUBJECT: "기획서 v4.4 8.3.5, 8.3.4 D07"}
D07_ID = "D07"


def _slots_written(law_id: str) -> frozenset[int]:
    """Every law slot ``law_id`` writes when enacted: its own slot and, for a legacy composite, the categories it
    splits into. Unknown ids write nothing (the enactment path refuses them on its own)."""
    from game.politics.laws import LAW_ID_ALIASES, LAW_OPTION_BY_ID
    from game.politics.registry import registry

    canonical = LAW_ID_ALIASES.get(law_id, law_id)
    reg = registry()
    slots: set[int] = set()
    legacy = LAW_OPTION_BY_ID.get(canonical)
    if legacy is not None:
        slots.add(int(legacy.group_idx))
    try:
        slots.add(int(reg.option(canonical).slot))
    except KeyError:
        pass
    for comp in reg.composites:
        if comp.id == canonical:
            slots.update(int(o.slot) for o in comp.maps_to)
    return frozenset(slots)


def has_subject(state) -> bool:
    """A celestial body other than Earth is part of this world (any region off the Earth layer). ``state`` is the
    SimState or a StateSnapshot (the snapshot calls the column ``region_layers``)."""
    layers = state.region_layer if hasattr(state, "region_layer") else state.region_layers
    return bool((layers != LAYER_EARTH).any())


def start_block(state, country_idx: int, law_id: str) -> str | None:
    """None when the law may be started (or keep being enacted) in this country now; else the rejection code."""
    from game.politics.registry import registry

    d07 = int(registry().category(D07_ID).slot)
    if d07 in _slots_written(str(law_id)) and not has_subject(state):
        return NO_SUBJECT
    return None


def offered(state, country_idx: int, law_id: str, in_force: bool) -> bool:
    """The screen offers a law that may be started; the one in force is always listed (it is not repealed)."""
    return in_force or start_block(state, country_idx, law_id) is None


def stop_blocked_enactments(state) -> list[tuple[int, str, str, float]]:
    """Loading a save: stop a law still being enacted that this world could not start (an older build let the command
    through). Only that enactment ends, through the same reset that follows an enactment; laws in force and everything
    else are kept, nothing is charged or refunded and its progress is not carried anywhere. Returns
    (country, law id, code, progress it had) for each one stopped, in country order."""
    from game.politics.laws import LAW_OPTION_LIST, end_law_enactment

    out = []
    for c in range(int(state.country_id.shape[0])):
        k = int(state.country_enacting_law_option[c])
        if not 0 <= k < len(LAW_OPTION_LIST):
            continue
        code = start_block(state, c, LAW_OPTION_LIST[k].option_id)
        if code is None:
            continue
        progress = float(state.country_law_progress[c])
        end_law_enactment(state, c)
        out.append((c, LAW_OPTION_LIST[k].option_id, code, progress))
    return out


def law_name(law_id: str) -> str:
    from game.politics.laws import resolve_law_option

    opt = resolve_law_option(str(law_id))
    return opt.name if opt is not None else str(law_id)


def reason_text(code: str) -> str:
    """Korean text the player reads for a rejection code of this module (the code itself if it is not one)."""
    return REASON_KO.get(str(code), str(code))


def stop_notice(state, country_idx: int, law_id: str, code: str, progress: float) -> str:
    names = getattr(state, "country_display_names", None) or []
    who = names[country_idx] if 0 <= country_idx < len(names) else "한 나라"
    return (f"{who}: 제정 중이던 '{law_name(law_id)}' 법안(진행 {progress:.1f}%)을 중단했습니다 — {reason_text(code)}. "
            "이미 시행 중인 법과 나머지 게임 상태는 그대로입니다")


def offered_groups(state, country_idx: int, groups) -> tuple:
    """The law groups for the screen with every option this country may not start left out (the one in force kept)."""
    from dataclasses import replace

    out = []
    for grp in groups:
        cur = int(state.country_laws[country_idx, grp.group_idx])
        opts = tuple(o for o in grp.options if offered(state, country_idx, o.option_id, int(o.value) == cur))
        out.append(grp if len(opts) == len(grp.options) else replace(grp, options=opts))
    return tuple(out)
