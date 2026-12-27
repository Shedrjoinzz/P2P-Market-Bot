"""User time-zone preferences: the curated list offered in Settings,
defaults by UI language, and formatting of stored datetimes for a
specific viewer.

Stored datetimes stay in UTC in the database; conversion happens only
when a time is shown to a user (order expiry, check creation time,
and the preview inside the time-zone picker itself).
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.database.model import normalize_lang_code

DEFAULT_TIMEZONE = "UTC"

# Offered in the Settings picker, roughly west to east. The callback
# carries the index into this tuple, never the raw IANA name.
TIMEZONE_OPTIONS = (
    "America/Los_Angeles",
    "America/Denver",
    "America/Chicago",
    "America/Mexico_City",
    "America/New_York",
    "America/Bogota",
    "America/Sao_Paulo",
    "America/Argentina/Buenos_Aires",
    "Atlantic/Reykjavik",
    "Atlantic/Azores",
    "UTC",
    "Europe/London",
    "Europe/Lisbon",
    "Europe/Berlin",
    "Europe/Paris",
    "Europe/Madrid",
    "Europe/Warsaw",
    "Africa/Lagos",
    "Europe/Kyiv",
    "Africa/Cairo",
    "Africa/Johannesburg",
    "Europe/Bucharest",
    "Europe/Minsk",
    "Europe/Moscow",
    "Europe/Istanbul",
    "Asia/Dubai",
    "Asia/Baku",
    "Asia/Tbilisi",
    "Asia/Tehran",
    "Asia/Kabul",
    "Asia/Yekaterinburg",
    "Asia/Karachi",
    "Asia/Almaty",
    "Asia/Tashkent",
    "Asia/Kathmandu",
    "Asia/Dhaka",
    "Asia/Omsk",
    "Asia/Novosibirsk",
    "Asia/Bangkok",
    "Asia/Jakarta",
    "Asia/Krasnoyarsk",
    "Asia/Singapore",
    "Asia/Shanghai",
    "Asia/Irkutsk",
    "Asia/Tokyo",
    "Asia/Seoul",
    "Asia/Yakutsk",
    "Australia/Sydney",
    "Asia/Vladivostok",
    "Asia/Magadan",
    "Pacific/Auckland",
)

TIMEZONES_PER_PAGE = 8

# Representative default used when a user has never picked a zone
# (new registrations, and rows that predate the column).
TIMEZONE_BY_LANG = {
    "ru": "Europe/Moscow",
    "uk": "Europe/Kyiv",
    "kk": "Asia/Almaty",
    "uz": "Asia/Tashkent",
    "az": "Asia/Baku",
    "tr": "Europe/Istanbul",
    "pt": "Europe/Lisbon",
    "es": "Europe/Madrid",
    "id": "Asia/Jakarta",
    "en": "UTC",
}


def _load(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return None


def normalize_timezone(value, fallback=DEFAULT_TIMEZONE) -> str:
    """Return `value` if it is a loadable IANA zone, else `fallback`
    (itself falling back to UTC if even that cannot be loaded)."""
    if isinstance(value, str):
        candidate = value.strip()
        if candidate and _load(candidate) is not None:
            return candidate
    if isinstance(fallback, str) and _load(fallback.strip()) is not None:
        return fallback.strip()
    return DEFAULT_TIMEZONE


def is_valid_timezone(value) -> bool:
    return isinstance(value, str) and _load(value.strip()) is not None


def default_timezone_for_lang(lang_code) -> str:
    return TIMEZONE_BY_LANG.get(normalize_lang_code(lang_code), DEFAULT_TIMEZONE)


def get_zone(value, fallback=DEFAULT_TIMEZONE) -> ZoneInfo:
    return ZoneInfo(normalize_timezone(value, fallback=fallback))


def short_timezone_label(value) -> str:
    """City part for compact buttons: 'Europe/Moscow' -> 'Moscow'."""
    name = normalize_timezone(value)
    if name == "UTC":
        return "UTC"
    return name.rsplit("/", 1)[-1].replace("_", " ")


def _offset_label(zone) -> str:
    offset = datetime.now(zone).utcoffset()
    if offset is None:
        return "UTC+00:00"
    total_seconds = int(offset.total_seconds())
    sign = "+" if total_seconds >= 0 else "-"
    hours, remainder = divmod(abs(total_seconds), 3600)
    minutes = remainder // 60
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def timezone_label(value) -> str:
    """Full picker label: 'Moscow · UTC+03:00' (offset follows DST)."""
    zone = get_zone(value)
    return f"{short_timezone_label(zone.key)} · {_offset_label(zone)}"


def format_user_datetime(value, timezone_name=None, fmt="%Y-%m-%d %H:%M") -> str:
    """Format a stored datetime in the viewer's zone.

    Naive values are treated as UTC (that is how SQLite rows and
    pre-migration rows arrive; Postgres returns aware UTC values).
    """
    if value is None or not hasattr(value, "strftime"):
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(get_zone(timezone_name)).strftime(fmt)


def format_now(timezone_name=None, fmt="%Y-%m-%d %H:%M:%S") -> str:
    return datetime.now(get_zone(timezone_name)).strftime(fmt)


def timezone_page_for(value, per_page=TIMEZONES_PER_PAGE) -> int:
    """1-based picker page containing `value` (page 1 if not offered)."""
    candidate = value.strip() if isinstance(value, str) else value
    try:
        index = TIMEZONE_OPTIONS.index(candidate)
    except ValueError:
        return 1
    return index // per_page + 1
