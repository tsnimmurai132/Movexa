"""Persistence conflicts exposed without database or HTTP dependencies."""


class DuplicateEmailError(Exception):
    """A user write conflicts with an existing email address."""


class ConcurrentUserUpdateError(Exception):
    """A user changed or disappeared while a write was in progress."""
