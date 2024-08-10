from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_tickets import setup_train
from test_trains import ON

from whistlepost import crew, penalties, tickets
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store


def inspected(store: Store, checked: int = 40) -> dict:
    qualified(store, "TI1", "ticket_inspector")
    return penalties.record_inspection(
        store,
        ACTOR,
        service_ref="2A01",
        inspector_ref="TI1",
        passengers_checked=checked,
        service_on=ON,
    )


def notice(store: Store, inspection: dict, **kw: object) -> dict:
    args: dict = {
        "passenger_name": "No Ticket Ned",
        "reason": "no_ticket",
        "fare_ref": "AD-RTN",
    }
    args.update(kw)
    return penalties.issue_notice(
        store,
        ACTOR,
        inspection["code"],
        **args,  # type: ignore[arg-type]
    )


def test_penalty_amounts() -> None:
    assert penalties.penalty_for_fare(1800) == 5000  # flat minimum
    assert penalties.penalty_for_fare(2500) == 5000
    assert penalties.penalty_for_fare(4000) == 8000  # twice the fare


def test_inspection_requires_papers(line_store: Store) -> None:
    setup_train(line_store)
    crew.add_person(line_store, ACTOR, code="XX1", name="Unqualified")
    with pytest.raises(FitnessError, match="no ticket_inspector"):
        penalties.record_inspection(
            line_store,
            ACTOR,
            service_ref="2A01",
            inspector_ref="XX1",
            passengers_checked=10,
            service_on=ON,
        )
    qualified(line_store, "TI9", "ticket_inspector", expires=date(2024, 6, 1))
    with pytest.raises(FitnessError, match="expired"):
        penalties.record_inspection(
            line_store,
            ACTOR,
            service_ref="2A01",
            inspector_ref="TI9",
            passengers_checked=10,
            service_on=ON,
        )
    view = inspected(line_store)
    assert view["code"] == "INSP0001"
    assert view["inspector"] == "TI1"
    assert view["notices_issued"] == 0
    assert [i["code"] for i in penalties.list_inspections(line_store)] == ["INSP0001"]


def test_issue_and_early_payment(line_store: Store) -> None:
    setup_train(line_store)
    inspection = inspected(line_store)
    view = notice(line_store, inspection)
    assert view["code"] == "PFN0001"
    assert view["fare_cents"] == 1800
    assert view["penalty_cents"] == 5000
    assert view["early_amount_cents"] == 2500
    assert view["early_deadline"] == (ON + timedelta(days=21)).isoformat()
    assert view["amount_due_cents"] == 2500
    assert penalties.list_inspections(line_store)[0]["notices_issued"] == 1
    # Wrong amount is refused with the right one named.
    with pytest.raises(ConflictError, match=r"owes \$25\.00"):
        penalties.pay_notice(
            line_store,
            ACTOR,
            "PFN0001",
            amount_cents=5000,
            method="card",
            on=ON + timedelta(days=10),
        )
    paid = penalties.pay_notice(
        line_store,
        ACTOR,
        "PFN0001",
        amount_cents=2500,
        method="card",
        on=ON + timedelta(days=21),
    )
    assert paid["status"] == "paid" and paid["paid_cents"] == 2500
    assert paid["amount_due_cents"] == 0
    with pytest.raises(TransitionError):
        penalties.pay_notice(
            line_store,
            ACTOR,
            "PFN0001",
            amount_cents=2500,
            method="card",
            on=ON + timedelta(days=22),
        )


def test_full_amount_after_early_window(line_store: Store) -> None:
    setup_train(line_store)
    inspection = inspected(line_store)
    view = notice(line_store, inspection, reason="over_travel")
    late = penalties.show_notice(line_store, view["code"], on=ON + timedelta(days=22))
    assert late["amount_due_cents"] == 5000
    overdue = penalties.overdue_notices(line_store, on=ON + timedelta(days=22))
    assert [n["code"] for n in overdue["overdue"]] == [view["code"]]
    assert overdue["overdue"][0]["escalatable"] is False
    assert penalties.overdue_notices(line_store, on=ON)["overdue"] == []


def test_appeal_freezes_early_clock(line_store: Store) -> None:
    setup_train(line_store)
    inspection = inspected(line_store)
    view = notice(line_store, inspection)
    appealed = penalties.appeal_notice(
        line_store,
        ACTOR,
        view["code"],
        reason="ticket machine was broken",
        on=ON + timedelta(days=20),
    )
    assert appealed["status"] == "appealed"
    # Cannot pay while the appeal is live.
    with pytest.raises(TransitionError):
        penalties.pay_notice(
            line_store,
            ACTOR,
            view["code"],
            amount_cents=2500,
            method="cash",
            on=ON + timedelta(days=25),
        )
    decided = penalties.decide_appeal(
        line_store,
        ACTOR,
        view["code"],
        upheld=True,
        reason="machine log shows it working",
        on=ON + timedelta(days=35),
    )
    assert decided["status"] == "upheld"
    # 15 appeal days extend the early deadline: 21 + 15 = day 36.
    assert decided["early_deadline"] == (ON + timedelta(days=36)).isoformat()
    paid = penalties.pay_notice(
        line_store,
        ACTOR,
        view["code"],
        amount_cents=2500,
        method="bank",
        on=ON + timedelta(days=36),
    )
    assert paid["status"] == "paid"


def test_appeal_won_and_late_appeal(line_store: Store) -> None:
    setup_train(line_store)
    inspection = inspected(line_store)
    first = notice(line_store, inspection)
    second = notice(line_store, inspection, passenger_name="Late Larry")
    penalties.appeal_notice(
        line_store,
        ACTOR,
        first["code"],
        reason="valid pass in other coat",
        on=ON + timedelta(days=3),
    )
    cancelled = penalties.decide_appeal(
        line_store,
        ACTOR,
        first["code"],
        upheld=False,
        reason="pass verified",
        on=ON + timedelta(days=5),
    )
    assert cancelled["status"] == "cancelled"
    assert cancelled["amount_due_cents"] == 0
    with pytest.raises(ConflictError, match="appeal window closed"):
        penalties.appeal_notice(
            line_store,
            ACTOR,
            second["code"],
            reason="forgot",
            on=ON + timedelta(days=22),
        )


def test_escalation_and_write_off(line_store: Store) -> None:
    setup_train(line_store)
    inspection = inspected(line_store)
    view = notice(line_store, inspection)
    with pytest.raises(ConflictError, match="cannot escalate before"):
        penalties.escalate_notice(
            line_store, ACTOR, view["code"], on=ON + timedelta(days=41)
        )
    escalated = penalties.escalate_notice(
        line_store, ACTOR, view["code"], on=ON + timedelta(days=42)
    )
    assert escalated["status"] == "escalated"
    assert escalated["admin_fee_cents"] == 2500
    assert escalated["amount_due_cents"] == 7500
    overdue = penalties.overdue_notices(line_store, on=ON + timedelta(days=50))
    assert overdue["overdue"][0]["escalatable"] is False  # already there
    written = penalties.write_off_notice(
        line_store,
        ACTOR,
        view["code"],
        reason="passenger untraceable",
        on=ON + timedelta(days=60),
    )
    assert written["status"] == "written_off"
    assert written["amount_due_cents"] == 0


def test_notice_capped_by_passengers_checked(line_store: Store) -> None:
    setup_train(line_store)
    inspection = inspected(line_store, checked=1)
    notice(line_store, inspection)
    with pytest.raises(ConflictError, match="already produced 1"):
        notice(line_store, inspection, passenger_name="Second")
    with pytest.raises(ValidationError, match="reason must be"):
        penalties.issue_notice(
            line_store,
            ACTOR,
            inspection["code"],
            passenger_name="X",
            reason="rudeness",
            fare_ref="AD-RTN",
        )
    with pytest.raises(ValidationError, match="before the train ran"):
        penalties.issue_notice(
            line_store,
            ACTOR,
            inspection["code"],
            passenger_name="X",
            reason="no_ticket",
            fare_ref="AD-RTN",
            on=ON - timedelta(days=1),
        )


def test_expensive_fare_doubles(line_store: Store) -> None:
    setup_train(line_store)
    tickets.add_fare(
        line_store,
        ACTOR,
        code="DINING",
        name="Dining supplement",
        category="adult",
        journey="single",
        price_cents=4500,
    )
    inspection = inspected(line_store)
    view = notice(line_store, inspection, fare_ref="DINING")
    assert view["penalty_cents"] == 9000
    assert view["early_amount_cents"] == 4500


def test_penalty_report(line_store: Store) -> None:
    setup_train(line_store)
    inspection = inspected(line_store, checked=40)
    first = notice(line_store, inspection)
    second = notice(line_store, inspection, passenger_name="Jo", reason="wrong_ticket")
    penalties.pay_notice(
        line_store,
        ACTOR,
        first["code"],
        amount_cents=2500,
        method="card",
        on=ON + timedelta(days=2),
    )
    penalties.appeal_notice(
        line_store,
        ACTOR,
        second["code"],
        reason="bought the wrong one by mistake",
        on=ON + timedelta(days=2),
    )
    penalties.decide_appeal(
        line_store,
        ACTOR,
        second["code"],
        upheld=False,
        reason="good faith, first offence",
        on=ON + timedelta(days=4),
    )
    report = penalties.penalty_report(
        line_store, from_date=ON, to_date=ON + timedelta(days=30)
    )
    assert report["inspections"] == 1
    assert report["passengers_checked"] == 40
    assert report["notices"] == 2
    assert report["collected_cents"] == 2500
    assert report["outstanding_cents"] == 0
    assert report["appeals"] == 1 and report["appeals_won"] == 1
    assert report["by_reason"] == [
        {"reason": "no_ticket", "notices": 1},
        {"reason": "wrong_ticket", "notices": 1},
    ]
    assert [n["code"] for n in penalties.list_notices(line_store, on=ON)] == [
        "PFN0001",
        "PFN0002",
    ]
    with pytest.raises(ValidationError, match="unknown notice status"):
        penalties.list_notices(line_store, status="pending")
    with pytest.raises(NotFoundError):
        penalties.show_notice(line_store, "PFN9999")
    with pytest.raises(ValidationError, match="end precedes"):
        penalties.penalty_report(
            line_store, from_date=ON + timedelta(days=1), to_date=ON
        )
