"""Errors every layer may raise. Kept apart from ``persistence`` so a rule module can refuse a save without importing the host."""


class SaveLoadError(Exception):
    """A save file that cannot be loaded; str(exc) is a Korean reason for the player."""
