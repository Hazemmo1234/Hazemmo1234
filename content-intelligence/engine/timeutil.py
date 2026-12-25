"""UTC in storage, Cairo on display."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")
UTC = timezone.utc


def now():
    return datetime.now(UTC)


def iso(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utcnow():
    return iso(now())


def parse(s):
    """Parse the formats our sources use. Returns aware UTC datetime, or None if unknown."""
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        return datetime.fromtimestamp(s, UTC)
    s = str(s).strip()
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%d%H%M%S", "%Y%m%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=UTC)
        except ValueError:
            pass
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = parsedate_to_datetime(s)
        except (ValueError, TypeError):
            return None
    return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC)


def cairo(s, fmt="%d %b %Y, %H:%M"):
    d = parse(s)
    return d.astimezone(CAIRO).strftime(fmt) if d else "unknown date"


def cairo_date(s):
    return cairo(s, "%d %b %Y")


def days_ago(n, ref=None):
    return iso((ref or now()) - timedelta(days=n))


def age_days(s, ref=None):
    d = parse(s)
    return None if d is None else ((ref or now()) - d).total_seconds() / 86400
