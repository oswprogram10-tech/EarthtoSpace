"""Engine 1.0 foundation (M5-D, Stable 1.0 graphics base). Display only, default OFF.

Switch: EARTHTOSPACE_ENGINE1
  unset / "0" / "off"   nothing is installed (build/m2_app.py does not import this package)
  "1" / "on"            an "엔진 1.0 탐색(시험)" menu action opens one explore page in the main window's view stack:
                        solar system -> Earth -> Moon -> Shackleton detail (and back), Saturn rings, Tongyeong coast

The package draws on top of the existing renderers and reuses their assets; it never replaces them. Every
asset or level it cannot draw falls back to the existing view. Core modules (coords, camera, lighting, lod,
scene, nav, render) know no body, site or game rule: all of that comes in through an adapter
(game/engine1/adapters/earthtospace.py). It never sends a Command and never writes the simulation, a save or
a setting.
"""

from __future__ import annotations

import os

ENV = "EARTHTOSPACE_ENGINE1"


def enabled(environ=None) -> bool:
    v = (os.environ if environ is None else environ).get(ENV, "").strip().lower()
    return v in ("1", "on", "true", "yes")


def install(win, force: bool = False):
    """Attach the explore entry to a MainWindow. Returns the controller, or None when the switch is off or the
    window lacks what the page needs (the game then runs exactly as before)."""
    if not (force or enabled()):
        return None
    existing = getattr(win, "engine1", None)
    if existing is not None:
        return existing
    from .controller import Engine1Controller

    try:
        ctl = Engine1Controller(win)
    except Exception as exc:  # noqa: BLE001 - a broken optional view must never stop the game
        status = getattr(win, "_lbl_status", None)
        if status is not None:
            status.setText(f"엔진 1.0 탐색을 켤 수 없습니다 · {type(exc).__name__}: {exc}")
        return None
    win.engine1 = ctl
    return ctl
