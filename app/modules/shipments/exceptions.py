"""Persistence conflicts exposed without leaking database driver errors."""


class DuplicateTrackingIdError(Exception):
    pass


class ConcurrentShipmentUpdateError(Exception):
    pass
