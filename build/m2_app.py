"""M2 Windows entry point launching CountrySelectDialog + MainWindow (2035 Playable)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

from build.numba_cache import configure_numba_cache, warmup_numba_kernels
from game.ui.country_select import CountrySelectDialog
from game.ui.main_window import MainWindow
from game.ui.theme import AEROSPACE_TELEMETRY_QSS


def resolve_data_path(rel_path: str) -> Path:
    """Resolve bundled scenario path across source tree, Nuitka, and PyInstaller."""
    candidates = [
        Path(rel_path),
        Path(__file__).resolve().parent.parent / rel_path,
        Path(sys.executable).resolve().parent / rel_path,
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / rel_path)
    for cand in candidates:
        if cand.exists():
            return cand
    return Path(rel_path)


def launch_m2_app() -> int:
    """Configure OpenGL 3.3 Core, Numba cache, and launch the M2 playable application."""
    configure_numba_cache()
    scenario = resolve_data_path("data/scenario_2035.json")
    warmup_numba_kernels("data/m1_scenario.json" if resolve_data_path("data/m1_scenario.json").exists() else str(scenario))

    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)

    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(AEROSPACE_TELEMETRY_QSS)

    dlg = CountrySelectDialog(scenario_path=scenario)
    if dlg.exec() != CountrySelectDialog.DialogCode.Accepted:
        return 0

    win = MainWindow(
        scenario_path=dlg.selected_scenario_path,
        player_country_id=dlg.selected_country_id,
        start_worker=True,
        enable_m3=dlg.enable_m3,
    )
    win.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(launch_m2_app())
