"""The shared record lookup every domain module now uses."""

from datetime import date

import pytest

from whistlepost.errors import NotFoundError
from whistlepost.store import Store, get_record, parse_stored_date


def test_get_record_matches_code_case_insensitively(line_store: Store) -> None:
    row = get_record(line_store, "stations", " alp ", "station")
    assert row["code"] == "ALP"
    assert row["name"] == "Alport"


def test_get_record_falls_back_to_numeric_id(line_store: Store) -> None:
    by_code = get_record(line_store, "stations", "BEX", "station")
    by_id = get_record(line_store, "stations", int(by_code["id"]), "station")
    by_id_text = get_record(line_store, "stations", str(by_code["id"]), "station")
    assert by_id["code"] == by_id_text["code"] == "BEX"


def test_get_record_names_what_is_missing(line_store: Store) -> None:
    with pytest.raises(NotFoundError, match="no such station: 'ZZZ'"):
        get_record(line_store, "stations", "ZZZ", "station")


def test_parse_stored_date_reads_iso_text() -> None:
    assert parse_stored_date("2026-04-15") == date(2026, 4, 15)
    with pytest.raises(ValueError):
        parse_stored_date("not a date")
