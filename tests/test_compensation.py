from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import actuals, compensation, tickets, trains
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

# Booked 10:00 -> 11:00 (plan_train); fare 1800, party of two = 3600.
BOOKED_ARRIVE = 660


def paid_booking(store: Store, party: int = 2) -> dict:
    booking = book(store, party=party)
    return tickets.set_booking_status(store, ACTOR, booking["reference"], "paid", on=ON)


def run_late(store: Store, delay_min: int) -> None:
    trains.set_service_status(store, ACTOR, "2A01", "confirmed", on=ON)
    actuals.record_actual(
        store,
        ACTOR,
        "2A01",
        on=ON,
        actual_depart_min=600,
        actual_arrive_min=BOOKED_ARRIVE + delay_min,
    )


def test_tiers_and_rounding() -> None:
    assert compensation.percent_for_delay(0) == 0
    assert compensation.percent_for_delay(29) == 0
    assert compensation.percent_for_delay(30) == 25
    assert compensation.percent_for_delay(59) == 25
    assert compensation.percent_for_delay(60) == 50
    assert compensation.percent_for_delay(119) == 50
    assert compensation.percent_for_delay(120) == 100
    assert compensation.amount_for(3600, 25) == 900
    assert compensation.amount_for(1050, 25) == 263  # 262.5 rounds up


def test_check_and_claim_lifecycle(line_store: Store) -> None:
    setup_train(line_store)
    booking = paid_booking(line_store)
    # No actual yet: quoted as a problem, not an error.
    check = compensation.check_booking(
        line_store, booking["reference"], on=ON + timedelta(days=1)
    )
    assert check["eligible"] is False
    assert "no actual" in check["problems"][0]
    with pytest.raises(ConflictError, match="no actual"):
        compensation.submit_claim(
            line_store, ACTOR, booking["reference"], on=ON + timedelta(days=1)
        )
    run_late(line_store, 45)
    check = compensation.check_booking(
        line_store, booking["reference"], on=ON + timedelta(days=2)
    )
    assert check["eligible"] is True
    assert check["delay_min"] == 45 and check["percent"] == 25
    assert check["basis_cents"] == 3600 and check["amount_cents"] == 900
    assert check["claim_deadline"] == (ON + timedelta(days=28)).isoformat()
    claim = compensation.submit_claim(
        line_store, ACTOR, booking["reference"], on=ON + timedelta(days=2)
    )
    assert claim["code"] == "CLM0001"
    assert claim["status"] == "submitted"
    assert claim["claimant_name"] == "Sam"  # defaults to the customer
    assert claim["amount"] == "$9.00"
    # One live claim per booking.
    with pytest.raises(ConflictError, match="already has claim CLM0001"):
        compensation.submit_claim(
            line_store, ACTOR, booking["reference"], on=ON + timedelta(days=3)
        )
    # Payment before approval is an illegal transition.
    with pytest.raises(TransitionError):
        compensation.pay_claim(
            line_store, ACTOR, "CLM0001", method="card", on=ON + timedelta(days=3)
        )
    approved = compensation.approve_claim(
        line_store, ACTOR, "CLM0001", on=ON + timedelta(days=4)
    )
    assert approved["status"] == "approved"
    assert approved["amount_cents"] == 900
    assert approved["decided_by"] == ACTOR
    with pytest.raises(ValidationError, match="payment method"):
        compensation.pay_claim(
            line_store, ACTOR, "CLM0001", method="cheque", on=ON + timedelta(days=5)
        )
    paid = compensation.pay_claim(
        line_store, ACTOR, "CLM0001", method="card", on=ON + timedelta(days=5)
    )
    assert paid["status"] == "paid" and paid["payment_method"] == "card"
    assert compensation.show_claim(line_store, "clm0001")["status"] == "paid"
    assert [c["code"] for c in compensation.list_claims(line_store)] == ["CLM0001"]
    assert compensation.list_claims(line_store, status="submitted") == []
    with pytest.raises(ValidationError, match="unknown claim status"):
        compensation.list_claims(line_store, status="pending")
    with pytest.raises(NotFoundError):
        compensation.show_claim(line_store, "CLM9999")


def test_ineligible_bookings(line_store: Store) -> None:
    setup_train(line_store)
    unpaid = book(line_store, customer="Jo")
    paid = paid_booking(line_store)
    run_late(line_store, 130)  # two hours: whole fare, if paid
    check = compensation.check_booking(
        line_store, unpaid["reference"], on=ON + timedelta(days=1)
    )
    assert check["percent"] == 100
    assert any("unpaid" in p for p in check["problems"])
    # Before travel and after the window are both refused.
    early = compensation.check_booking(
        line_store, paid["reference"], on=ON - timedelta(days=1)
    )
    assert any("cannot precede travel" in p for p in early["problems"])
    late = compensation.check_booking(
        line_store, paid["reference"], on=ON + timedelta(days=29)
    )
    assert any("window closed" in p for p in late["problems"])
    edge = compensation.check_booking(
        line_store, paid["reference"], on=ON + timedelta(days=28)
    )
    assert edge["eligible"] is True  # the 28th day still counts
    # A cancelled booking takes the refund route.
    tickets.set_booking_status(line_store, ACTOR, paid["reference"], "cancelled", on=ON)
    check = compensation.check_booking(
        line_store, paid["reference"], on=ON + timedelta(days=1)
    )
    assert any("refund route" in p for p in check["problems"])


def test_on_time_and_small_delay_owe_nothing(line_store: Store) -> None:
    setup_train(line_store)
    booking = paid_booking(line_store)
    run_late(line_store, 20)
    check = compensation.check_booking(
        line_store, booking["reference"], on=ON + timedelta(days=1)
    )
    assert check["eligible"] is False
    assert check["amount_cents"] == 0
    assert any("starts at 30" in p for p in check["problems"])


def test_cancelled_service_owes_whole_fare(line_store: Store) -> None:
    setup_train(line_store)
    booking = paid_booking(line_store)
    trains.set_service_status(line_store, ACTOR, "2A01", "confirmed", on=ON)
    actuals.record_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        outcome="cancelled",
        reason_code="locomotive_failure",
    )
    claim = compensation.submit_claim(
        line_store, ACTOR, booking["reference"], on=ON + timedelta(days=1)
    )
    assert claim["outcome"] == "cancelled"
    assert claim["delay_min"] is None
    assert claim["percent"] == 100 and claim["amount_cents"] == 3600


def test_part_cancelled_owes_whole_fare(line_store: Store) -> None:
    setup_train(line_store)
    booking = paid_booking(line_store)
    trains.set_service_status(line_store, ACTOR, "2A01", "confirmed", on=ON)
    actuals.record_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        outcome="part_cancelled",
        actual_depart_min=605,
        reason_code="infrastructure",
    )
    check = compensation.check_booking(
        line_store, booking["reference"], on=ON + timedelta(days=1)
    )
    assert check["eligible"] is True and check["percent"] == 100


def test_rejection_allows_resubmission(line_store: Store) -> None:
    setup_train(line_store)
    booking = paid_booking(line_store)
    run_late(line_store, 70)
    claim = compensation.submit_claim(
        line_store, ACTOR, booking["reference"], on=ON + timedelta(days=1)
    )
    assert claim["percent"] == 50 and claim["amount_cents"] == 1800
    with pytest.raises(ValidationError, match="rejection reason"):
        compensation.reject_claim(
            line_store, ACTOR, claim["code"], reason=" ", on=ON + timedelta(days=2)
        )
    rejected = compensation.reject_claim(
        line_store,
        ACTOR,
        claim["code"],
        reason="ticket not presented",
        on=ON + timedelta(days=2),
    )
    assert rejected["status"] == "rejected"
    again = compensation.submit_claim(
        line_store,
        ACTOR,
        booking["reference"],
        claimant_name="Sam Again",
        contact="sam@example.org",
        on=ON + timedelta(days=3),
    )
    assert again["code"] == "CLM0002"
    assert again["claimant_name"] == "Sam Again"
    assert again["contact"] == "sam@example.org"


def test_approval_rederives_from_amended_actual(line_store: Store) -> None:
    setup_train(line_store)
    booking = paid_booking(line_store)
    run_late(line_store, 45)  # 25% at submission
    claim = compensation.submit_claim(
        line_store, ACTOR, booking["reference"], on=ON + timedelta(days=1)
    )
    assert claim["amount_cents"] == 900
    # The record is corrected: it was 65 late, not 45.
    actuals.amend_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        actual_arrive_min=BOOKED_ARRIVE + 65,
        reason="signal box log checked",
    )
    approved = compensation.approve_claim(
        line_store, ACTOR, claim["code"], on=ON + timedelta(days=20)
    )
    assert approved["percent"] == 50 and approved["amount_cents"] == 1800
    assert approved["delay_min"] == 65


def test_approval_refused_when_nothing_owed(line_store: Store) -> None:
    setup_train(line_store)
    booking = paid_booking(line_store)
    run_late(line_store, 45)
    claim = compensation.submit_claim(
        line_store, ACTOR, booking["reference"], on=ON + timedelta(days=1)
    )
    actuals.amend_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        actual_arrive_min=BOOKED_ARRIVE + 10,
        reason="clock error at Cinderford",
    )
    with pytest.raises(ConflictError, match="no longer payable"):
        compensation.approve_claim(
            line_store, ACTOR, claim["code"], on=ON + timedelta(days=2)
        )
    rejected = compensation.reject_claim(
        line_store,
        ACTOR,
        claim["code"],
        reason="train ran within tolerance",
        on=ON + timedelta(days=2),
    )
    assert rejected["status"] == "rejected"


def test_decision_due_and_report(line_store: Store) -> None:
    setup_train(line_store)
    first = paid_booking(line_store)
    second = paid_booking(line_store)
    run_late(line_store, 45)
    compensation.submit_claim(
        line_store, ACTOR, first["reference"], on=ON + timedelta(days=1)
    )
    other = compensation.submit_claim(
        line_store, ACTOR, second["reference"], on=ON + timedelta(days=1)
    )
    compensation.approve_claim(
        line_store, ACTOR, other["code"], on=ON + timedelta(days=3)
    )
    compensation.pay_claim(
        line_store, ACTOR, other["code"], method="bank", on=ON + timedelta(days=4)
    )
    due = compensation.decision_due(line_store, on=ON + timedelta(days=10))
    assert due["due"] == []  # inside the 14-day SLA
    due = compensation.decision_due(line_store, on=ON + timedelta(days=20))
    assert [c["code"] for c in due["due"]] == ["CLM0001"]
    assert due["due"][0]["waiting_days"] == 19
    report = compensation.compensation_report(
        line_store, from_date=ON, to_date=ON + timedelta(days=30)
    )
    assert report["claims"] == 2
    assert report["paid_cents"] == 900
    assert report["outstanding_cents"] == 900
    assert report["approval_rate_percent"] == 100.0
    assert report["average_delay_min"] == 45.0
    assert report["by_outcome"] == [{"outcome": "ran", "claims": 2}]
    empty = compensation.compensation_report(
        line_store, from_date=date(2025, 1, 1), to_date=date(2025, 1, 31)
    )
    assert empty["claims"] == 0
    assert empty["approval_rate_percent"] is None
    assert empty["average_delay_min"] is None
    with pytest.raises(ValidationError, match="end precedes"):
        compensation.compensation_report(
            line_store, from_date=ON + timedelta(days=1), to_date=ON
        )


def test_actor_required(line_store: Store) -> None:
    setup_train(line_store)
    booking = paid_booking(line_store)
    run_late(line_store, 45)
    with pytest.raises(ValidationError, match="actor"):
        compensation.submit_claim(
            line_store, None, booking["reference"], on=ON + timedelta(days=1)
        )
