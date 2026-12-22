"""Display-only names of regions (ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R2).

A scenario file may write a start-state label into a base's name ("... (미탐사)"). The label is true only until the region is
explored. ``display_name`` drops it for the screen once the region's saved exploration flag is on; it never edits the scenario or
``SimState.region_display_names`` (a rename, a save and the hash see the original), and it changes nothing about who may see the
region: a region another country has not explored is unexplored by definition, so it keeps its label, and the rule that
hides such a site from other countries is neither read nor touched here."""

from __future__ import annotations

UNEXPLORED_TAG = " (미탐사)"


def display_name(name: str, explored: bool) -> str:
    """``name`` without the start-state "(미탐사)" label when the region is explored; otherwise unchanged."""
    name = str(name)
    return name[: -len(UNEXPLORED_TAG)] if explored and name.endswith(UNEXPLORED_TAG) else name


def region_display_name(state, r: int) -> str:
    names = getattr(state, "region_display_names", None)
    if isinstance(names, list) and 0 <= r < len(names) and names[r]:
        return display_name(str(names[r]), int(state.region_explored[r]) != 0)
    return str(state.region_idx_to_code[r])
