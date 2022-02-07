from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import plan_train
from test_trains import ON, ready_passenger

from whistlepost import tickets, trains
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store


def setup_train(store: Store) -> None:
    ready_passenger(store)  # two 64-seat carriages = 128 seats
    plan_train(store)
    tickets.add_fare(
        store,
        ACTOR,
        code="AD-RTN",
        name="Adult return",
        category="adult",
        journey="return",
        price_cents=1800,
    )
    tickets.add_fare(
        store,
        ACTOR,
        code="GRP-RTN",
        name="Group return",
        category="group",
        journey="return",
        price_cents=1200,
        group_min=10,
    )


def book(
    store: Store, party: int = 2, fare: str = "AD-RTN", customer: str = "Sam"
) -> dict:
    return tickets.create_booking(
        store,
        ACTOR,
        service_ref="2A01",
        fare_ref=fare,
        customer_name=customer,
        party_size=party,
        on=ON,
    )


def test_booking_lifecycle_and_snapshot(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=3)
    assert booking["reference"] == "WP-000001"
    assert booking["total_cents"] == 5400
    assert booking["status"] == "reserved"
    # Repricing the fare does not rewrite the sold ticket.
    tickets.set_fare_price(line_store, ACTOR, "AD-RTN", 2000)
    assert tickets.show_booking(line_store, "WP-000001")["total_cents"] == 5400
    assert book(line_store, party=1, customer="Jo")["total_cents"] == 2000
    tickets.set_booking_status(line_store, ACTOR, "WP-000001", "paid")
    checked = tickets.set_booking_status(line_store, ACTOR, "WP-000001", "checked_in")
    assert checked["status"] == "checked_in"
    avail = tickets.availability(line_store, "2A01", on=ON)
    assert avail["seats"] == 128 and avail["taken"] == 4
    assert avail["available"] == 124 and avail["sold_out"] is False


def test_capacity_and_group_rules(line_store: Store) -> None:
    setup_train(line_store)
    with pytest.raises(ValidationError, match="at least 10"):
        book(line_store, party=9, fare="GRP-RTN")
    group = book(line_store, party=120, fare="GRP-RTN", customer="School")
    assert group["total_cents"] == 120 * 1200
    with pytest.raises(FitnessError, match="only 8 of 128 seats"):
        book(line_store, party=9)
    # Amending up past capacity is refused; amending down frees seats.
    small = book(line_store, party=8, customer="Family")
    with pytest.raises(FitnessError, match="does not fit"):
        tickets.amend_booking(line_store, ACTOR, small["reference"], party_size=9)
    tickets.amend_booking(line_store, ACTOR, small["reference"], party_size=4)
    assert tickets.availability(line_store, "2A01", on=ON)["available"] == 4
    # Cancelling the group frees the train again.
    tickets.set_booking_status(line_store, ACTOR, group["reference"], "cancelled")
    assert tickets.availability(line_store, "2A01", on=ON)["available"] == 124


def test_refund_tiers(line_store: Store) -> None:
    setup_train(line_store)
    cases = [
        (ON - timedelta(days=10), 3600),  # full refund
        (ON - timedelta(days=3), 1800),  # half
        (ON - timedelta(days=1), 0),  # none
    ]
    for cancel_on, expected in cases:
        booking = book(line_store, party=2)
        tickets.set_booking_status(line_store, ACTOR, booking["reference"], "paid")
        cancelled = tickets.set_booking_status(
            line_store, ACTOR, booking["reference"], "cancelled", on=cancel_on
        )
        assert cancelled["refund_cents"] == expected
    # Unpaid reservations cancel free.
    booking = book(line_store, party=2)
    cancelled = tickets.set_booking_status(
        line_store,
        ACTOR,
        booking["reference"],
        "cancelled",
        on=ON - timedelta(days=10),
    )
    assert cancelled["refund_cents"] == 0


def test_bookable_refusals(line_store: Store) -> None:
    setup_train(line_store)
    tickets.set_fare_status(line_store, ACTOR, "AD-RTN", "retired")
    with pytest.raises(ConflictError, match="retired"):
        book(line_store)
    tickets.set_fare_status(line_store, ACTOR, "AD-RTN", "active")
    trains.set_service_status(line_store, ACTOR, "2A01", "cancelled", on=ON)
    with pytest.raises(ConflictError, match="not bookable"):
        book(line_store)
    with pytest.raises(ValidationError, match="group minimum"):
        tickets.add_fare(
            line_store,
            ACTOR,
            code="GRP-X",
            name="x",
            category="group",
            journey="single",
            price_cents=100,
        )


def test_revenue_report(line_store: Store) -> None:
    setup_train(line_store)
    tickets.add_fare(
        line_store,
        ACTOR,
        code="CH-RTN",
        name="Child return",
        category="child",
        journey="return",
        price_cents=900,
    )
    adult = book(line_store, party=2)
    child = book(line_store, party=1, fare="CH-RTN", customer="Kid")
    gone = book(line_store, party=2, customer="Gone")
    for ref in (adult["reference"], child["reference"], gone["reference"]):
        tickets.set_booking_status(line_store, ACTOR, ref, "paid")
    tickets.set_booking_status(
        line_store, ACTOR, gone["reference"], "cancelled", on=ON - timedelta(days=10)
    )
    report = tickets.revenue_report(
        line_store, from_date=date(2026, 6, 1), to_date=date(2026, 6, 30)
    )
    assert report["passengers"] == 3
    assert report["gross_cents"] == 3600 + 900
    assert report["refunds_cents"] == 3600
    assert report["net_cents"] == 900
    categories = {row["category"]: row for row in report["by_category"]}
    assert categories["adult"]["gross_cents"] == 3600
    assert categories["child"]["passengers"] == 1
    assert len(tickets.list_bookings(line_store, service_ref="2A01", on=ON)) == 3
