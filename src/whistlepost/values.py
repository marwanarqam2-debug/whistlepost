"""Exact parsing and formatting for money, measures, dates and times.

Money is stored as integer USD cents. Distances along the line are
integer metres, weights integer kilograms, speeds integer km/h and
gradients are stored as the denominator ``N`` of "1 in N" (0 means
level track). Times of day are integer minutes after midnight, so
timetable overlap checks never depend on float rounding.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from .errors import ValidationError

_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,11}$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_money_cents(text: str) -> int:
    """Parse a decimal amount into cents, refusing fractional cents."""
    try:
        amount = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid money amount: {text!r}") from exc
    if not amount.is_finite():
        raise ValidationError(f"invalid money amount: {text!r}")
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise ValidationError(f"amount has fractional cents: {text!r}")
    return int(cents)


def format_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}${whole:,}.{part:02d}"


def parse_km_metres(text: str) -> int:
    """Parse kilometres (up to metre precision) into integer metres."""
    try:
        km = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid distance: {text!r}") from exc
    if not km.is_finite() or km < 0:
        raise ValidationError(f"distance must not be negative: {text!r}")
    metres = km * 1000
    if metres != metres.to_integral_value():
        raise ValidationError(f"distance is finer than 1m: {text!r}")
    return int(metres)


def format_km(metres: int) -> str:
    text = f"{metres / 1000:.3f}".rstrip("0").rstrip(".")
    return f"{text}km"


def parse_tonnes_kg(text: str) -> int:
    """Parse tonnes (up to kilogram precision) into integer kilograms."""
    try:
        tonnes = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid weight: {text!r}") from exc
    if not tonnes.is_finite() or tonnes <= 0:
        raise ValidationError(f"weight must be positive: {text!r}")
    kg = tonnes * 1000
    if kg != kg.to_integral_value():
        raise ValidationError(f"weight is finer than 1kg: {text!r}")
    return int(kg)


def format_tonnes(kg: int) -> str:
    return f"{kg / 1000:.1f}t"


def parse_date(text: str) -> date:
    try:
        return date.fromisoformat(text.strip())
    except (ValueError, AttributeError) as exc:
        raise ValidationError(f"invalid date (want YYYY-MM-DD): {text!r}") from exc


def parse_time_minutes(text: str) -> int:
    """Parse HH:MM into minutes after midnight."""
    match = _TIME_RE.match(text.strip()) if isinstance(text, str) else None
    if match is None:
        raise ValidationError(f"invalid time (want HH:MM): {text!r}")
    return int(match.group(1)) * 60 + int(match.group(2))


def format_time(minutes: int) -> str:
    hours, mins = divmod(minutes % (24 * 60), 60)
    return f"{hours:02d}:{mins:02d}"


def normalize_code(text: str, *, what: str = "code") -> str:
    code = text.strip().upper() if isinstance(text, str) else ""
    if not _CODE_RE.match(code):
        raise ValidationError(
            f"invalid {what}: {text!r} (2-12 chars, letters/digits/hyphens)"
        )
    return code


def require_text(text: str, *, what: str, max_len: int = 200) -> str:
    value = text.strip() if isinstance(text, str) else ""
    if not value:
        raise ValidationError(f"{what} must not be empty")
    if len(value) > max_len:
        raise ValidationError(f"{what} is longer than {max_len} characters")
    return value


def require_choice(value: str, choices: tuple[str, ...], what: str) -> str:
    """Return ``value`` if it is one of ``choices``, else refuse it.

    The one shared spelling of the enum check every domain needs, so
    the error wording cannot drift between modules.
    """
    if value not in choices:
        raise ValidationError(f"{what} must be one of {', '.join(choices)}")
    return value


def require_int_range(value: int, *, what: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{what} must be an integer")
    if not low <= value <= high:
        raise ValidationError(f"{what} must be between {low} and {high}: {value}")
    return value


def format_gradient(denominator: int) -> str:
    if denominator == 0:
        return "level"
    return f"1 in {denominator}"


def gradient_percent(denominator: int) -> float:
    if denominator == 0:
        return 0.0
    return round(100.0 / denominator, 3)


def add_months(day: date, months: int) -> date:
    """``day`` shifted by whole calendar months, clamped to month end."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def parse_moment(text: Any) -> datetime:
    """A stored naive local moment, read back from its ISO text."""
    return datetime.fromisoformat(str(text))


def now_minute(now: datetime | None) -> datetime:
    """``now`` when injected (tests, backdating), else this minute."""
    return now or datetime.now().replace(second=0, microsecond=0)
