"""RFC 3339 timestamps (date-time production of RFC 3339 section 5.6)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

_RFC3339 = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(\.\d{1,9})?([Zz]|[+-]\d{2}:\d{2})\Z"
)


def parse_rfc3339(value: object) -> datetime | None:
    """Return an aware datetime, or None when `value` is not a valid RFC 3339 date-time.

    A leap second (second == 60) is accepted, as RFC 3339 allows, and is ordered as :59.999999.
    Fractions beyond microseconds are truncated for ordering only.
    """
    if not isinstance(value, str):
        return None
    m = _RFC3339.match(value)
    if not m:
        return None
    year, month, day, hour, minute, second = (int(m.group(i)) for i in range(1, 7))
    frac = m.group(7)
    off = m.group(8)
    if hour > 23 or minute > 59 or second > 60:
        return None
    if off in ("Z", "z"):
        tz = timezone.utc
    else:
        oh, om = int(off[1:3]), int(off[4:6])
        if oh > 23 or om > 59:
            return None
        delta = timedelta(hours=oh, minutes=om)
        tz = timezone(delta if off[0] == "+" else -delta)
    micro = int((frac[1:] + "000000")[:6]) if frac else 0
    leap = second == 60
    try:
        dt = datetime(year, month, day, hour, minute, 59 if leap else second,
                      999999 if leap else micro, tzinfo=tz)
    except ValueError:
        return None
    return dt


def is_utc(value: str) -> bool:
    return isinstance(value, str) and (value.endswith(("Z", "z")) or value.endswith("+00:00"))


def utc_now() -> str:
    """Current time as an RFC 3339 UTC string with microseconds, ending in Z."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
