"""What the engine core raises. Texts are Korean where a player can meet them."""


class KernelError(Exception):
    """Base of every error of the engine core."""


class RegistrationError(KernelError, ValueError):
    """A module, block, step or definition cannot be registered as it is. Raised at start, before any game runs."""


class RecordError(KernelError, ValueError):
    """A module record of a save is damaged, of an unknown module, or of a version that cannot be brought up to date."""


class WriteDenied(KernelError):
    """A module step changed something that its module did not declare."""


class UnsupportedValue(KernelError, TypeError):
    """A job was given, or returned, something that cannot be kept apart from what other jobs see (game.kernel.jobs)."""


class Refused(KernelError):
    """An order is refused with a reason code; nothing has changed."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = str(code)
