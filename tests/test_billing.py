from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import billing
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2026, 6, 1)


def test_customer_lifecycle(store: Store) -> None:
    view = billing.add_customer(
        store,
        ACTOR,
        name="Alport Film Unit",
        email="crew@example.com",
        kind="organisation",
    )
    assert view["code"] == "C0001"
    assert view["outstanding_cents"] == 0
    with pytest.raises(ValidationError):
        billing.add_customer(store, ACTOR, name="Bad", email="not-an-email")
    with pytest.raises(ValidationError):
        billing.add_customer(store, ACTOR, name="Bad", kind="alien")
    with pytest.raises(ConflictError):
        billing.add_customer(store, ACTOR, name="Copy", code="C0001")
    billing.set_customer_status(store, ACTOR, "C0001", "blocked")
    assert billing.list_customers(store, status="blocked")[0]["code"] == "C0001"
    with pytest.raises(ConflictError):
        billing.set_customer_status(store, ACTOR, "C0001", "blocked")
    with pytest.raises(NotFoundError):
        billing.show_customer(store, "C9999")


def test_invoice_lifecycle_and_overdue(store: Store) -> None:
    billing.add_customer(store, ACTOR, name="Wedding Party")
    invoice = billing.create_invoice(store, ACTOR, customer="C0001")
    assert invoice["code"] == "INV0001"
    assert invoice["status"] == "draft"
    with pytest.raises(ConflictError):  # nothing to issue yet
        billing.issue_invoice(store, ACTOR, "INV0001", on=ON)
    billing.add_line(
        store, ACTOR, "INV0001", description="Station hire", unit_cents=50000
    )
    view = billing.add_line(
        store,
        ACTOR,
        "INV0001",
        description="Tea urns",
        unit_cents=1500,
        quantity=4,
    )
    assert view["total_cents"] == 56000
    view = billing.issue_invoice(store, ACTOR, "INV0001", on=ON, due_days=14)
    assert view["status"] == "issued"
    assert view["due_on"] == "2026-06-15"
    with pytest.raises(TransitionError):  # lines frozen once issued
        billing.add_line(store, ACTOR, "INV0001", description="Late", unit_cents=1)
    assert billing.list_invoices(store, overdue_only=True, on=date(2026, 6, 15)) == []
    overdue = billing.list_invoices(store, overdue_only=True, on=date(2026, 6, 16))
    assert [i["code"] for i in overdue] == ["INV0001"]
    assert overdue[0]["overdue"] is True
    with pytest.raises(ConflictError):  # overpayment refused
        billing.pay_invoice(store, ACTOR, "INV0001", amount_cents=56001, on=ON)
    view = billing.pay_invoice(
        store, ACTOR, "INV0001", amount_cents=20000, method="card", on=ON
    )
    assert view["status"] == "part_paid"
    assert view["balance_cents"] == 36000
    with pytest.raises(TransitionError):  # money moved: cannot void
        billing.void_invoice(store, ACTOR, "INV0001")
    view = billing.pay_invoice(store, ACTOR, "INV0001", amount_cents=36000, on=ON)
    assert view["status"] == "paid"
    assert view["balance_cents"] == 0
    with pytest.raises(TransitionError):
        billing.pay_invoice(store, ACTOR, "INV0001", amount_cents=1, on=ON)
    assert billing.show_customer(store, "C0001")["outstanding_cents"] == 0


def test_void_unpaid_and_report(store: Store) -> None:
    billing.add_customer(store, ACTOR, name="Film Unit", kind="organisation")
    billing.create_invoice(store, ACTOR, customer="C0001")
    billing.add_line(store, ACTOR, "INV0001", description="Hire", unit_cents=10000)
    billing.issue_invoice(store, ACTOR, "INV0001", on=ON)
    view = billing.void_invoice(store, ACTOR, "INV0001", reason="booked twice")
    assert view["status"] == "void"
    assert view["balance_cents"] == 0
    billing.create_invoice(store, ACTOR, customer="C0001")
    billing.add_line(store, ACTOR, "INV0002", description="Hire", unit_cents=30000)
    billing.issue_invoice(store, ACTOR, "INV0002", on=ON, due_days=7)
    billing.pay_invoice(store, ACTOR, "INV0002", amount_cents=12000, on=ON)
    report = billing.billing_report(
        store, from_date=ON, to_date=date(2026, 6, 30), on=date(2026, 6, 20)
    )
    assert report["invoiced_cents"] == 30000  # void invoice excluded
    assert report["collected_cents"] == 12000
    assert report["outstanding_cents"] == 18000
    assert report["overdue_count"] == 1
    assert report["invoices_by_status"]["void"] == 1
    with pytest.raises(ValidationError):
        billing.billing_report(store, from_date=date(2026, 7, 1), to_date=ON)


def test_charge_invoice_is_once_only(store: Store) -> None:
    customer = billing.add_customer(store, ACTOR, name="Charterer")
    with store.write():
        view = billing.issue_charge_invoice(
            store,
            ACTOR,
            customer_id=customer["id"],
            source_type="charter_deposit",
            source_id=42,
            description="Deposit",
            amount_cents=5000,
            on=ON,
            due_on=date(2026, 6, 8),
        )
    assert view["status"] == "issued"
    assert view["lines"][0]["source_type"] == "charter_deposit"
    with store.write(), pytest.raises(ConflictError):
        billing.issue_charge_invoice(
            store,
            ACTOR,
            customer_id=customer["id"],
            source_type="charter_deposit",
            source_id=42,
            description="Deposit again",
            amount_cents=5000,
            on=ON,
            due_on=date(2026, 6, 8),
        )
    with store.write(), pytest.raises(ValidationError):
        billing.issue_charge_invoice(
            store,
            ACTOR,
            customer_id=customer["id"],
            source_type="mystery",
            source_id=1,
            description="?",
            amount_cents=1,
            on=ON,
            due_on=ON,
        )
    found = billing.find_charge_invoice(store, "charter_deposit", 42)
    assert found is not None and found["code"] == "INV0001"
    assert billing.find_charge_invoice(store, "charter_balance", 42) is None


def test_apply_credit_settles_part_paid(store: Store) -> None:
    billing.add_customer(store, ACTOR, name="Charterer")
    billing.create_invoice(store, ACTOR, customer="C0001")
    billing.add_line(store, ACTOR, "INV0001", description="Deposit", unit_cents=10000)
    billing.issue_invoice(store, ACTOR, "INV0001", on=ON)
    billing.pay_invoice(store, ACTOR, "INV0001", amount_cents=4000, on=ON)
    with store.write(), pytest.raises(ConflictError):  # credit beyond balance
        billing.apply_credit(store, ACTOR, 1, amount_cents=6001, description="too much")
    with store.write():
        view = billing.apply_credit(
            store, ACTOR, 1, amount_cents=6000, description="hire cancelled"
        )
    assert view["status"] == "paid"
    assert view["total_cents"] == 4000
    assert view["balance_cents"] == 0
