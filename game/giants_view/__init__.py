"""M5-D giant planet observation view (Jupiter, Saturn, Uranus, Neptune). Display only, default OFF.

Switch: EARTHTOSPACE_GIANTS_VIEW
  unset / "0" / "off"  nothing is installed (build/m2_app.py does not even import this package)
  "1" / "on" / "gpu"   GPU (ModernGL) observation view
  "low"                low-spec view: the same picture computed with NumPy on the CPU at a small size

What it adds to a running game (and nothing else):
  * on the existing solar view, four dashed schematic marks drawn by a transparent overlay widget
    (no node disc, no owner colour, no facility markers, no logistics line);
  * a click on one of them opens a separate observation page in the window's view stack;
    "태양계로 돌아가기" / Esc goes back to the solar view as it was.

It reads only the window's render frame (week number) and the viewport's zoom/pan. It never sends a
Command, never writes the simulation, a save or a setting, and has no picking id, province, landing site,
city, building or orbital settlement rule. The bodies are a self-made procedural candidate, not the
original four-planet concept textures (see giants_spec.json "provenance").
"""

from __future__ import annotations

import os

ENV = "EARTHTOSPACE_GIANTS_VIEW"
BODY_KEYS = ("jupiter", "saturn", "uranus", "neptune")


def mode(environ=None) -> str:
    """"off", "gpu" or "low" from the switch (unknown values count as off)."""
    v = (os.environ if environ is None else environ).get(ENV, "").strip().lower()
    if v in ("1", "on", "gpu", "true", "yes"):
        return "gpu"
    if v == "low":
        return "low"
    return "off"


def enabled(environ=None) -> bool:
    return mode(environ) != "off"


def install(win, force_mode: str | None = None):
    """Attach the overlay and the observation entry to a MainWindow. Returns the controller, or None when
    the switch is off or the window lacks what the view needs (the game then runs exactly as before)."""
    m = force_mode or mode()
    if m == "off":
        return None
    existing = getattr(win, "giants_view", None)
    if existing is not None:
        return existing
    from .controller import GiantsController

    try:
        ctl = GiantsController(win, m)
    except Exception as exc:  # noqa: BLE001 - a broken optional view must never stop the game
        status = getattr(win, "_lbl_status", None)
        if status is not None:
            status.setText(f"거대행성 관측을 켤 수 없습니다 · {type(exc).__name__}: {exc}")
        return None
    win.giants_view = ctl
    return ctl
