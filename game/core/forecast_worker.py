"""Entry of the relief forecast pair's second process (ETS-M45-R9-FORECAST-PAIR, default OFF).

A spawned process unpickles its target by importing the target's module first. ``game.economy`` imported first in a
fresh interpreter is a circular import (``game.economy`` -> ``game.core`` -> engine -> ``game.economy``), so the
target lives here: importing ``game.core`` loads the engine and the economy in the game's own order."""
from __future__ import annotations


def worker_main(inq, outq, threads: int = 1) -> None:
    from game.economy import forecast_pair

    forecast_pair._worker_main(inq, outq, threads)
