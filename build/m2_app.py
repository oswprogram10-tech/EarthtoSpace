"""M2 Windows entry point launching CountrySelectDialog + MainWindow (2035 Playable)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

from build.numba_cache import (
    CacheDirError,
    MissingResourceError,
    apply_forecast_pair_thread_budget,
    configure_numba_cache,
    resolve_resource,
    warmup_numba_kernels,
)

apply_forecast_pair_thread_budget()  # ETS-M45-R9-FORECAST-PAIR: only when requested; before Numba loads below
# Numba reads its cache folder once, when it is first imported, and the game modules below import it. A packaged build (or the
# installer self-test) must therefore choose the folder here, before those imports; otherwise Numba writes next to the program
# files. A source run keeps configuring it in launch_m2_app() as before.
# Acceptance R4: a packaged self-test checks the package layout (one canonical STAGE_MANIFEST.json next to the EXE) FIRST. A
# refused layout writes its report and exits here: no Numba cache folder is chosen, no game module (and so no Numba kernel) is
# imported, nothing is written to the working folder or to the player's data. A normal start is not affected.
if getattr(sys, "frozen", False) and os.environ.get("EARTHTOSPACE_SELFTEST"):
    from build.installer_selftest import early_layout_refusal

    _LAYOUT_REFUSAL = early_layout_refusal()
    if _LAYOUT_REFUSAL is not None:
        raise SystemExit(_LAYOUT_REFUSAL)
_CACHE_ERROR: CacheDirError | None = None
if getattr(sys, "frozen", False) or os.environ.get("EARTHTOSPACE_SELFTEST"):
    try:
        configure_numba_cache()
    except CacheDirError as _exc:  # reported by main(); an explicit NUMBA_CACHE_DIR is never silently replaced
        _CACHE_ERROR = _exc
from game.content.scenarios import DEFAULT_FILE  # noqa: E402
from game.ui.country_select import CountrySelectDialog  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402
from game.ui.theme import AEROSPACE_TELEMETRY_QSS  # noqa: E402
from game.ui.window_fit import fit_to_screen  # noqa: E402


def resolve_data_path(rel_path: str | Path) -> Path:
    """Resolve a bundled data file for source, PyInstaller and Nuitka runs; never via the working directory.

    Raises MissingResourceError (a FileNotFoundError) naming every searched path when the file is absent.
    """
    return resolve_resource(rel_path)


def launch_m2_app() -> int:
    """Configure OpenGL 3.3 Core, Numba cache, and launch the M2 playable application."""
    configure_numba_cache()
    scenario = resolve_data_path(DEFAULT_FILE)
    warmup_numba_kernels(resolve_data_path("data/m1_scenario.json"))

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
        start_variant=getattr(dlg, "selected_start_variant", ""),
    )
    # Optional, body-local terrain package. No source or data imports when absent.
    if (Path(__file__).resolve().parents[1] / "assets/maps/surfaces.json").is_file():
        from game.surface_hub import install
        install(win)
    # M5-D giant planet observation (display only): a separate graphics option, default OFF. Unset means the
    # package is never imported; "1" = GPU view, "low" = low-spec CPU view (game.giants_view.mode).
    if os.environ.get("EARTHTOSPACE_GIANTS_VIEW"):
        from game.giants_view import install as install_giants
        install_giants(win)
    # M5-D engine 1.0 foundation (display only, default OFF): unset means the package is never imported;
    # "1" adds the "엔진 1.0 탐색(시험)" menu entry (F9). See game/engine1/__init__.py.
    if os.environ.get("EARTHTOSPACE_ENGINE1"):
        from game.engine1 import install as install_engine1
        install_engine1(win)
    # ETS-ENDGAME-UI-RAW-R1 2100 settlement preview (raw values only, display only, default OFF): unset means the
    # package is never imported; "1" adds the "2100 결산 미리보기(시험)" menu entry. See endgame/ui.py.
    if os.environ.get("EARTHTOSPACE_ENDGAME_PREVIEW"):
        from endgame.ui import install as install_endgame_preview
        install_endgame_preview(win)
    # ETS-M5C-ENDGAME-2100-A 2100 settlement (default OFF): the same switch makes the game keep the record when it starts
    # (game.core.engine); unset means the package is never imported. See endgame/settlement.py.
    if os.environ.get("EARTHTOSPACE_ENDGAME_SETTLEMENT"):
        from endgame.settlement_ui import install as install_endgame_settlement
        install_endgame_settlement(win)
    fit_to_screen(win)  # 1460x900 does not fit 1920x1080 at 125% scaling
    win.show()
    return int(app.exec())


def _report_missing_resource(exc: MissingResourceError) -> None:
    """Print the missing-file error and, in the windowed build, show it in a dialog instead of exiting silently."""
    msg = f"SOLARIS M2 could not start: a required data file is missing.\n\n{exc}"
    if sys.stderr is not None:
        print(msg, file=sys.stderr)
    if os.environ.get("SOLARIS_NO_ERROR_DIALOG") == "1":  # unattended packaging checks
        return
    try:
        from PySide6.QtWidgets import QMessageBox

        _app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.critical(None, "SOLARIS M2 - missing data file", msg)
    except Exception:  # noqa: BLE001 - the dialog is best effort; the exit code still reports failure
        pass


def _report_cache_error(exc: CacheDirError) -> None:
    msg = f"EarthtoSpace could not start: {exc}\nSet NUMBA_CACHE_DIR to a writable folder or unset it to use the default."
    if sys.stderr is not None:
        print(msg, file=sys.stderr)
    out = os.environ.get("EARTHTOSPACE_SELFTEST_OUT")
    if os.environ.get("EARTHTOSPACE_SELFTEST") and out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text('{"selftest": "ets-installer-selftest/2", "passed": false, "exit_code": 2, "checks": [{"name": "numba cache folder is usable", "ok": false, "detail": "%s"}]}' % str(exc).replace('"', "'"), encoding="utf-8")


def main() -> int:
    if _CACHE_ERROR is not None:
        _report_cache_error(_CACHE_ERROR)
        return 2
    if os.environ.get("EARTHTOSPACE_SELFTEST"):  # headless packaging check for the installer probe; unset in normal play
        from build.installer_selftest import run_selftest

        return run_selftest()
    try:
        return launch_m2_app()
    except MissingResourceError as exc:
        _report_missing_resource(exc)
        return 2


if __name__ == "__main__":
    # A packaged build starts the relief forecast pair's second process (ETS-M45-R9-FORECAST-PAIR, default OFF) by
    # running this executable again; freeze_support() makes that copy run the worker instead of the game.
    import multiprocessing

    multiprocessing.freeze_support()
    from game.economy import forecast_pair

    forecast_pair.FROZEN_READY = True
    raise SystemExit(main())
