from datetime import timedelta

import pytest
from conftest import ACTOR
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import seats, tickets
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

BEFORE = ON - timedelta(days=7)


def test_named_seats_pay_and_map(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=3)
    held = seats.reserve_seats(
        line_store,
        ACTOR,
        booking_ref=booking["reference"],
        vehicle_ref="SET-A-1",
        seat_numbers=[12, 13, 14],
        on=BEFORE,
    )
    assert held["fee_cents"] == 600
    assert [r["code"] for r in held["reservations"]] == [
        "SEAT0001",
        "SEAT0002",
        "SEAT0003",
    ]
    with pytest.raises(ValidationError):  # exact payment only
        seats.pay_seats(
            line_store,
            ACTOR,
            booking_ref=booking["reference"],
            amount_cents=500,
            on=BEFORE,
        )
    paid = seats.pay_seats(
        line_store,
        ACTOR,
        booking_ref=booking["reference"],
        amount_cents=600,
        on=BEFORE,
    )
    assert paid["paid_cents"] == 600
    seat_map = seats.seat_map(line_store, "2A01", on=ON)
    assert seat_map["seats"] == 128 and seat_map["reserved"] == 3
    first = seat_map["carriages"][0]
    assert first["vehicle"] == "SET-A-1" and first["reserved"] == [12, 13, 14]


def test_party_room_and_double_booking(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=2)
    with pytest.raises(ValidationError):  # more seats than the party
        seats.reserve_seats(
            line_store,
            ACTOR,
            booking_ref=booking["reference"],
            vehicle_ref="SET-A-1",
            seat_numbers=[1, 2, 3],
            on=BEFORE,
        )
    seats.reserve_seats(
        line_store,
        ACTOR,
        booking_ref=booking["reference"],
        vehicle_ref="SET-A-1",
        seat_numbers=[1, 2],
        on=BEFORE,
    )
    other = book(line_store, party=2, customer="Jo")
    with pytest.raises(ConflictError):  # seat 2 already held
        seats.reserve_seats(
            line_store,
            ACTOR,
            booking_ref=other["reference"],
            vehicle_ref="SET-A-1",
            seat_numbers=[2, 3],
            on=BEFORE,
        )
    with pytest.raises(ValidationError):  # no such seat number
        seats.reserve_seats(
            line_store,
            ACTOR,
            booking_ref=other["reference"],
            vehicle_ref="SET-A-1",
            seat_numbers=[65],
            on=BEFORE,
        )
    with pytest.raises(NotFoundError):  # 7802 is the locomotive, not a carriage
        seats.reserve_seats(
            line_store,
            ACTOR,
            booking_ref=other["reference"],
            vehicle_ref="7802",
            seat_numbers=[1],
            on=BEFORE,
        )


def test_auto_block_keeps_party_together(line_store: Store) -> None:
    setup_train(line_store)
    first = book(line_store, party=62, fare="GRP-RTN", customer="School")
    seats.reserve_seats(
        line_store,
        ACTOR,
        booking_ref=first["reference"],
        vehicle_ref="SET-A-1",
        seat_numbers=list(range(2, 64)),
        on=BEFORE,
    )
    family = book(line_store, party=4, customer="Family")
    held = seats.auto_reserve(
        line_store, ACTOR, booking_ref=family["reference"], on=BEFORE
    )
    # Carriage 1 has only seats 1 and 64 free; the block lands in carriage 2.
    assert held["vehicle"] == "SET-A-2"
    assert [r["seat_number"] for r in held["reservations"]] == [1, 2, 3, 4]
    with pytest.raises(ValidationError):  # already fully reserved
        seats.auto_reserve(
            line_store, ACTOR, booking_ref=family["reference"], on=BEFORE
        )


def test_release_refund_window(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=2)
    seats.auto_reserve(line_store, ACTOR, booking_ref=booking["reference"], on=BEFORE)
    seats.pay_seats(
        line_store,
        ACTOR,
        booking_ref=booking["reference"],
        amount_cents=400,
        on=BEFORE,
    )
    released = seats.release_seats(
        line_store,
        ACTOR,
        booking_ref=booking["reference"],
        on=ON - timedelta(days=2),
    )
    assert released["refund_cents"] == 400
    # Released seats can be reserved again at once.
    other = book(line_store, party=2, customer="Jo")
    held = seats.auto_reserve(
        line_store,
        ACTOR,
        booking_ref=other["reference"],
        on=ON - timedelta(days=2),
    )
    assert [r["seat_number"] for r in held["reservations"]] == [1, 2]
    seats.pay_seats(
        line_store,
        ACTOR,
        booking_ref=other["reference"],
        amount_cents=400,
        on=ON - timedelta(days=2),
    )
    late = seats.release_seats(
        line_store,
        ACTOR,
        booking_ref=other["reference"],
        on=ON - timedelta(days=1),
    )
    assert late["refund_cents"] == 0  # inside the window the fee is kept


def test_cancelled_booking_seats_return_to_pool(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=2)
    seats.reserve_seats(
        line_store,
        ACTOR,
        booking_ref=booking["reference"],
        vehicle_ref="SET-A-1",
        seat_numbers=[5, 6],
        on=BEFORE,
    )
    tickets.set_booking_status(
        line_store, ACTOR, booking["reference"], "cancelled", on=BEFORE
    )
    seat_map = seats.seat_map(line_store, "2A01", on=ON)
    assert seat_map["reserved"] == 0
    other = book(line_store, party=2, customer="Jo")
    held = seats.reserve_seats(
        line_store,
        ACTOR,
        booking_ref=other["reference"],
        vehicle_ref="SET-A-1",
        seat_numbers=[5, 6],
        on=BEFORE,
    )
    assert held["fee_cents"] == 400
    view = seats.booking_seats(line_store, booking["reference"])
    assert {r["status"] for r in view["reservations"]} == {"released"}
    assert view["reservations"][0]["release_reason"] == "booking cancelled"
    with pytest.raises(ConflictError):  # cancelled bookings reserve nothing
        seats.auto_reserve(
            line_store, ACTOR, booking_ref=booking["reference"], on=BEFORE
        )


def test_report(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=3)
    seats.auto_reserve(line_store, ACTOR, booking_ref=booking["reference"], on=BEFORE)
    seats.pay_seats(
        line_store,
        ACTOR,
        booking_ref=booking["reference"],
        amount_cents=600,
        on=BEFORE,
    )
    report = seats.seat_report(
        line_store, from_date=ON - timedelta(days=1), to_date=ON + timedelta(days=1)
    )
    assert report["services"] == 1 and report["capacity_seats"] == 128
    assert report["live_reserved"] == 3
    assert report["fees_cents"] == 600
    assert report["by_vehicle"][0]["vehicle"] == "SET-A-1"
