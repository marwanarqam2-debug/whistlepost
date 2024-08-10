from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import billing, tickets, vouchers
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store


def issue(store: Store, face: int = 5000, **kw: object) -> dict:
    args: dict = {
        "purchaser_name": "Gran",
        "recipient_name": "Tom",
        "face_cents": face,
        "on": ON,
    }
    args.update(kw)
    return vouchers.issue_voucher(store, ACTOR, **args)  # type: ignore[arg-type]


def test_issue_defaults_and_validation(store: Store) -> None:
    voucher = issue(store)
    assert voucher["code"] == "GIFT0001"
    assert voucher["balance_cents"] == 5000
    assert voucher["balance"] == "$50.00"
    assert voucher["expires_on"] == "2025-06-06"  # twelve months
    assert voucher["status"] == "active" and voucher["redeemable"] is True
    short = issue(store, face=2500, months=6, recipient_name="Ana")
    assert short["expires_on"] == "2024-12-06"
    with pytest.raises(ValidationError, match="face value"):
        issue(store, face=50)
    with pytest.raises(ValidationError, match="validity months"):
        issue(store, months=48)
    with pytest.raises(ValidationError, match="actor"):
        vouchers.issue_voucher(
            store, None, purchaser_name="A", recipient_name="B", face_cents=1000
        )
    assert [v["code"] for v in vouchers.list_vouchers(store, on=ON)] == [
        "GIFT0001",
        "GIFT0002",
    ]
    assert vouchers.list_vouchers(store, status="expired", on=ON) == []
    with pytest.raises(ValidationError, match="unknown voucher status"):
        vouchers.list_vouchers(store, status="lost")
    with pytest.raises(NotFoundError):
        vouchers.show_voucher(store, "GIFT9999")


def test_redeem_against_booking_in_parts(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store)  # party of two, 3600
    voucher = issue(line_store)
    view = vouchers.redeem_voucher(
        line_store,
        ACTOR,
        voucher["code"],
        amount_cents=2000,
        booking_ref=booking["reference"],
        on=ON + timedelta(days=1),
    )
    assert view["balance_cents"] == 3000
    assert view["redemptions"][0]["target"] == booking["reference"]
    # The booking only owes 1600 beyond voucher money now.
    with pytest.raises(ConflictError, match="owes"):
        vouchers.redeem_voucher(
            line_store,
            ACTOR,
            voucher["code"],
            amount_cents=1601,
            booking_ref=booking["reference"],
            on=ON + timedelta(days=1),
        )
    view = vouchers.redeem_voucher(
        line_store,
        ACTOR,
        voucher["code"],
        amount_cents=1600,
        booking_ref=booking["reference"],
        on=ON + timedelta(days=2),
    )
    assert view["balance_cents"] == 1400
    # Exactly one target, and never more than the balance.
    with pytest.raises(ValidationError, match="exactly one"):
        vouchers.redeem_voucher(
            line_store, ACTOR, voucher["code"], amount_cents=100, on=ON
        )
    with pytest.raises(ConflictError, match="holds"):
        vouchers.redeem_voucher(
            line_store,
            ACTOR,
            voucher["code"],
            amount_cents=1401,
            booking_ref=booking["reference"],
            on=ON + timedelta(days=2),
        )
    # A cancelled booking takes no voucher money.
    other = book(line_store, customer="Jo")
    tickets.set_booking_status(
        line_store, ACTOR, other["reference"], "cancelled", on=ON
    )
    with pytest.raises(ConflictError, match="cancelled"):
        vouchers.redeem_voucher(
            line_store,
            ACTOR,
            voucher["code"],
            amount_cents=100,
            booking_ref=other["reference"],
            on=ON + timedelta(days=2),
        )


def test_redeem_against_invoice_pays_it(store: Store) -> None:
    billing.add_customer(store, ACTOR, name="Wedding Party")
    invoice = billing.create_invoice(store, ACTOR, customer="C0001")
    billing.add_line(
        store, ACTOR, invoice["code"], description="Station hire", unit_cents=8000
    )
    voucher = issue(store, face=10000)
    # A draft invoice cannot be paid, by voucher or anything else.
    with pytest.raises(Exception, match="only an issued invoice"):
        vouchers.redeem_voucher(
            store,
            ACTOR,
            voucher["code"],
            amount_cents=3000,
            invoice_ref=invoice["code"],
            on=ON + timedelta(days=1),
        )
    # The failed redemption left the voucher untouched.
    assert (
        vouchers.show_voucher(store, voucher["code"], on=ON)["balance_cents"] == 10000
    )
    billing.issue_invoice(store, ACTOR, invoice["code"], on=ON)
    view = vouchers.redeem_voucher(
        store,
        ACTOR,
        voucher["code"],
        amount_cents=3000,
        invoice_ref=invoice["code"],
        on=ON + timedelta(days=1),
    )
    assert view["balance_cents"] == 7000
    paid = billing.show_invoice(store, invoice["code"], on=ON)
    assert paid["status"] == "part_paid"
    assert paid["paid_cents"] == 3000
    # Overpaying the invoice is refused and spends nothing.
    with pytest.raises(ConflictError, match="exceeds the balance"):
        vouchers.redeem_voucher(
            store,
            ACTOR,
            voucher["code"],
            amount_cents=5001,
            invoice_ref=invoice["code"],
            on=ON + timedelta(days=2),
        )
    view = vouchers.redeem_voucher(
        store,
        ACTOR,
        voucher["code"],
        amount_cents=5000,
        invoice_ref=invoice["code"],
        on=ON + timedelta(days=2),
    )
    assert view["balance_cents"] == 2000
    assert billing.show_invoice(store, invoice["code"], on=ON)["status"] == "paid"


def test_exhaustion_expiry_and_sweep(store: Store) -> None:
    billing.add_customer(store, ACTOR, name="Film Unit")
    invoice = billing.create_invoice(store, ACTOR, customer="C0001")
    billing.add_line(store, ACTOR, invoice["code"], description="Hire", unit_cents=2000)
    billing.issue_invoice(store, ACTOR, invoice["code"], on=ON)
    spent = issue(store, face=2000)
    view = vouchers.redeem_voucher(
        store,
        ACTOR,
        spent["code"],
        amount_cents=2000,
        invoice_ref=invoice["code"],
        on=ON + timedelta(days=1),
    )
    assert view["status"] == "exhausted" and view["balance_cents"] == 0
    with pytest.raises(ConflictError, match="exhausted"):
        vouchers.redeem_voucher(
            store,
            ACTOR,
            spent["code"],
            amount_cents=100,
            invoice_ref=invoice["code"],
            on=ON + timedelta(days=1),
        )
    old = issue(store, face=4000, months=1, recipient_name="Ana")
    assert old["expires_on"] == "2024-07-06"
    # Redeemable on the expiry date itself, not after.
    with pytest.raises(ConflictError, match="expired"):
        vouchers.redeem_voucher(
            store,
            ACTOR,
            old["code"],
            amount_cents=100,
            invoice_ref=invoice["code"],
            on=date(2024, 7, 7),
        )
    soon = vouchers.expiring_vouchers(store, within_days=30, on=ON)
    assert [v["code"] for v in soon["vouchers"]] == [old["code"]]
    assert soon["balance_cents"] == 4000
    swept = vouchers.sweep_vouchers(store, ACTOR, on=date(2024, 7, 7))
    assert swept["expired"] == [old["code"]]
    assert swept["breakage_cents"] == 4000
    assert vouchers.sweep_vouchers(store, ACTOR, on=date(2024, 7, 8))["expired"] == []
    view = vouchers.show_voucher(store, old["code"], on=date(2024, 7, 7))
    assert view["status"] == "expired" and view["redeemable"] is False


def test_transfer_and_cooling_off_cancel(store: Store) -> None:
    voucher = issue(store)
    moved = vouchers.transfer_voucher(
        store, ACTOR, voucher["code"], recipient_name="Priya", on=ON
    )
    assert moved["recipient_name"] == "Priya"
    with pytest.raises(ConflictError, match="already for"):
        vouchers.transfer_voucher(
            store, ACTOR, voucher["code"], recipient_name="Priya", on=ON
        )
    cancelled = vouchers.cancel_voucher(
        store, ACTOR, voucher["code"], on=ON + timedelta(days=14)
    )
    assert cancelled["status"] == "cancelled"
    assert cancelled["refund_cents"] == 5000
    assert cancelled["balance_cents"] == 0
    late = issue(store, recipient_name="Ana")
    with pytest.raises(ConflictError, match="cooling-off ended"):
        vouchers.cancel_voucher(store, ACTOR, late["code"], on=ON + timedelta(days=15))
    with pytest.raises(ValidationError, match="precede issue"):
        vouchers.cancel_voucher(store, ACTOR, late["code"], on=ON - timedelta(days=1))


def test_voucher_report(store: Store) -> None:
    billing.add_customer(store, ACTOR, name="Film Unit")
    invoice = billing.create_invoice(store, ACTOR, customer="C0001")
    billing.add_line(store, ACTOR, invoice["code"], description="Hire", unit_cents=9000)
    billing.issue_invoice(store, ACTOR, invoice["code"], on=ON)
    first = issue(store, face=5000)
    issue(store, face=3000, months=1, recipient_name="Ana")
    third = issue(store, face=2000, recipient_name="Jo")
    vouchers.redeem_voucher(
        store,
        ACTOR,
        first["code"],
        amount_cents=1500,
        invoice_ref=invoice["code"],
        on=ON + timedelta(days=2),
    )
    vouchers.cancel_voucher(store, ACTOR, third["code"], on=ON + timedelta(days=3))
    vouchers.sweep_vouchers(store, ACTOR, on=date(2024, 7, 7))
    report = vouchers.voucher_report(store, from_date=ON, to_date=date(2024, 12, 31))
    assert report["issued"] == 3 and report["issued_face_cents"] == 10000
    assert report["redemptions"] == 1 and report["redeemed_cents"] == 1500
    assert report["expired"] == 1 and report["breakage_cents"] == 3000
    assert report["cancelled"] == 1 and report["refund_cents"] == 2000
    assert report["outstanding_vouchers"] == 1
    assert report["outstanding_cents"] == 3500
    with pytest.raises(ValidationError, match="end precedes"):
        vouchers.voucher_report(store, from_date=ON + timedelta(days=1), to_date=ON)
