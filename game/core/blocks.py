"""The state blocks a game can carry (ETS-20-E01).

``SimState`` keeps the data of an optional setting in one dict field; the rules of that dict (hash, save, checks) belong to the
module that owns it, above this layer. Which modules those are is written in one place, ``game.content.blocks``. This function is
the only way from the data model up to it, so the data model names no module of the game.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from game.kernel.blocks import BlockSet


def state_blocks() -> "BlockSet":
    from game.content.blocks import BLOCKS

    return BLOCKS
