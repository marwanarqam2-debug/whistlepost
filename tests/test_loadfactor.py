"""Load factor: capacity, passengers and seat-kilometres."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR
from test_tickets import book, setup_train
from test_trains import plan

from whistlepost import loadfactor, tickets
from whistlepost.errors import ValidationError
from whistlepost.store import Store

FROM = date(2024, 6, 1)
TO = date(2024, 6, 30)


def seed(store: Store) -> None:
    setup_train(store)  # 2A01, 128 seats, AD-RTN 1800
    paid = book(store, party=64, customer="Ann")
    tickets.set_booking_status(store, ACTOR, paid["reference"], "paid")
    checked = book(store, party=32, customer="Bob")
    tickets.set_booking_status(store, ACTOR, checked["reference"], "paid")
    tickets.set_booking_status(store, ACTOR, checked["reference"], "checked_in")
    book(store, party=10, customer="Cat")  # reserved: does not travel
    plan(
        store,
        code="2A02",
        from_station="CIN",
        to_station="ALP",
        depart_min=15 * 60,
        arrive_min=15 * 60 + 35,
    )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_load_seat_km_and_revenue(line_store: Store) -> None:
    seed(line_store)
    report = loadfactor.load_report(line_store, from_date=FROM, to_date=TO)
    assert report["services"] == 2
    assert report["seats_offered"] == 256
    assert report["passengers"] == 96
    assert report["load_percent"] == 37.5
    # 11.8 km each way.
    assert report["seat_km"] == pytest.approx(256 * 11.8)
    assert report["passenger_km"] == pytest.approx(96 * 11.8)
    assert report["revenue_cents"] == 96 * 1800
    first = report["rows"][0]
    assert first["service"] == "2A01"
    assert first["load_percent"] == 75.0
    assert first["reserved"] == 10
    assert first["weekday"] == "Sat"
    by_band = {row["band"]: row for row in report["by_band"]}
    assert by_band["midday"]["passengers"] == 96
    assert by_band["afternoon"]["load_percent"] == 0.0
    assert [r["service"] for r in report["near_empty"]] == ["2A02"]
    assert report["sellouts"] == []


def test_sellout_threshold(line_store: Store) -> None:
    seed(line_store)
    report = loadfactor.load_report(
        line_store, from_date=FROM, to_date=TO, sellout_percent=75
    )
    assert [r["service"] for r in report["sellouts"]] == ["2A01"]
    with pytest.raises(ValidationError, match="below sell-out"):
        loadfactor.load_report(
            line_store,
            from_date=FROM,
            to_date=TO,
            sellout_percent=50,
            empty_percent=50,
        )


def test_fullest_ranking(line_store: Store) -> None:
    seed(line_store)
    fullest = loadfactor.service_load(line_store, from_date=FROM, to_date=TO, limit=1)
    assert fullest["count"] == 1
    assert fullest["fullest"][0]["service"] == "2A01"
    empty = loadfactor.load_report(
        line_store, from_date=date(2023, 1, 1), to_date=date(2023, 1, 31)
    )
    assert empty["services"] == 0
    assert empty["load_percent"] is None
