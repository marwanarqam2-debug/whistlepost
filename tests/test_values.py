from datetime import datetime

import pytest

from whistlepost.errors import ValidationError
from whistlepost.values import (
    format_gradient,
    format_km,
    format_money,
    format_time,
    format_tonnes,
    gradient_percent,
    normalize_code,
    now_minute,
    parse_date,
    parse_km_metres,
    parse_moment,
    parse_money_cents,
    parse_time_minutes,
    parse_tonnes_kg,
    require_choice,
    require_int_range,
    require_text,
)


def test_money_round_trip() -> None:
    assert parse_money_cents("12.34") == 1234
    assert parse_money_cents("0") == 0
    assert format_money(1234) == "$12.34"
    assert format_money(-500) == "-$5.00"
    assert format_money(123456789) == "$1,234,567.89"


@pytest.mark.parametrize("bad", ["1.234", "abc", "NaN", "Infinity", ""])
def test_money_rejects(bad: str) -> None:
    with pytest.raises(ValidationError):
        parse_money_cents(bad)


def test_distances_and_weights() -> None:
    assert parse_km_metres("6.4") == 6400
    assert format_km(6400) == "6.4km"
    assert format_km(0) == "0km"
    assert parse_tonnes_kg("42.5") == 42500
    assert format_tonnes(42500) == "42.5t"
    with pytest.raises(ValidationError):
        parse_km_metres("-1")
    with pytest.raises(ValidationError):
        parse_km_metres("1.0001")
    with pytest.raises(ValidationError):
        parse_tonnes_kg("0")


def test_dates_and_times() -> None:
    assert parse_date("2024-12-24").isoformat() == "2024-12-24"
    with pytest.raises(ValidationError):
        parse_date("24/12/2024")
    assert parse_time_minutes("09:35") == 575
    assert format_time(575) == "09:35"
    assert format_time(24 * 60 + 5) == "00:05"
    with pytest.raises(ValidationError):
        parse_time_minutes("24:00")
    with pytest.raises(ValidationError):
        parse_time_minutes("9:5")


def test_codes_and_text() -> None:
    assert normalize_code(" alp ") == "ALP"
    assert normalize_code("S1") == "S1"
    with pytest.raises(ValidationError):
        normalize_code("A")
    with pytest.raises(ValidationError):
        normalize_code("has space")
    assert require_text("  Alport ", what="name") == "Alport"
    with pytest.raises(ValidationError):
        require_text("   ", what="name")
    with pytest.raises(ValidationError):
        require_text("x" * 201, what="name")


def test_int_range_and_gradient() -> None:
    assert require_int_range(5, what="n", low=1, high=10) == 5
    with pytest.raises(ValidationError):
        require_int_range(0, what="n", low=1, high=10)
    with pytest.raises(ValidationError):
        require_int_range(True, what="n", low=0, high=10)
    assert format_gradient(0) == "level"
    assert format_gradient(75) == "1 in 75"
    assert gradient_percent(0) == 0.0
    assert gradient_percent(50) == 2.0


def test_require_choice() -> None:
    assert require_choice("oil", ("oil", "electric"), "power") == "oil"
    with pytest.raises(ValidationError, match="power must be one of oil, electric"):
        require_choice("steam", ("oil", "electric"), "power")


def test_moment_helpers() -> None:
    assert parse_moment("2024-12-25T09:30:00") == datetime(2024, 12, 25, 9, 30)
    injected = datetime(2024, 1, 2, 3, 4)
    assert now_minute(injected) is injected
    current = now_minute(None)
    assert current.second == 0 and current.microsecond == 0
