"""Response scalar types with consistent database-independent JSON output."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, PlainSerializer


def _as_utc(value: datetime) -> datetime:
    # SQLite returns naive datetimes for UTC values stored by the application.
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


UTCDateTime = Annotated[datetime, AfterValidator(_as_utc)]
Money = Annotated[
    Decimal,
    PlainSerializer(
        lambda value: format(value, ".2f"), return_type=str, when_used="json"
    ),
]
Weight = Annotated[
    Decimal,
    PlainSerializer(
        lambda value: format(value, ".3f"), return_type=str, when_used="json"
    ),
]
