from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import cycles
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store


def reserve(store: Store, booking: dict, **kw: object) -> dict:
    args: dict = {
        "booking_ref": booking["reference"],
        "board_station": "ALP",
        "alight_station": "CIN",
        "item_kind": "cycle",
        "quantity": 1,
        "on": ON - timedelta(days=14),
    }
    args.update(kw)
    return cycles.reserve(store, ACTOR, **args)  # type: ignore[arg-type]


def test_capacity_from_formation_and_waitlist(line_store: Store) -> None:
    setup_train(line_store)  # two carriages: 2 vestibule spaces each
    avail = cycles.availability(line_store, "2A01", on=ON)
    assert avail["capacity_spaces"] == 4 and avail["available_spaces"] == 4
    big = book(line_store, party=4, customer="Club")
    first = reserve(line_store, big, quantity=3)
    assert first["status"] == "reserved" and first["fee_cents"] == 1500
    second_booking = book(line_store, party=2, customer="Pair")
    tandem = reserve(line_store, second_booking, item_kind="tandem", quantity=1)
    assert tandem["spaces"] == 2 and tandem["fee_cents"] == 800
    assert tandem["status"] == "waitlisted" and tandem["waitlist_position"] == 1
    pram_booking = book(line_store, party=1, customer="Pram")
    pram = reserve(line_store, pram_booking, item_kind="pram")
    assert pram["status"] == "reserved" and pram["fee_cents"] == 0
    # Cancelling the club frees three spaces; the tandem is promoted.
    cancelled = cycles.cancel(
        line_store, ACTOR, first["code"], on=ON - timedelta(days=10)
    )
    assert cancelled["promoted"] == [tandem["code"]]
    assert cycles.show_reservation(line_store, tandem["code"])["status"] == ("reserved")
    avail = cycles.availability(line_store, "2A01", on=ON)
    assert avail["taken_spaces"] == 3 and avail["waitlisted"] == 0


def test_party_limits_and_route(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=2)
    with pytest.raises(ValidationError, match="at most 2"):
        reserve(line_store, booking, quantity=3)
    with pytest.raises(ValidationError, match="at most 4"):
        reserve(line_store, booking, item_kind="large_luggage", quantity=5)
    with pytest.raises(ValidationError, match="other way"):
        reserve(line_store, booking, board_station="CIN", alight_station="ALP")
    with pytest.raises(ValidationError, match="item kind"):
        reserve(line_store, booking, item_kind="horse")
    with pytest.raises(ValidationError, match="after travel"):
        reserve(line_store, booking, on=ON + timedelta(days=1))
    huge = book(line_store, party=10, customer="Many")
    with pytest.raises(ValidationError, match="can never fit"):
        reserve(line_store, huge, item_kind="tandem", quantity=3)
    with pytest.raises(NotFoundError):
        cycles.show_reservation(line_store, "CYC9999")


def test_payment_and_refund_tiers(line_store: Store) -> None:
    setup_train(line_store)
    assert cycles.refund_for(1000, days_before=7) == 1000
    assert cycles.refund_for(1000, days_before=6) == 500
    assert cycles.refund_for(1000, days_before=2) == 500
    assert cycles.refund_for(1000, days_before=1) == 0
    cases = [(10, 500), (3, 250), (1, 0)]
    for days, expected in cases:
        booking = book(line_store, party=1, customer=f"C{days}")
        view = reserve(line_store, booking)
        with pytest.raises(ConflictError, match="exact"):
            cycles.pay(line_store, ACTOR, view["code"], amount_cents=400, method="card")
        cycles.pay(line_store, ACTOR, view["code"], amount_cents=500, method="card")
        cancelled = cycles.cancel(
            line_store, ACTOR, view["code"], on=ON - timedelta(days=days)
        )
        assert cancelled["refund_cents"] == expected
    # Unpaid reservation cancels with no refund.
    booking = book(line_store, party=1, customer="Free")
    view = reserve(line_store, booking, item_kind="folding_cycle")
    assert view["fee_cents"] == 0
    cycles.pay(line_store, ACTOR, view["code"], amount_cents=0, method="cash")
    loaded = cycles.set_status(line_store, ACTOR, view["code"], status="loaded", on=ON)
    assert loaded["status"] == "loaded"
    collected = cycles.set_status(
        line_store, ACTOR, view["code"], status="collected", on=ON
    )
    assert collected["status"] == "collected"
    with pytest.raises(TransitionError):
        cycles.cancel(line_store, ACTOR, view["code"], on=ON)


def test_no_show_and_early_load_refused(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=1)
    view = reserve(line_store, booking)
    cycles.pay(line_store, ACTOR, view["code"], amount_cents=500, method="bank")
    with pytest.raises(ValidationError, match="cannot be loaded"):
        cycles.set_status(
            line_store,
            ACTOR,
            view["code"],
            status="loaded",
            on=ON - timedelta(days=1),
        )
    gone = cycles.set_status(line_store, ACTOR, view["code"], status="no_show", on=ON)
    assert gone["status"] == "no_show" and gone["refund_cents"] == 0


def test_report(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=2)
    view = reserve(line_store, booking, quantity=2)
    cycles.pay(line_store, ACTOR, view["code"], amount_cents=1000, method="card")
    report = cycles.cycle_report(
        line_store, from_date=date(2026, 6, 1), to_date=date(2026, 6, 30)
    )
    assert report["reservations"] == 1
    assert report["collected_cents"] == 1000 and report["net_cents"] == 1000
    by_kind = {r["item_kind"]: r for r in report["by_kind"]}
    assert by_kind["cycle"]["items"] == 2
    assert by_kind["cycle"]["spaces"] == 2
    assert cycles.list_reservations(line_store, status="paid", on=ON)
    with pytest.raises(ValidationError):
        cycles.list_reservations(line_store, status="lost")
    with pytest.raises(ValidationError):
        cycles.cycle_report(
            line_store, from_date=date(2026, 7, 1), to_date=date(2026, 6, 1)
        )
