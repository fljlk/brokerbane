"""A problem the person can fix, shown as a plain message (the engine's own `Oops` is mapped to it too)."""


class Problem(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class VaultLocked(Problem):
    """A secret was needed while the vault is locked. Work that needs one waits until someone unlocks it."""

    def __init__(self, message: str = 'The vault is locked. Enter your password to unlock it.'):
        super().__init__(message, status=423)
