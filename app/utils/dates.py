from datetime import datetime, timezone
from typing import Optional


def utc(value: Optional[datetime]) -> Optional[str]:
    """ISO 8601 in UTC (+00:00), whatever the database server's time zone is."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()
