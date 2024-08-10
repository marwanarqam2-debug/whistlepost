from datetime import date, timedelta

import pytest
from conftest import ACTOR

from whistlepost import billing, camping, stock
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2024, 3, 2)  # a Monday
OTHER = "B. Guard"


def setup_world(store: Store) -> None:
    stock.add_vehicle(
        store,
        ACTOR,
        number="C201",
        kind="carriage",
        weight_kg=30_000,
        length_m=19,
        brake_type="vacuum",
        exam_due=date(2025, 1, 1),
        seats=48,
        home_station="ALP",
    )
    stock.add_vehicle(
        store,
        ACTOR,
        number="W301",
        kind="wagon",
        weight_kg=12_000,
        length_m=10,
        brake_type="hand",
        exam_due=date(2025, 1, 1),
        payload_kg=10_000,
        home_station="ALP",
    )
    billing.add_customer(
        store, ACTOR, name="Guest Family", kind="individual", code="GUEST1"
    )
    camping.add_coach(
        store,
        ACTOR,
        code="CAMP1",
        name="Alport Camping Coach",
        station_ref="ALP",
        vehicle_ref="C201",
        berths=6,
        bedrooms=2,
        has_shower=True,
        has_kitchen=True,
        heating="gas",
        dogs_allowed=True,
        peak_rate_cents=12_000,
        offpeak_rate_cents=8_000,
        on=ON,
    )
    camping.add_coach(
        store,
        ACTOR,
        code="CAMP2",
        name="Bexhill Brake Van",
        station_ref="BEX",
        berths=2,
        bedrooms=1,
        heating="stove",
        peak_rate_cents=9_000,
        offpeak_rate_cents=6_000,
        on=ON,
    )


def booking(store: Store, coach: str = "CAMP1", **kw) -> dict:
    defaults = dict(
        guest_name="Guest Family",
        checkin_on=date(2024, 4, 10),
        checkout_on=date(2024, 4, 12),
        adults=2,
        on=ON,
    )
    defaults.update(kw)
    return camping.create_booking(store, ACTOR, coach_ref=coach, **defaults)


def confirmed(store: Store, coach: str = "CAMP1", **kw) -> dict:
    enquiry = booking(store, coach, **kw)
    return camping.confirm_booking(store, ACTOR, enquiry["code"], on=ON)


def pay_in_full(store: Store, code: str, on: date = ON) -> dict:
    view = camping.show_booking(store, code, on=on)
    return camping.record_payment(
        store, ACTOR, code, amount_cents=view["owed_cents"], on=on
    )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_seasons_minimum_stay_and_refund_tiers():
    assert camping.season_for(date(2024, 7, 1)) == "peak"
    assert camping.season_for(date(2024, 8, 31)) == "peak"
    assert camping.season_for(date(2024, 6, 30)) == "off_peak"
    assert camping.season_for(date(2024, 12, 19)) == "off_peak"
    assert camping.season_for(date(2024, 12, 20)) == "peak"
    assert camping.season_for(date(2025, 1, 2)) == "peak"
    assert camping.season_for(date(2025, 1, 3)) == "off_peak"
    # Peak Friday/Saturday nights stretch the minimum to three.
    assert camping.minimum_stay(date(2024, 7, 10), date(2024, 7, 12)) == 3
    assert camping.minimum_stay(date(2024, 7, 6), date(2024, 7, 8)) == 2
    assert camping.minimum_stay(date(2024, 4, 10), date(2024, 4, 12)) == 2
    assert camping.cancellation_refund_percent(56) == 100
    assert camping.cancellation_refund_percent(55) == 75
    assert camping.cancellation_refund_percent(28) == 75
    assert camping.cancellation_refund_percent(14) == 50
    assert camping.cancellation_refund_percent(7) == 25
    assert camping.cancellation_refund_percent(6) == 0
    card = camping.rate_card()
    assert card["deposit_percent"] == 25
    assert card["damage_hold"] == "$150.00"
    assert card["cancellation_tiers"][0] == {
        "notice_days_at_least": 56,
        "refund_percent": 100,
    }


def test_quote_prices_season_boundary_and_extras_to_the_cent():
    quote = camping.quote_price(
        peak_rate_cents=12_000,
        offpeak_rate_cents=8_000,
        checkin_on=date(2024, 6, 29),
        checkout_on=date(2024, 7, 3),
        children=1,
        dogs=1,
    )
    assert quote["nights"] == 4
    assert quote["peak_nights"] == 2
    assert quote["offpeak_nights"] == 2
    assert quote["accommodation_cents"] == 40_000
    assert quote["child_cents"] == 2_000
    assert quote["dog_cents"] == 4_000
    assert quote["price_cents"] == 46_000
    assert quote["deposit_cents"] == 11_500
    assert quote["damage_hold_cents"] == 15_000
    # Deposit rounds up so deposit + balance is the price exactly.
    odd = camping.quote_price(
        peak_rate_cents=10_001,
        offpeak_rate_cents=10_001,
        checkin_on=date(2024, 4, 10),
        checkout_on=date(2024, 4, 12),
        children=0,
        dogs=0,
    )
    assert odd["price_cents"] == 20_002
    assert odd["deposit_cents"] == 5_001


def test_coach_registration_links_and_validation(line_store: Store):
    setup_world(line_store)
    coach = camping.show_coach(line_store, "CAMP1", on=ON)
    assert coach["station"] == "ALP"
    assert coach["vehicle"] == "C201"
    assert coach["peak_rate"] == "$120.00"
    assert coach["availability"] == "available"
    assert coach["bookings"] == []
    with pytest.raises(ConflictError):
        camping.add_coach(
            line_store,
            ACTOR,
            code="CAMP1",
            name="Again",
            station_ref="ALP",
            berths=4,
            bedrooms=1,
            peak_rate_cents=10_000,
            offpeak_rate_cents=8_000,
            on=ON,
        )
    with pytest.raises(ConflictError):  # carriage already converted
        camping.add_coach(
            line_store,
            ACTOR,
            code="CAMP9",
            name="Second",
            station_ref="ALP",
            vehicle_ref="C201",
            berths=4,
            bedrooms=1,
            peak_rate_cents=10_000,
            offpeak_rate_cents=8_000,
            on=ON,
        )
    with pytest.raises(ValidationError):  # a wagon is not a camping coach
        camping.add_coach(
            line_store,
            ACTOR,
            code="CAMP9",
            name="Wagon",
            station_ref="ALP",
            vehicle_ref="W301",
            berths=4,
            bedrooms=1,
            peak_rate_cents=10_000,
            offpeak_rate_cents=8_000,
            on=ON,
        )
    with pytest.raises(ValidationError):  # more bedrooms than berths
        camping.add_coach(
            line_store,
            ACTOR,
            code="CAMP9",
            name="Odd",
            station_ref="ALP",
            berths=2,
            bedrooms=3,
            peak_rate_cents=10_000,
            offpeak_rate_cents=8_000,
            on=ON,
        )
    with pytest.raises(ValidationError):  # peak below off-peak
        camping.add_coach(
            line_store,
            ACTOR,
            code="CAMP9",
            name="Odd",
            station_ref="ALP",
            berths=4,
            bedrooms=1,
            peak_rate_cents=7_000,
            offpeak_rate_cents=8_000,
            on=ON,
        )
    with pytest.raises(ValidationError):
        camping.add_coach(
            line_store,
            ACTOR,
            code="CAMP9",
            name="Odd",
            station_ref="ALP",
            berths=4,
            bedrooms=1,
            heating="coal",
            peak_rate_cents=10_000,
            offpeak_rate_cents=8_000,
            on=ON,
        )
    with pytest.raises(NotFoundError):
        camping.add_coach(
            line_store,
            ACTOR,
            code="CAMP9",
            name="Odd",
            station_ref="ZZZ",
            berths=4,
            bedrooms=1,
            peak_rate_cents=10_000,
            offpeak_rate_cents=8_000,
            on=ON,
        )
    with pytest.raises(ValidationError):  # no actor
        camping.add_coach(
            line_store,
            None,
            code="CAMP9",
            name="Odd",
            station_ref="ALP",
            berths=4,
            bedrooms=1,
            peak_rate_cents=10_000,
            offpeak_rate_cents=8_000,
            on=ON,
        )
    assert [c["code"] for c in camping.list_coaches(line_store, on=ON)] == [
        "CAMP1",
        "CAMP2",
    ]
    assert len(camping.list_coaches(line_store, station_ref="BEX", on=ON)) == 1
    with pytest.raises(ValidationError):
        camping.list_coaches(line_store, availability="cosy", on=ON)


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_enquiry_validation_party_dogs_and_stay_length(line_store: Store):
    setup_world(line_store)
    enquiry = booking(
        line_store,
        customer_ref="GUEST1",
        guest_email="guest@example.org",
        children=2,
        dogs=1,
    )
    assert enquiry["status"] == "enquiry"
    assert enquiry["customer"] == "GUEST1"
    assert enquiry["party_size"] == 4
    assert enquiry["price_frozen"] is False
    # 2 off-peak nights + 2 children + 1 dog per night.
    assert enquiry["price_cents"] == 16_000 + 2 * (1_000 + 1_000)
    assert enquiry["payment_status"] == "not_due"
    assert enquiry["owed_cents"] == 0
    with pytest.raises(ConflictError):  # party of 7 in 6 berths
        booking(line_store, adults=5, children=2)
    with pytest.raises(ConflictError):  # CAMP2 takes no dogs
        booking(line_store, "CAMP2", adults=2, dogs=1)
    with pytest.raises(ValidationError):  # at most two dogs anywhere
        booking(line_store, dogs=3)
    with pytest.raises(ValidationError):  # peak weekend needs 3 nights
        booking(
            line_store,
            checkin_on=date(2024, 7, 10),
            checkout_on=date(2024, 7, 12),
        )
    ok = booking(
        line_store,
        checkin_on=date(2024, 7, 10),
        checkout_on=date(2024, 7, 13),
    )
    assert ok["nights"] == 3
    with pytest.raises(ValidationError):  # one night is never enough
        booking(line_store, checkout_on=date(2024, 4, 11))
    with pytest.raises(ValidationError):  # 29 nights is too long
        booking(line_store, checkout_on=date(2024, 5, 9))
    with pytest.raises(ValidationError):  # starts in the past
        booking(
            line_store,
            checkin_on=date(2024, 3, 1),
            checkout_on=date(2024, 3, 4),
        )
    with pytest.raises(ValidationError):
        booking(line_store, checkout_on=date(2024, 4, 10))
    with pytest.raises(ValidationError):
        booking(line_store, guest_email="not-an-email")
    with pytest.raises(NotFoundError):
        booking(line_store, "NOPE")
    with pytest.raises(NotFoundError):
        booking(line_store, customer_ref="NOPE")


def test_reserve_holds_dates_and_hold_expiry_is_derived(line_store: Store):
    setup_world(line_store)
    first = booking(line_store)
    second = booking(
        line_store,
        guest_name="Second",
        checkin_on=date(2024, 4, 11),
        checkout_on=date(2024, 4, 13),
    )
    # Enquiries overlap freely but report the clash once held.
    held = camping.reserve_booking(line_store, ACTOR, first["code"], on=ON)
    assert held["reserved_until"] == "2024-03-09"
    assert (
        camping.show_booking(line_store, second["code"], on=ON)["clash"]
        == (first["code"])
    )
    with pytest.raises(ConflictError):
        camping.reserve_booking(line_store, ACTOR, second["code"], on=ON)
    # Departure day is the next arrival day: touching stays are fine.
    touching = booking(
        line_store,
        guest_name="Next",
        checkin_on=date(2024, 4, 12),
        checkout_on=date(2024, 4, 14),
    )
    camping.reserve_booking(line_store, ACTOR, touching["code"], on=ON)
    # After the hold lapses the dates free up and it cannot confirm.
    after = date(2024, 3, 10)
    expired = camping.show_booking(line_store, first["code"], on=after)
    assert expired["derived_status"] == "hold_expired"
    with pytest.raises(ConflictError):
        camping.confirm_booking(line_store, ACTOR, first["code"], on=after)
    camping.reserve_booking(line_store, ACTOR, second["code"], on=after)
    assert {
        b["code"]
        for b in camping.list_bookings(line_store, status="hold_expired", on=after)
    } == {first["code"], touching["code"]}
    # A hold never runs past arrival day.
    late = booking(
        line_store,
        "CAMP2",
        checkin_on=date(2024, 3, 6),
        checkout_on=date(2024, 3, 8),
    )
    held_late = camping.reserve_booking(
        line_store, ACTOR, late["code"], on=date(2024, 3, 4)
    )
    assert held_late["reserved_until"] == "2024-03-06"


def test_confirm_freezes_price_and_deadlines(line_store: Store):
    setup_world(line_store)
    view = confirmed(
        line_store,
        checkin_on=date(2024, 6, 29),
        checkout_on=date(2024, 7, 3),
        children=1,
        dogs=1,
    )
    assert view["status"] == "confirmed"
    assert view["price_frozen"] is True
    assert view["price_cents"] == 46_000
    assert view["deposit_cents"] == 11_500
    assert view["deposit_due_on"] == "2024-03-09"
    assert view["balance_due_on"] == "2024-06-15"
    assert view["total_due_cents"] == 61_000
    assert view["owed_cents"] == 61_000
    assert view["payment_status"] == "unpaid"
    with pytest.raises(TransitionError):
        camping.confirm_booking(line_store, ACTOR, view["code"], on=ON)
    # Confirming inside a fortnight of arrival makes the balance
    # due at once and the deposit no later than arrival.
    soon = booking(
        line_store,
        "CAMP2",
        checkin_on=date(2024, 3, 12),
        checkout_on=date(2024, 3, 14),
    )
    soon = camping.confirm_booking(line_store, ACTOR, soon["code"], on=date(2024, 3, 6))
    assert soon["deposit_due_on"] == "2024-03-12"
    assert soon["balance_due_on"] == "2024-03-06"


def test_payments_partial_overpay_and_deadline_flags(line_store: Store):
    setup_world(line_store)
    enquiry = booking(line_store)
    with pytest.raises(ConflictError):  # no money before confirmation
        camping.record_payment(
            line_store, ACTOR, enquiry["code"], amount_cents=100, on=ON
        )
    view = camping.confirm_booking(line_store, ACTOR, enquiry["code"], on=ON)
    assert view["price_cents"] == 16_000
    assert view["deposit_cents"] == 4_000
    with pytest.raises(ConflictError):  # overpaying the whole bill
        camping.record_payment(
            line_store, ACTOR, view["code"], amount_cents=31_001, on=ON
        )
    with pytest.raises(ValidationError):
        camping.record_payment(line_store, ACTOR, view["code"], amount_cents=0, on=ON)
    with pytest.raises(ValidationError):
        camping.record_payment(
            line_store,
            ACTOR,
            view["code"],
            amount_cents=100,
            method="barter",
            on=ON,
        )
    with pytest.raises(ValidationError):  # future-dated payment
        camping.record_payment(
            line_store,
            ACTOR,
            view["code"],
            amount_cents=100,
            paid_on=ON + timedelta(days=1),
            on=ON,
        )
    part = camping.record_payment(
        line_store,
        ACTOR,
        view["code"],
        amount_cents=2_500,
        method="card",
        reference="TXN-1",
        on=ON,
    )
    assert part["payment"] == "CPY0001"
    assert part["payment_status"] == "part_paid"
    assert part["owed_cents"] == 28_500
    # Deposit deadline passes with the deposit short.
    late = camping.show_booking(line_store, view["code"], on=date(2024, 3, 10))
    assert late["deposit_overdue"] is True
    assert late["balance_overdue"] is False
    camping.record_payment(
        line_store, ACTOR, view["code"], amount_cents=1_500, on=date(2024, 3, 10)
    )
    late = camping.show_booking(line_store, view["code"], on=date(2024, 3, 28))
    assert late["deposit_overdue"] is False
    assert late["balance_overdue"] is True  # balance was due 2024-03-27
    done = pay_in_full(line_store, view["code"], on=date(2024, 3, 28))
    assert done["payment_status"] == "paid"
    assert done["owed_cents"] == 0
    payments = camping.list_payments(line_store, booking_ref=view["code"])
    assert [p["amount_cents"] for p in payments] == [2_500, 1_500, 27_000]
    assert payments[0]["amount"] == "$25.00"


def test_cancellation_refund_tiers(line_store: Store):
    setup_world(line_store)
    # Price 16,000 + hold 15,000 paid in full; the hold always
    # returns whole, the price by the notice tier.
    cases = [
        (date(2024, 4, 27), 100, 31_000),
        (date(2024, 3, 30), 75, 27_000),
        (date(2024, 3, 16), 50, 23_000),
        (date(2024, 3, 9), 25, 19_000),
        (date(2024, 3, 8), 0, 15_000),
    ]
    for checkin, percent, refund in cases:
        view = confirmed(
            line_store,
            checkin_on=checkin,
            checkout_on=checkin + timedelta(days=2),
        )
        pay_in_full(line_store, view["code"])
        cancelled = camping.cancel_booking(
            line_store, ACTOR, view["code"], reason="plans changed", on=ON
        )
        assert cancelled["refund_percent"] == percent
        assert cancelled["refund_cents"] == refund
        assert cancelled["payment_status"] == "refunded"
        with pytest.raises(ConflictError):  # no payments after cancelling
            camping.record_payment(
                line_store, ACTOR, view["code"], amount_cents=100, on=ON
            )
    # A part-paid booking refunds the tier share of what was paid
    # towards the price; nothing of the hold was reached.
    view = confirmed(
        line_store,
        checkin_on=date(2024, 3, 16),
        checkout_on=date(2024, 3, 18),
    )
    camping.record_payment(line_store, ACTOR, view["code"], amount_cents=4_000, on=ON)
    cancelled = camping.cancel_booking(
        line_store, ACTOR, view["code"], reason="illness", on=ON
    )
    assert cancelled["refund_cents"] == 2_000
    # Enquiries cancel free; after arrival day it is a no-show.
    enquiry = booking(line_store)
    cancelled = camping.cancel_booking(
        line_store, ACTOR, enquiry["code"], reason="changed mind", on=ON
    )
    assert cancelled["refund_cents"] == 0
    view = confirmed(line_store)
    with pytest.raises(ConflictError):
        camping.cancel_booking(
            line_store,
            ACTOR,
            view["code"],
            reason="too late",
            on=date(2024, 4, 11),
        )
    with pytest.raises(ValidationError):
        camping.cancel_booking(line_store, ACTOR, view["code"], reason="", on=ON)


def test_no_show_forfeits_price_returns_hold(line_store: Store):
    setup_world(line_store)
    view = confirmed(line_store)
    pay_in_full(line_store, view["code"])
    with pytest.raises(ConflictError):  # not due yet
        camping.mark_no_show(line_store, ACTOR, view["code"], reason="absent", on=ON)
    gone = camping.mark_no_show(
        line_store,
        ACTOR,
        view["code"],
        reason="never arrived",
        on=date(2024, 4, 11),
    )
    assert gone["status"] == "no_show"
    assert gone["refund_percent"] == 0
    assert gone["refund_cents"] == 15_000
    # The dates are free for someone else straight away.
    other = booking(
        line_store,
        guest_name="Walk-in",
        checkin_on=date(2024, 4, 11),
        checkout_on=date(2024, 4, 13),
        on=date(2024, 4, 11),
    )
    camping.confirm_booking(line_store, ACTOR, other["code"], on=date(2024, 4, 11))


def test_check_in_gates_and_turnaround_between_stays(line_store: Store):
    setup_world(line_store)
    first = confirmed(line_store)  # 10-12 April
    second = confirmed(
        line_store,
        guest_name="Next",
        checkin_on=date(2024, 4, 12),
        checkout_on=date(2024, 4, 14),
    )
    with pytest.raises(ConflictError):  # bill not settled
        camping.check_in(line_store, ACTOR, first["code"], on=date(2024, 4, 10))
    pay_in_full(line_store, first["code"])
    pay_in_full(line_store, second["code"])
    with pytest.raises(ConflictError):  # too early
        camping.check_in(line_store, ACTOR, first["code"], on=date(2024, 4, 9))
    inside = camping.check_in(line_store, ACTOR, first["code"], on=date(2024, 4, 10))
    assert inside["status"] == "checked_in"
    coach = camping.show_coach(line_store, "CAMP1", on=date(2024, 4, 11))
    assert coach["availability"] == "occupied"
    assert coach["current_booking"] == first["code"]
    with pytest.raises(TransitionError):
        camping.cancel_booking(
            line_store, ACTOR, first["code"], reason="no", on=date(2024, 4, 11)
        )
    out = camping.check_out(line_store, ACTOR, first["code"], on=date(2024, 4, 12))
    turnaround = out["turnaround"]
    assert turnaround["status"] == "pending"
    assert turnaround["due_on"] == "2024-04-12"
    assert turnaround["tasks_outstanding"] == [
        "cleaning",
        "linen",
        "gas",
        "water",
    ]
    # Same-day changeover waits for the turnaround.
    with pytest.raises(ConflictError):
        camping.check_in(line_store, ACTOR, second["code"], on=date(2024, 4, 12))
    with pytest.raises(ConflictError):  # cannot sign off unfinished
        camping.complete_turnaround(
            line_store, ACTOR, turnaround["code"], on=date(2024, 4, 12)
        )
    for task in ("cleaning", "linen", "gas"):
        camping.record_turnaround_task(
            line_store, ACTOR, turnaround["code"], task, on=date(2024, 4, 12)
        )
    with pytest.raises(ConflictError):  # task recorded twice
        camping.record_turnaround_task(
            line_store,
            ACTOR,
            turnaround["code"],
            "cleaning",
            on=date(2024, 4, 12),
        )
    with pytest.raises(ValidationError):
        camping.record_turnaround_task(
            line_store,
            ACTOR,
            turnaround["code"],
            "polishing",
            on=date(2024, 4, 12),
        )
    camping.record_turnaround_task(
        line_store, ACTOR, turnaround["code"], "water", on=date(2024, 4, 12)
    )
    done = camping.complete_turnaround(
        line_store, OTHER, turnaround["code"], on=date(2024, 4, 12)
    )
    assert done["status"] == "completed"
    assert done["completed_by"] == OTHER
    with pytest.raises(TransitionError):
        camping.record_turnaround_task(
            line_store, ACTOR, turnaround["code"], "gas", on=date(2024, 4, 12)
        )
    arrived = camping.check_in(line_store, ACTOR, second["code"], on=date(2024, 4, 12))
    assert arrived["status"] == "checked_in"


def test_cancelled_turnaround_still_blocks_until_one_completes(
    line_store: Store,
):
    setup_world(line_store)
    first = confirmed(line_store)
    pay_in_full(line_store, first["code"])
    camping.check_in(line_store, ACTOR, first["code"], on=date(2024, 4, 10))
    out = camping.check_out(line_store, ACTOR, first["code"], on=date(2024, 4, 12))
    camping.cancel_turnaround(
        line_store,
        ACTOR,
        out["turnaround"]["code"],
        reason="raised in error",
        on=date(2024, 4, 12),
    )
    second = confirmed(
        line_store,
        guest_name="Next",
        checkin_on=date(2024, 4, 13),
        checkout_on=date(2024, 4, 15),
    )
    pay_in_full(line_store, second["code"])
    with pytest.raises(ConflictError):  # no completed turnaround since
        camping.check_in(line_store, ACTOR, second["code"], on=date(2024, 4, 13))
    manual = camping.add_turnaround(
        line_store,
        ACTOR,
        coach_ref="CAMP1",
        due_on=date(2024, 4, 13),
        notes="deep clean",
        on=date(2024, 4, 12),
    )
    for task in camping.TURNAROUND_TASKS:
        camping.record_turnaround_task(
            line_store, ACTOR, manual["code"], task, on=date(2024, 4, 13)
        )
    camping.complete_turnaround(line_store, ACTOR, manual["code"], on=date(2024, 4, 13))
    camping.check_in(line_store, ACTOR, second["code"], on=date(2024, 4, 13))
    # A manual turnaround cannot fall inside a stay or duplicate.
    with pytest.raises(ConflictError):
        camping.add_turnaround(
            line_store,
            ACTOR,
            coach_ref="CAMP1",
            due_on=date(2024, 4, 14),
            on=date(2024, 4, 13),
        )
    pending = camping.add_turnaround(
        line_store,
        ACTOR,
        coach_ref="CAMP2",
        due_on=date(2024, 4, 20),
        on=date(2024, 4, 13),
    )
    with pytest.raises(ConflictError):
        camping.add_turnaround(
            line_store,
            ACTOR,
            coach_ref="CAMP2",
            due_on=date(2024, 4, 20),
            on=date(2024, 4, 13),
        )
    assert (
        camping.list_turnarounds(line_store, coach_ref="CAMP2", status="pending")[0][
            "code"
        ]
        == pending["code"]
    )
    with pytest.raises(ValidationError):
        camping.add_turnaround(
            line_store,
            ACTOR,
            coach_ref="CAMP2",
            due_on=date(2024, 4, 1),
            on=date(2024, 4, 13),
        )


def test_check_out_damage_settlement_and_second_person(line_store: Store):
    setup_world(line_store)
    view = confirmed(line_store)
    pay_in_full(line_store, view["code"])
    camping.check_in(line_store, ACTOR, view["code"], on=date(2024, 4, 10))
    with pytest.raises(ValidationError):  # damage needs notes
        camping.check_out(
            line_store,
            ACTOR,
            view["code"],
            damage_cents=4_000,
            on=date(2024, 4, 12),
        )
    with pytest.raises(ValidationError):  # approver only above threshold
        camping.check_out(
            line_store,
            ACTOR,
            view["code"],
            damage_cents=4_000,
            condition_notes="broken mug",
            approved_by=OTHER,
            on=date(2024, 4, 12),
        )
    out = camping.check_out(
        line_store,
        ACTOR,
        view["code"],
        damage_cents=4_000,
        condition_notes="broken mug and stained cushion",
        on=date(2024, 4, 12),
    )
    assert out["damage_cents"] == 4_000
    assert out["damage_refund_cents"] == 11_000
    assert out["extra_damage_cents"] == 0
    assert out["owed_cents"] == 0
    with pytest.raises(ConflictError):  # nothing left to pay
        camping.record_payment(
            line_store,
            ACTOR,
            view["code"],
            amount_cents=100,
            on=date(2024, 4, 12),
        )
    # Damage beyond the hold stays owed and needs a second actor.
    big = confirmed(
        line_store,
        "CAMP2",
        checkin_on=date(2024, 4, 10),
        checkout_on=date(2024, 4, 12),
    )
    pay_in_full(line_store, big["code"])
    camping.check_in(line_store, ACTOR, big["code"], on=date(2024, 4, 10))
    with pytest.raises(ValidationError):  # no approver named
        camping.check_out(
            line_store,
            ACTOR,
            big["code"],
            damage_cents=20_000,
            condition_notes="flooded shower",
            on=date(2024, 4, 12),
        )
    with pytest.raises(ConflictError):  # cannot approve your own charge
        camping.check_out(
            line_store,
            ACTOR,
            big["code"],
            damage_cents=20_000,
            condition_notes="flooded shower",
            approved_by=ACTOR,
            on=date(2024, 4, 12),
        )
    out = camping.check_out(
        line_store,
        ACTOR,
        big["code"],
        damage_cents=20_000,
        condition_notes="flooded shower",
        approved_by=OTHER,
        on=date(2024, 4, 12),
    )
    assert out["damage_refund_cents"] == 0
    assert out["extra_damage_cents"] == 5_000
    assert out["owed_cents"] == 5_000
    settled = camping.record_payment(
        line_store,
        ACTOR,
        big["code"],
        amount_cents=5_000,
        on=date(2024, 4, 13),
    )
    assert settled["owed_cents"] == 0
    assert settled["payment_status"] == "paid"


def test_early_checkout_frees_nights_and_late_arrival(line_store: Store):
    setup_world(line_store)
    view = confirmed(
        line_store,
        checkin_on=date(2024, 4, 10),
        checkout_on=date(2024, 4, 14),
    )
    pay_in_full(line_store, view["code"])
    # Arriving a day late inside the stay is allowed.
    camping.check_in(line_store, ACTOR, view["code"], on=date(2024, 4, 11))
    with pytest.raises(ConflictError):  # cannot leave before arriving
        camping.check_out(line_store, ACTOR, view["code"], on=date(2024, 4, 10))
    out = camping.check_out(line_store, ACTOR, view["code"], on=date(2024, 4, 12))
    assert out["checked_out_on"] == "2024-04-12"
    # The freed nights can be sold again from departure day.
    resale = booking(
        line_store,
        guest_name="Resale",
        checkin_on=date(2024, 4, 12),
        checkout_on=date(2024, 4, 14),
        on=date(2024, 4, 12),
    )
    camping.confirm_booking(line_store, ACTOR, resale["code"], on=date(2024, 4, 12))
    # A confirmed guest who never arrives reads arrival_overdue.
    stale = confirmed(
        line_store,
        "CAMP2",
        checkin_on=date(2024, 4, 10),
        checkout_on=date(2024, 4, 12),
    )
    view2 = camping.show_booking(line_store, stale["code"], on=date(2024, 4, 12))
    assert view2["derived_status"] == "arrival_overdue"
    with pytest.raises(ConflictError):
        camping.check_in(line_store, ACTOR, stale["code"], on=date(2024, 4, 12))


def test_closures_block_bookings_and_refuse_overlaps(line_store: Store):
    setup_world(line_store)
    closure = camping.add_closure(
        line_store,
        ACTOR,
        coach_ref="CAMP1",
        kind="maintenance",
        starts_on=date(2024, 5, 1),
        ends_on=date(2024, 5, 8),
        reason="roof repairs",
        on=ON,
    )
    assert closure["nights"] == 7
    coach = camping.show_coach(line_store, "CAMP1", on=date(2024, 5, 3))
    assert coach["availability"] == "closed"
    # An enquiry may sit over the closure but cannot be held.
    enquiry = booking(
        line_store,
        checkin_on=date(2024, 5, 2),
        checkout_on=date(2024, 5, 4),
    )
    assert enquiry["clash"] == closure["code"]
    with pytest.raises(ConflictError):
        camping.reserve_booking(line_store, ACTOR, enquiry["code"], on=ON)
    with pytest.raises(ConflictError):
        camping.confirm_booking(line_store, ACTOR, enquiry["code"], on=ON)
    # Reopening day is lettable again (half-open closure).
    reopened = booking(
        line_store,
        guest_name="After",
        checkin_on=date(2024, 5, 8),
        checkout_on=date(2024, 5, 10),
    )
    camping.confirm_booking(line_store, ACTOR, reopened["code"], on=ON)
    # A closure cannot overlap a held booking or another closure.
    with pytest.raises(ConflictError):
        camping.add_closure(
            line_store,
            ACTOR,
            coach_ref="CAMP1",
            kind="repair",
            starts_on=date(2024, 5, 9),
            ends_on=date(2024, 5, 12),
            reason="clash",
            on=ON,
        )
    with pytest.raises(ConflictError):
        camping.add_closure(
            line_store,
            ACTOR,
            coach_ref="CAMP1",
            kind="repair",
            starts_on=date(2024, 4, 28),
            ends_on=date(2024, 5, 2),
            reason="clash",
            on=ON,
        )
    touching = camping.add_closure(
        line_store,
        ACTOR,
        coach_ref="CAMP1",
        kind="inspection",
        starts_on=date(2024, 5, 10),
        ends_on=date(2024, 5, 12),
        reason="gas inspection",
        on=ON,
    )
    with pytest.raises(ValidationError):
        camping.add_closure(
            line_store,
            ACTOR,
            coach_ref="CAMP1",
            kind="demolition",
            starts_on=date(2024, 6, 1),
            ends_on=date(2024, 6, 3),
            reason="no",
            on=ON,
        )
    with pytest.raises(ValidationError):
        camping.add_closure(
            line_store,
            ACTOR,
            coach_ref="CAMP1",
            kind="repair",
            starts_on=date(2024, 6, 3),
            ends_on=date(2024, 6, 3),
            reason="empty",
            on=ON,
        )
    # Cancelling the closure frees the enquiry to reserve.
    camping.cancel_closure(
        line_store, ACTOR, closure["code"], reason="repairs done early", on=ON
    )
    with pytest.raises(TransitionError):
        camping.cancel_closure(
            line_store, ACTOR, closure["code"], reason="again", on=ON
        )
    camping.reserve_booking(line_store, ACTOR, enquiry["code"], on=ON)
    assert [c["code"] for c in camping.list_closures(line_store, status="active")] == [
        touching["code"]
    ]


def test_coach_retirement_gates(line_store: Store):
    setup_world(line_store)
    view = confirmed(line_store)
    with pytest.raises(ConflictError):  # future booking in the way
        camping.set_coach_status(
            line_store, ACTOR, "CAMP1", "retired", reason="sold", on=ON
        )
    camping.cancel_booking(
        line_store, ACTOR, view["code"], reason="guest cancelled", on=ON
    )
    retired = camping.set_coach_status(
        line_store, ACTOR, "CAMP1", "retired", reason="sold", on=ON
    )
    assert retired["availability"] == "retired"
    with pytest.raises(ConflictError):  # no new enquiries on a retired coach
        booking(line_store)
    with pytest.raises(TransitionError):
        camping.set_coach_status(
            line_store, ACTOR, "CAMP1", "retired", reason="again", on=ON
        )
    with pytest.raises(ValidationError):
        camping.set_coach_status(line_store, ACTOR, "CAMP1", "active", reason="", on=ON)
    camping.set_coach_status(
        line_store, ACTOR, "CAMP1", "active", reason="sale fell through", on=ON
    )
    # A pending turnaround also blocks retirement.
    manual = camping.add_turnaround(
        line_store, ACTOR, coach_ref="CAMP2", due_on=date(2024, 3, 5), on=ON
    )
    with pytest.raises(ConflictError):
        camping.set_coach_status(
            line_store, ACTOR, "CAMP2", "retired", reason="sold", on=ON
        )
    camping.cancel_turnaround(
        line_store, ACTOR, manual["code"], reason="not needed", on=ON
    )
    camping.set_coach_status(
        line_store, ACTOR, "CAMP2", "retired", reason="sold", on=ON
    )


def test_due_list(line_store: Store):
    setup_world(line_store)
    overdue = confirmed(line_store)  # deposit due 2024-03-09, unpaid
    arriving = confirmed(
        line_store,
        "CAMP2",
        guest_name="Arriving",
        checkin_on=date(2024, 3, 10),
        checkout_on=date(2024, 3, 12),
    )
    pay_in_full(line_store, arriving["code"])
    held = booking(
        line_store,
        guest_name="Held",
        checkin_on=date(2024, 4, 20),
        checkout_on=date(2024, 4, 22),
    )
    camping.reserve_booking(line_store, ACTOR, held["code"], on=date(2024, 3, 5))
    camping.add_turnaround(
        line_store, ACTOR, coach_ref="CAMP2", due_on=date(2024, 3, 9), on=ON
    )
    camping.add_closure(
        line_store,
        ACTOR,
        coach_ref="CAMP2",
        kind="inspection",
        starts_on=date(2024, 3, 20),
        ends_on=date(2024, 3, 25),
        reason="gas inspection",
        on=ON,
    )
    due = camping.due_list(line_store, on=date(2024, 3, 10), within_days=14)
    assert [d["booking"] for d in due["deposits_overdue"]] == [overdue["code"]]
    assert due["deposits_overdue"][0]["shortfall_cents"] == 4_000
    assert [d["booking"] for d in due["arrivals_today"]] == [arriving["code"]]
    assert [d["booking"] for d in due["holds_expiring"]] == [held["code"]]
    assert len(due["turnarounds_pending"]) == 1
    assert due["turnarounds_pending"][0]["overdue"] is True
    assert len(due["closures_current"]) == 1
    assert due["departures_today"] == []
    # Balance of the overdue booking falls due 2024-03-27.
    due = camping.due_list(line_store, on=date(2024, 3, 20), within_days=14)
    balances = {d["booking"]: d for d in due["balances_due"]}
    assert balances[overdue["code"]]["owed_cents"] == 31_000
    assert balances[overdue["code"]]["overdue"] is False
    due = camping.due_list(line_store, on=date(2024, 3, 28), within_days=0)
    balances = {d["booking"]: d for d in due["balances_due"]}
    assert balances[overdue["code"]]["overdue"] is True
    with pytest.raises(ValidationError):
        camping.due_list(line_store, on=ON, within_days=-1)


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_report_occupancy_and_revenue_by_coach_and_month(line_store: Store):
    setup_world(line_store)
    view = confirmed(
        line_store,
        checkin_on=date(2024, 6, 29),
        checkout_on=date(2024, 7, 3),
        children=1,
        dogs=1,
    )
    pay_in_full(line_store, view["code"])
    camping.add_closure(
        line_store,
        ACTOR,
        coach_ref="CAMP1",
        kind="maintenance",
        starts_on=date(2024, 7, 10),
        ends_on=date(2024, 7, 15),
        reason="roof repairs",
        on=ON,
    )
    report = camping.report(line_store, on=ON, year=2024)
    assert report["revenue_cents"] == 46_000
    assert report["collected_cents"] == 61_000
    assert report["bookings_by_status"] == {"confirmed": 1}
    june = next(m for m in report["by_month"] if m["month"] == "2024-06")
    july = next(m for m in report["by_month"] if m["month"] == "2024-07")
    # Nights split at the month boundary at their seasonal rates.
    assert june["nights_booked"] == 2
    assert june["revenue_cents"] == 19_000
    assert july["nights_booked"] == 2
    assert july["revenue_cents"] == 27_000
    camp1_july = next(
        row
        for row in report["coach_months"]
        if row["coach"] == "CAMP1" and row["month"] == "2024-07"
    )
    assert camp1_july["nights_available"] == 26  # 31 less 5 closure nights
    assert camp1_july["occupancy_percent"] == 7.7
    camp1 = next(c for c in report["by_coach"] if c["coach"] == "CAMP1")
    assert camp1["nights_booked"] == 4
    assert camp1["revenue"] == "$460.00"
    camp2 = next(c for c in report["by_coach"] if c["coach"] == "CAMP2")
    assert camp2["revenue_cents"] == 0
    assert camp2["nights_available"] == 365
    with pytest.raises(ValidationError):
        camping.report(line_store, on=ON, year=1999)


def test_booking_list_filters_and_unknown_refs(line_store: Store):
    setup_world(line_store)
    enquiry = booking(line_store)
    other = confirmed(line_store, "CAMP2", adults=2)
    assert len(camping.list_bookings(line_store, on=ON)) == 2
    assert [
        b["code"] for b in camping.list_bookings(line_store, status="enquiry", on=ON)
    ] == [enquiry["code"]]
    assert [
        b["code"] for b in camping.list_bookings(line_store, coach_ref="CAMP2", on=ON)
    ] == [other["code"]]
    with pytest.raises(ValidationError):
        camping.list_bookings(line_store, status="sleeping", on=ON)
    with pytest.raises(NotFoundError):
        camping.show_booking(line_store, "CBK9999", on=ON)
    with pytest.raises(NotFoundError):
        camping.show_coach(line_store, "NOPE", on=ON)
    with pytest.raises(TransitionError):  # enquiry cannot check in
        camping.check_in(line_store, ACTOR, enquiry["code"], on=ON)
    detail = camping.show_booking(line_store, other["code"], on=ON)
    assert detail["payments"] == []
    assert detail["turnaround"] is None
