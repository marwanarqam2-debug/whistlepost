from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import billing, crew, education
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2024, 6, 1)
VISIT = date(2024, 7, 10)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="EDU01", name="Eve Education")
    crew.add_person(store, ACTOR, code="FAC01", name="Fay Facilitator")
    crew.add_person(store, ACTOR, code="FAC02", name="Fred Facilitator")
    education.add_programme(
        store,
        ACTOR,
        code="KS2-STEAM",
        name="Steam and Industry",
        band="primary",
        capacity_pupils=30,
        duration_minutes=180,
        price_per_pupil_cents=650,
        extra_adult_cents=500,
        station_ref="ALP",
        requires_train=True,
    )
    education.add_programme(
        store,
        ACTOR,
        code="EY-SENSES",
        name="Senses on the Platform",
        band="early_years",
        capacity_pupils=20,
        duration_minutes=90,
        price_per_pupil_cents=400,
        station_ref="ALP",
    )


def book(store: Store, pupils: int = 24, adults: int = 3, **kw) -> dict:
    return education.book_visit(
        store,
        ACTOR,
        programme_ref=kw.pop("programme", "KS2-STEAM"),
        school_name=kw.pop("school", "Alport Primary"),
        visit_on=kw.pop("visit_on", VISIT),
        pupils=pupils,
        adults=adults,
        on=ON,
        **kw,
    )


def make_ready(store: Store, code: str = "EDU0001", deposit: int = 3900) -> None:
    education.record_risk_assessment(
        store, ACTOR, code, sent_on=date(2024, 6, 2), ack_on=date(2024, 6, 5), on=ON
    )
    education.assign_safeguarding_lead(store, ACTOR, code, person_ref="EDU01", on=ON)
    education.add_session(
        store,
        ACTOR,
        code,
        kind="train_ride",
        title="Return to Bexhill",
        start_min=615,
        duration_minutes=45,
        facilitator_ref="FAC01",
        on=ON,
    )
    if deposit:
        education.record_payment(
            store, ACTOR, code, kind="deposit", amount_cents=deposit, on=ON
        )


def confirm(store: Store, code: str = "EDU0001") -> dict:
    education.set_visit_status(store, ACTOR, code, "provisional", on=ON)
    return education.set_visit_status(store, ACTOR, code, "confirmed", on=ON)


def test_programme_rules(line_store: Store):
    setup_world(line_store)
    view = education.show_programme(line_store, "KS2-STEAM")
    assert view["band"] == "primary"
    assert view["pupils_per_adult"] == 8
    assert view["station"] == "ALP"
    assert view["requires_train"] is True
    assert view["price_per_pupil"] == "$6.50"
    with pytest.raises(ConflictError, match="already exists"):
        education.add_programme(
            line_store,
            ACTOR,
            code="KS2-STEAM",
            name="Again",
            band="primary",
            capacity_pupils=10,
            duration_minutes=60,
            price_per_pupil_cents=100,
            station_ref="ALP",
        )
    with pytest.raises(ValidationError, match="band"):
        education.add_programme(
            line_store,
            ACTOR,
            code="BAD1",
            name="Bad",
            band="ks2",
            capacity_pupils=10,
            duration_minutes=60,
            price_per_pupil_cents=100,
            station_ref="ALP",
        )
    with pytest.raises(NotFoundError):
        education.add_programme(
            line_store,
            ACTOR,
            code="BAD2",
            name="Bad",
            band="primary",
            capacity_pupils=10,
            duration_minutes=60,
            price_per_pupil_cents=100,
            station_ref="NOPE",
        )
    with pytest.raises(ValidationError):
        education.add_programme(
            line_store,
            None,
            code="BAD3",
            name="Bad",
            band="primary",
            capacity_pupils=10,
            duration_minutes=60,
            price_per_pupil_cents=100,
            station_ref="ALP",
        )
    assert [p["code"] for p in education.list_programmes(line_store)] == [
        "EY-SENSES",
        "KS2-STEAM",
    ]
    assert len(education.list_programmes(line_store, band="primary")) == 1
    assert len(education.list_programmes(line_store, station_ref="BEX")) == 0


def test_ratios_and_fees_are_derived(line_store: Store):
    assert education.required_adults("early_years", 9) == 3
    assert education.required_adults("primary", 24) == 3
    assert education.required_adults("primary", 25) == 4
    assert education.required_adults("secondary", 24) == 2
    assert education.required_adults("post16", 1) == 1
    assert education.required_adults("adult_learning", 41) == 3
    assert education.deposit_due_cents(15_601) == 3901  # quarter, rounded up
    setup_world(line_store)
    view = book(line_store)
    assert view["code"] == "EDU0001"
    assert view["fee_cents"] == 24 * 650
    assert view["deposit_due_cents"] == 3900
    assert view["required_adults"] == 3
    assert view["free_adults"] == 3
    assert view["extra_adults"] == 0
    assert view["ratio_ok"] is True
    # Extra adults beyond the ratio pay; too few adults breaks the ratio.
    view = book(line_store, adults=5, school="Bexhill Primary")
    assert view["extra_adults"] == 2
    assert view["fee_cents"] == 24 * 650 + 2 * 500
    view = book(line_store, adults=2, school="Cinderford Primary")
    assert view["ratio_ok"] is False
    assert any("ratio needs 3" in r for r in view["readiness_reasons"])


def test_booking_rules(line_store: Store):
    setup_world(line_store)
    with pytest.raises(ValidationError, match="in the past"):
        book(line_store, visit_on=date(2024, 5, 1))
    with pytest.raises(NotFoundError):
        book(line_store, programme="NOPE")
    with pytest.raises(ValidationError):
        book(line_store, pupils=0)
    billing.add_customer(
        line_store,
        ACTOR,
        name="Alport Primary School",
        kind="organisation",
        code="SCH01",
    )
    view = book(line_store, customer_ref="SCH01", lead_teacher="Ms Hart")
    assert view["customer"] == "SCH01"
    assert view["lead_teacher"] == "Ms Hart"
    with pytest.raises(NotFoundError):
        book(line_store, customer_ref="NOPE")


def test_readiness_gates_confirmation(line_store: Store):
    setup_world(line_store)
    view = book(line_store)
    reasons = " ".join(view["readiness_reasons"])
    assert "risk assessment not sent" in reasons
    assert "no safeguarding lead" in reasons
    assert "deposit $39.00 due" in reasons
    assert "no train_ride session" in reasons
    assert view["ready_to_confirm"] is False
    education.set_visit_status(line_store, ACTOR, "EDU0001", "provisional", on=ON)
    with pytest.raises(ConflictError, match="not ready to confirm"):
        education.set_visit_status(line_store, ACTOR, "EDU0001", "confirmed", on=ON)
    # Sent but unacknowledged is its own reason.
    education.record_risk_assessment(
        line_store, ACTOR, "EDU0001", sent_on=date(2024, 6, 2), on=ON
    )
    view = education.show_visit(line_store, "EDU0001", on=ON)
    assert any("not acknowledged" in r for r in view["readiness_reasons"])
    make_ready(line_store)
    view = education.show_visit(line_store, "EDU0001", on=ON)
    assert view["ready_to_confirm"] is True
    assert view["readiness_reasons"] == []
    view = education.set_visit_status(line_store, ACTOR, "EDU0001", "confirmed", on=ON)
    assert view["status"] == "confirmed"
    assert view["balance_cents"] == 15_600 - 3900


def test_capacity_and_waiver_paths(line_store: Store):
    setup_world(line_store)
    view = book(line_store, pupils=31, adults=4)
    assert any("over the programme capacity" in r for r in view["readiness_reasons"])
    education.update_party(line_store, ACTOR, "EDU0001", pupils=30, adults=4, on=ON)
    view = education.show_visit(line_store, "EDU0001", on=ON)
    assert not any("capacity" in r for r in view["readiness_reasons"])
    # A waived deposit confirms without payment, reason on record.
    book(line_store, pupils=12, adults=3, programme="EY-SENSES")
    with pytest.raises(ValidationError):
        education.waive_deposit(line_store, ACTOR, "EDU0002", reason=" ", on=ON)
    education.record_risk_assessment(
        line_store,
        ACTOR,
        "EDU0002",
        sent_on=date(2024, 6, 2),
        ack_on=date(2024, 6, 3),
        on=ON,
    )
    education.assign_safeguarding_lead(
        line_store, ACTOR, "EDU0002", person_ref="EDU01", on=ON
    )
    view = education.waive_deposit(
        line_store, ACTOR, "EDU0002", reason="council grant covers it", on=ON
    )
    assert view["deposit_waived"] is True
    assert view["ready_to_confirm"] is True
    with pytest.raises(ConflictError, match="already waived"):
        education.waive_deposit(line_store, ACTOR, "EDU0002", reason="again", on=ON)
    assert confirm(line_store, "EDU0002")["status"] == "confirmed"


def test_state_machine(line_store: Store):
    setup_world(line_store)
    book(line_store)
    with pytest.raises(TransitionError):
        education.set_visit_status(line_store, ACTOR, "EDU0001", "confirmed", on=ON)
    with pytest.raises(TransitionError):
        education.set_visit_status(line_store, ACTOR, "EDU0001", "completed", on=ON)
    with pytest.raises(ValidationError, match="unknown education visit status"):
        education.set_visit_status(line_store, ACTOR, "EDU0001", "paid", on=ON)
    make_ready(line_store)
    confirm(line_store)
    with pytest.raises(TransitionError):
        education.set_visit_status(line_store, ACTOR, "EDU0001", "provisional", on=ON)
    with pytest.raises(ValidationError, match="before it happens"):
        education.set_visit_status(
            line_store, ACTOR, "EDU0001", "completed", on=date(2024, 7, 9)
        )
    view = education.set_visit_status(
        line_store, ACTOR, "EDU0001", "completed", on=VISIT
    )
    assert view["status"] == "completed"
    with pytest.raises(TransitionError):
        education.set_visit_status(
            line_store, ACTOR, "EDU0001", "cancelled", reason="late", on=VISIT
        )


def test_payments_never_overpay(line_store: Store):
    setup_world(line_store)
    book(line_store)
    with pytest.raises(ConflictError, match="overpays"):
        education.record_payment(
            line_store, ACTOR, "EDU0001", kind="balance", amount_cents=15_601, on=ON
        )
    with pytest.raises(ValidationError, match="payment kind"):
        education.record_payment(
            line_store, ACTOR, "EDU0001", kind="gift", amount_cents=1, on=ON
        )
    with pytest.raises(ConflictError, match="refunds follow"):
        education.record_payment(
            line_store,
            ACTOR,
            "EDU0001",
            kind="refund",
            amount_cents=1,
            reason="changed mind",
            on=ON,
        )
    make_ready(line_store)
    view = education.record_payment(
        line_store,
        ACTOR,
        "EDU0001",
        kind="balance",
        amount_cents=11_700,
        method="card",
        reference="TXN-9",
        on=ON,
    )
    assert view["paid_cents"] == 15_600
    assert view["balance_cents"] == 0
    shown = education.show_visit(line_store, "EDU0001", on=ON)
    assert [p["kind"] for p in shown["payments"]] == ["deposit", "balance"]
    assert shown["payments"][1]["reference"] == "TXN-9"
    # Party numbers cannot shrink the fee below what is already paid.
    with pytest.raises(ConflictError, match="already paid"):
        education.update_party(line_store, ACTOR, "EDU0001", pupils=10, adults=2, on=ON)


def test_cancellation_tiers_and_refunds(line_store: Store):
    fee = 15_600
    assert education.cancellation_retained_cents(fee, 29) == 0
    assert education.cancellation_retained_cents(fee, 28) == 3900
    assert education.cancellation_retained_cents(fee, 8) == 3900
    assert education.cancellation_retained_cents(fee, 7) == 7800
    assert education.cancellation_retained_cents(fee, 1) == 7800
    assert education.cancellation_retained_cents(fee, 0) == fee
    setup_world(line_store)
    book(line_store)
    make_ready(line_store)
    education.record_payment(
        line_store, ACTOR, "EDU0001", kind="balance", amount_cents=11_700, on=ON
    )
    # 20 days' notice: deposit kept, the rest is refund due.
    view = education.set_visit_status(
        line_store,
        ACTOR,
        "EDU0001",
        "cancelled",
        reason="school trip budget cut",
        on=date(2024, 6, 20),
    )
    assert view["retained_cents"] == 3900
    assert view["charge_cents"] == 3900
    assert view["refund_due_cents"] == 11_700
    assert view["balance_cents"] == 0
    with pytest.raises(ConflictError, match="refundable"):
        education.record_payment(
            line_store,
            ACTOR,
            "EDU0001",
            kind="refund",
            amount_cents=11_701,
            reason="too much",
            on=date(2024, 6, 21),
        )
    view = education.record_payment(
        line_store,
        ACTOR,
        "EDU0001",
        kind="refund",
        amount_cents=11_700,
        reason="balance returned",
        on=date(2024, 6, 21),
    )
    assert view["paid_cents"] == 3900
    assert view["refund_due_cents"] == 0
    with pytest.raises(ConflictError, match="no more payments"):
        education.record_payment(
            line_store, ACTOR, "EDU0001", kind="balance", amount_cents=1, on=ON
        )


def test_no_show_keeps_the_fee(line_store: Store):
    setup_world(line_store)
    book(line_store)
    make_ready(line_store)
    confirm(line_store)
    with pytest.raises(ValidationError, match="before the visit date"):
        education.set_visit_status(
            line_store, ACTOR, "EDU0001", "no_show", reason="bus", on=ON
        )
    view = education.set_visit_status(
        line_store, ACTOR, "EDU0001", "no_show", reason="coach never arrived", on=VISIT
    )
    assert view["retained_cents"] == 15_600
    assert view["balance_cents"] == 11_700
    with pytest.raises(ValidationError, match="complete it or mark"):
        book(line_store, school="Late Primary")
        education.set_visit_status(
            line_store,
            ACTOR,
            "EDU0002",
            "cancelled",
            reason="late",
            on=date(2024, 7, 11),
        )


def test_risk_and_safeguarding_rules(line_store: Store):
    setup_world(line_store)
    book(line_store)
    with pytest.raises(ValidationError, match="before"):
        education.record_risk_assessment(
            line_store,
            ACTOR,
            "EDU0001",
            sent_on=date(2024, 6, 5),
            ack_on=date(2024, 6, 2),
            on=ON,
        )
    with pytest.raises(ValidationError, match="before the visit"):
        education.record_risk_assessment(
            line_store, ACTOR, "EDU0001", sent_on=date(2024, 7, 11), on=ON
        )
    with pytest.raises(NotFoundError):
        education.assign_safeguarding_lead(
            line_store, ACTOR, "EDU0001", person_ref="NOPE", on=ON
        )
    crew.set_person_status(line_store, ACTOR, "FAC02", "suspended")
    with pytest.raises(ConflictError, match="not active"):
        education.assign_safeguarding_lead(
            line_store, ACTOR, "EDU0001", person_ref="FAC02", on=ON
        )


def test_sessions_timetable_rules(line_store: Store):
    setup_world(line_store)
    book(line_store)
    add = lambda **kw: education.add_session(  # noqa: E731
        line_store, ACTOR, "EDU0001", on=ON, **kw
    )
    add(kind="arrival", title="Welcome", start_min=570, duration_minutes=15)
    add(
        kind="station_tour",
        title="Signal box",
        start_min=585,
        duration_minutes=30,
        facilitator_ref="FAC01",
    )
    with pytest.raises(ConflictError, match="overlaps"):
        add(kind="talk", title="Clash", start_min=600, duration_minutes=15)
    with pytest.raises(ValidationError, match="room capacity"):
        add(kind="lunch", title="Lunch", start_min=660, duration_minutes=30)
    with pytest.raises(ConflictError, match="party is 27"):
        add(
            kind="lunch",
            title="Lunch",
            start_min=660,
            duration_minutes=30,
            room_name="Waiting room",
            room_capacity=20,
        )
    view = add(
        kind="lunch",
        title="Lunch",
        start_min=660,
        duration_minutes=30,
        room_name="Waiting room",
        room_capacity=40,
    )
    assert view["sessions"] == 3
    assert [s["start"] for s in view["timetable"]] == ["09:30", "09:45", "11:00"]
    # Span 09:30-12:45 would break the 180-minute programme window.
    with pytest.raises(ConflictError, match="span 195"):
        add(kind="workshop", title="Too late", start_min=735, duration_minutes=30)
    # Cancelling frees the slot again.
    lunch = view["timetable"][2]["code"]
    education.cancel_session(line_store, ACTOR, lunch, reason="eat on train", on=ON)
    with pytest.raises(ConflictError, match="already cancelled"):
        education.cancel_session(line_store, ACTOR, lunch, reason="again", on=ON)
    with pytest.raises(NotFoundError):
        education.cancel_session(line_store, ACTOR, "EDS9999", reason="x", on=ON)


def test_train_ride_and_facilitator_conflicts(line_store: Store):
    setup_world(line_store)
    book(line_store, programme="EY-SENSES", pupils=12, adults=3)
    with pytest.raises(ValidationError, match="does not ride the train"):
        education.add_session(
            line_store,
            ACTOR,
            "EDU0001",
            kind="train_ride",
            title="Ride",
            start_min=600,
            duration_minutes=30,
            on=ON,
        )
    book(line_store)
    book(line_store, school="Bexhill Primary")
    education.add_session(
        line_store,
        ACTOR,
        "EDU0002",
        kind="train_ride",
        title="Ride",
        start_min=615,
        duration_minutes=45,
        facilitator_ref="FAC01",
        on=ON,
    )
    with pytest.raises(ConflictError, match="already leads"):
        education.add_session(
            line_store,
            ACTOR,
            "EDU0003",
            kind="workshop",
            title="Workshop",
            start_min=630,
            duration_minutes=30,
            facilitator_ref="FAC01",
            on=ON,
        )
    # Another facilitator, or the same one after the ride, is fine.
    education.add_session(
        line_store,
        ACTOR,
        "EDU0003",
        kind="workshop",
        title="Workshop",
        start_min=630,
        duration_minutes=30,
        facilitator_ref="FAC02",
        on=ON,
    )
    crew.set_person_status(line_store, ACTOR, "FAC02", "suspended")
    with pytest.raises(ConflictError, match="cannot facilitate"):
        education.add_session(
            line_store,
            ACTOR,
            "EDU0003",
            kind="talk",
            title="Talk",
            start_min=660,
            duration_minutes=15,
            facilitator_ref="FAC02",
            on=ON,
        )


def test_reschedule_checks_facilitators(line_store: Store):
    setup_world(line_store)
    book(line_store)
    make_ready(line_store)
    book(line_store, school="Bexhill Primary", visit_on=date(2024, 7, 17))
    education.add_session(
        line_store,
        ACTOR,
        "EDU0002",
        kind="train_ride",
        title="Ride",
        start_min=615,
        duration_minutes=45,
        facilitator_ref="FAC01",
        on=ON,
    )
    with pytest.raises(ConflictError, match="already leads"):
        education.reschedule_visit(
            line_store,
            ACTOR,
            "EDU0001",
            new_visit_on=date(2024, 7, 17),
            reason="sports day clash",
            on=ON,
        )
    view = education.reschedule_visit(
        line_store,
        ACTOR,
        "EDU0001",
        new_visit_on=date(2024, 7, 24),
        reason="sports day clash",
        on=ON,
    )
    assert view["visit_on"] == "2024-07-24"
    with pytest.raises(ValidationError, match="into the past"):
        education.reschedule_visit(
            line_store,
            ACTOR,
            "EDU0001",
            new_visit_on=date(2024, 5, 1),
            reason="backwards",
            on=ON,
        )


def test_feedback_and_report(line_store: Store):
    setup_world(line_store)
    book(line_store)
    with pytest.raises(ConflictError, match="feedback follows"):
        education.record_feedback(
            line_store, ACTOR, "EDU0001", rating=5, would_return=True, on=ON
        )
    make_ready(line_store)
    confirm(line_store)
    education.set_visit_status(line_store, ACTOR, "EDU0001", "completed", on=VISIT)
    due = education.due_list(line_store, on=VISIT)
    assert [v["visit"] for v in due["awaiting_feedback"]] == ["EDU0001"]
    assert due["unpaid_balances"][0]["balance_cents"] == 11_700
    view = education.record_feedback(
        line_store,
        ACTOR,
        "EDU0001",
        rating=5,
        would_return=True,
        teacher_name="Ms Hart",
        notes="signal box was the highlight",
        on=VISIT,
    )
    assert view["feedback"]["rating"] == 5
    assert view["feedback"]["would_return"] is True
    with pytest.raises(ConflictError, match="already has feedback"):
        education.record_feedback(
            line_store, ACTOR, "EDU0001", rating=4, would_return=True, on=VISIT
        )
    with pytest.raises(ValidationError):
        education.record_feedback(
            line_store, ACTOR, "EDU0001", rating=6, would_return=True, on=VISIT
        )
    report = education.report(line_store, on=date(2024, 6, 1))
    assert report["by_status"] == {"completed": 1}
    assert report["pupils_reached"] == 24
    assert report["pupils_by_band"] == {"primary": 24}
    assert report["fees_cents"] == 15_600
    assert report["collected_cents"] == 3900
    assert report["outstanding_cents"] == 11_700
    assert report["average_rating"] == 5.0
    assert report["would_return"] == 1
    assert report["facilitator_load"] == [
        {"person": "FAC01", "sessions": 1, "minutes": 45}
    ]


def test_programme_retirement_and_lists(line_store: Store):
    setup_world(line_store)
    book(line_store)
    with pytest.raises(ConflictError, match="open"):
        education.set_programme_status(
            line_store, ACTOR, "KS2-STEAM", "retired", reason="review", on=ON
        )
    education.set_visit_status(
        line_store, ACTOR, "EDU0001", "cancelled", reason="withdrew", on=ON
    )
    view = education.set_programme_status(
        line_store, ACTOR, "KS2-STEAM", "retired", reason="review", on=ON
    )
    assert view["status"] == "retired"
    with pytest.raises(ConflictError, match="retired"):
        book(line_store)
    education.set_programme_status(
        line_store, ACTOR, "KS2-STEAM", "active", reason="back by demand", on=ON
    )
    book(line_store, school="Bexhill Primary")
    rows = education.list_visits(line_store, status="enquiry", on=ON)
    assert [r["code"] for r in rows] == ["EDU0002"]
    rows = education.list_visits(
        line_store,
        programme_ref="KS2-STEAM",
        from_on=date(2024, 7, 1),
        to_on=date(2024, 7, 31),
        on=ON,
    )
    assert len(rows) == 2
    with pytest.raises(ValidationError, match="status"):
        education.list_visits(line_store, status="paid", on=ON)
    due = education.due_list(line_store, on=date(2024, 7, 1))
    assert [v["visit"] for v in due["unready_visits"]] == ["EDU0002"]
    assert due["count"] >= 1
