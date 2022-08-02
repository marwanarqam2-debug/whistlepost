from datetime import timedelta

import pytest
from conftest import ACTOR
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import crew, feedback, line
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

AFTER = ON + timedelta(days=1)


def complaint(store: Store, booking: dict, **kw: object) -> dict:
    args: dict = {
        "kind": "complaint",
        "category": "cleanliness",
        "reporter_name": "Sam",
        "contact": "sam@example.test",
        "subject": "Dirty carriage",
        "details": "Crumbs and a spilt drink on the seat.",
        "booking_ref": booking["reference"],
        "received_on": AFTER,
    }
    args.update(kw)
    return feedback.record_feedback(store, ACTOR, **args)  # type: ignore[arg-type]


def test_complaint_lifecycle_and_promise(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=2)  # 3600 cents
    case = complaint(line_store, booking)
    assert case["code"] == "FB0001"
    assert case["service"] == "2A01"  # inherited from the booking
    assert case["acknowledge_due"] == (AFTER + timedelta(days=5)).isoformat()
    assert case["resolve_due"] == (AFTER + timedelta(days=28)).isoformat()
    # One open cleanliness complaint per booking.
    with pytest.raises(ConflictError, match="already has an open"):
        complaint(line_store, booking)
    crew.add_person(line_store, ACTOR, code="JO", name="Jo Guard")
    feedback.assign_case(line_store, ACTOR, "FB0001", person_ref="JO")
    acked = feedback.acknowledge_case(
        line_store, ACTOR, "FB0001", on=AFTER + timedelta(days=2)
    )
    assert acked["acknowledged_late"] is False
    assert acked["owner"] == "JO"
    feedback.investigate_case(line_store, ACTOR, "FB0001", on=AFTER + timedelta(days=3))
    # Goodwill is capped at what the booking cost.
    with pytest.raises(ValidationError, match="ceiling"):
        feedback.resolve_case(
            line_store,
            ACTOR,
            "FB0001",
            resolution="Sorry.",
            goodwill_cents=3601,
            goodwill_method="card",
            on=AFTER + timedelta(days=4),
        )
    resolved = feedback.resolve_case(
        line_store,
        ACTOR,
        "FB0001",
        resolution="Carriage deep-cleaned; voucher sent.",
        goodwill_cents=1000,
        goodwill_method="voucher",
        on=AFTER + timedelta(days=4),
    )
    assert resolved["status"] == "resolved" and resolved["resolved_late"] is False
    closed = feedback.close_case(
        line_store, ACTOR, "FB0001", satisfaction=4, on=AFTER + timedelta(days=6)
    )
    assert closed["satisfaction"] == 4
    with pytest.raises(TransitionError):
        feedback.acknowledge_case(line_store, ACTOR, "FB0001", on=AFTER)


def test_recording_rules(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store)
    # A complaint without a contact cannot be answered.
    with pytest.raises(ValidationError, match="contact"):
        complaint(line_store, booking, contact="")
    # Cleanliness cannot be complained about before the train runs.
    with pytest.raises(ValidationError, match="before it runs"):
        complaint(line_store, booking, received_on=ON - timedelta(days=1))
    # A station off the route is refused.
    line.add_station(line_store, ACTOR, code="FAR", name="Farfield", milepost_m=20000)
    with pytest.raises(ValidationError, match="not on"):
        feedback.record_feedback(
            line_store,
            ACTOR,
            kind="complaint",
            category="facilities",
            reporter_name="Sam",
            contact="sam@example.test",
            subject="Broken lift",
            details="Lift out of order.",
            service_ref="2A01",
            station_ref="FAR",
            received_on=AFTER,
        )
    # Safety is high severity whatever the reporter said, with tight clocks.
    safety = feedback.record_feedback(
        line_store,
        ACTOR,
        kind="complaint",
        category="safety",
        severity="low",
        reporter_name="Sam",
        contact="sam@example.test",
        subject="Door opened early",
        details="Door released before the train stopped.",
        booking_ref=booking["reference"],
        received_on=AFTER,
    )
    assert safety["severity"] == "high"
    assert safety["acknowledge_due"] == (AFTER + timedelta(days=2)).isoformat()
    assert safety["resolve_due"] == (AFTER + timedelta(days=7)).isoformat()
    # Goodwill on a safety case waits for investigation.
    feedback.acknowledge_case(line_store, ACTOR, safety["code"], on=AFTER)
    with pytest.raises(ConflictError, match="investigated before goodwill"):
        feedback.resolve_case(
            line_store,
            ACTOR,
            safety["code"],
            resolution="Checked.",
            goodwill_cents=500,
            goodwill_method="card",
            on=AFTER,
        )
    # Compliments are low severity and earn no goodwill.
    with pytest.raises(ValidationError, match="low severity"):
        feedback.record_feedback(
            line_store,
            ACTOR,
            kind="compliment",
            category="staff",
            severity="normal",
            reporter_name="Sam",
            subject="Lovely guard",
            details="Very kind.",
            received_on=AFTER,
        )
    praise = feedback.record_feedback(
        line_store,
        ACTOR,
        kind="compliment",
        category="staff",
        severity="low",
        reporter_name="Sam",
        subject="Lovely guard",
        details="Very kind to my mother.",
        received_on=AFTER,
    )
    feedback.acknowledge_case(line_store, ACTOR, praise["code"], on=AFTER)
    with pytest.raises(ValidationError, match="not paid on a compliment"):
        feedback.resolve_case(
            line_store,
            ACTOR,
            praise["code"],
            resolution="Passed on.",
            goodwill_cents=100,
            goodwill_method="cash",
            on=AFTER,
        )
    with pytest.raises(NotFoundError):
        feedback.show_case(line_store, "FB9999")


def test_overdue_escalate_reopen_and_report(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store)
    case = complaint(line_store, booking)
    # Investigation needs an owner.
    feedback.acknowledge_case(
        line_store, ACTOR, case["code"], on=AFTER + timedelta(days=9)
    )
    with pytest.raises(ConflictError, match="needs an owner"):
        feedback.investigate_case(line_store, ACTOR, case["code"], on=AFTER)
    crew.add_person(line_store, ACTOR, code="JO", name="Jo Guard")
    feedback.assign_case(line_store, ACTOR, case["code"], person_ref="JO")
    # Escalation tightens the clocks from the received date.
    escalated = feedback.escalate_case(
        line_store, ACTOR, case["code"], severity="high", on=AFTER + timedelta(days=9)
    )
    assert escalated["resolve_due"] == (AFTER + timedelta(days=7)).isoformat()
    with pytest.raises(ValidationError, match="already high"):
        feedback.escalate_case(line_store, ACTOR, case["code"], severity="high")
    overdue = feedback.overdue_cases(line_store, on=AFTER + timedelta(days=10))
    assert overdue["count"] == 1
    assert overdue["overdue"][0]["resolution_overdue"] is True
    feedback.investigate_case(
        line_store, ACTOR, case["code"], on=AFTER + timedelta(days=10)
    )
    feedback.resolve_case(
        line_store,
        ACTOR,
        case["code"],
        resolution="Cleaned.",
        goodwill_cents=500,
        goodwill_method="card",
        on=AFTER + timedelta(days=11),
    )
    # The reporter disputes it inside the reopen window.
    reopened = feedback.reopen_case(
        line_store,
        ACTOR,
        case["code"],
        reason="Still dirty the next week.",
        on=AFTER + timedelta(days=15),
    )
    assert reopened["status"] == "investigating" and reopened["reopen_count"] == 1
    assert reopened["goodwill_cents"] == 0
    feedback.resolve_case(
        line_store,
        ACTOR,
        case["code"],
        resolution="Deep clean rota changed.",
        on=AFTER + timedelta(days=18),
    )
    # Too late to reopen a second time.
    with pytest.raises(ConflictError, match="record a new case"):
        feedback.reopen_case(
            line_store,
            ACTOR,
            case["code"],
            reason="Again.",
            on=AFTER + timedelta(days=60),
        )
    feedback.record_feedback(
        line_store,
        ACTOR,
        kind="compliment",
        category="staff",
        severity="low",
        reporter_name="Jo",
        subject="Great day",
        details="Wonderful.",
        received_on=AFTER,
    )
    report = feedback.feedback_report(
        line_store, from_date=ON, to_date=AFTER + timedelta(days=30)
    )
    assert report["cases"] == 2
    assert report["by_kind"] == {"complaint": 1, "compliment": 1}
    assert report["acknowledged_on_time"] == 0  # acked on day 9 of a 5-day promise
    assert report["average_acknowledge_days"] == 9.0
    assert report["complaints_per_compliment"] == 1.0
    assert report["reopened"] == 1
    assert feedback.list_cases(line_store, kind="complaint")[0]["code"] == case["code"]
