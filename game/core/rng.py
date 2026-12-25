"""The random numbers of the game: SplitMix64, kept in the engine core (``game.kernel.rng``) under the name used here."""

from game.kernel.rng import rng_float64, splitmix64_next

__all__ = ["rng_float64", "splitmix64_next"]
