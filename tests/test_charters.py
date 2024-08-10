from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_steam
from test_trains import ready_passenger

from whistlepost import billing, charters, stock, trains
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2024, 6, 1)
HIRE = date(2024, 7, 11)


def _customer(store: Store, name: str = "Wedding Party") -> str:
    return str(billing.add_customer(store, ACTOR, name=name)["code"])


def _charter_train(store: Store, party: int = 80) -> dict:
    return charters.create_charter(
        store,
        ACTOR,
        customer="C0001",
        kind="charter_train",
        hire_date=HIRE,
        starts_min=10 * 60,
        ends_min=13 * 60,
        party_size=party,
        formation="SET-A",
        from_station="ALP",
        to_station="CIN",
        on=ON,
    )


def test_charter_train_full_cycle(line_store: Store) -> None:
    ready_passenger(line_store)
    _customer(line_store)
    view = _charter_train(line_store)
    assert view["code"] == "CH0001"
    assert view["status"] == "enquiry"
    with pytest.raises(TransitionError):  # not quoted yet
        charters.confirm_charter(line_store, ACTOR, "CH0001", on=ON)
    charters.quote_charter(
        line_store, ACTOR, "CH0001", price_cents=250000, deposit_cents=50000
    )
    view = charters.confirm_charter(line_store, ACTOR, "CH0001", on=ON)
    assert view["status"] == "confirmed"
    deposit = view["invoices"][0]
    assert deposit["source_type"] == "charter_deposit"
    assert deposit["total_cents"] == 50000
    assert deposit["due_on"] == "2024-06-08"
    billing.pay_invoice(line_store, ACTOR, deposit["code"], amount_cents=50000, on=ON)
    with pytest.raises(ConflictError):  # cannot complete before the day
        charters.complete_charter(line_store, ACTOR, "CH0001", on=ON)
    view = charters.complete_charter(line_store, ACTOR, "CH0001", on=HIRE)
    assert view["status"] == "completed"
    balance = [i for i in view["invoices"] if i["source_type"] == "charter_balance"][0]
    assert balance["total_cents"] == 200000
    report = charters.charter_report(
        line_store, from_date=ON, to_date=date(2024, 7, 31)
    )
    assert report["confirmed_value_cents"] == 250000
    assert report["deposits_cents"] == 50000


def test_charter_confirm_conflicts(line_store: Store) -> None:
    ready_passenger(line_store)
    _customer(line_store)
    # Party larger than the 128 seats.
    _charter_train(line_store, party=200)
    charters.quote_charter(line_store, ACTOR, "CH0001", price_cents=100000)
    with pytest.raises(FitnessError, match="seats"):
        charters.confirm_charter(line_store, ACTOR, "CH0001", on=ON)
    charters.cancel_charter(line_store, ACTOR, "CH0001", on=ON)
    # A timetabled service on the single line blocks the window.
    trains.plan_service(
        line_store,
        ACTOR,
        code="2A01",
        service_date=HIRE,
        formation_ref="SET-A",
        from_station="ALP",
        to_station="CIN",
        depart_min=11 * 60,
        arrive_min=12 * 60,
    )
    _charter_train(line_store)
    charters.quote_charter(line_store, ACTOR, "CH0002", price_cents=100000)
    with pytest.raises(FitnessError, match="2A01"):
        charters.confirm_charter(line_store, ACTOR, "CH0002", on=ON)


def test_footplate_rules(line_store: Store) -> None:
    add_steam(line_store, "7802")
    stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    _customer(line_store, "Birthday Driver")
    with pytest.raises(ValidationError, match="footplate carries"):
        charters.create_charter(
            line_store,
            ACTOR,
            customer="C0001",
            kind="footplate",
            hire_date=HIRE,
            starts_min=600,
            ends_min=660,
            party_size=3,
            locomotive="7802",
            on=ON,
        )
    view = charters.create_charter(
        line_store,
        ACTOR,
        customer="C0001",
        kind="footplate",
        hire_date=HIRE,
        starts_min=600,
        ends_min=660,
        party_size=2,
        locomotive="7802",
        on=ON,
    )
    charters.quote_charter(
        line_store, ACTOR, view["code"], price_cents=35000, deposit_cents=35000
    )
    charters.confirm_charter(line_store, ACTOR, view["code"], on=ON)
    # Second footplate on the same locomotive, overlapping: refused.
    other = charters.create_charter(
        line_store,
        ACTOR,
        customer="C0001",
        kind="footplate",
        hire_date=HIRE,
        starts_min=630,
        ends_min=690,
        party_size=1,
        locomotive="7802",
        on=ON,
    )
    charters.quote_charter(line_store, ACTOR, other["code"], price_cents=35000)
    with pytest.raises(FitnessError, match="already hired"):
        charters.confirm_charter(line_store, ACTOR, other["code"], on=ON)


def test_station_event_and_blocked_customer(line_store: Store) -> None:
    _customer(line_store, "Village Fete")
    view = charters.create_charter(
        line_store,
        ACTOR,
        customer="C0001",
        kind="station_event",
        hire_date=HIRE,
        starts_min=600,
        ends_min=900,
        party_size=120,
        station="ALP",
        on=ON,
    )
    charters.quote_charter(line_store, ACTOR, view["code"], price_cents=40000)
    charters.confirm_charter(line_store, ACTOR, view["code"], on=ON)
    clash = charters.create_charter(
        line_store,
        ACTOR,
        customer="C0001",
        kind="station_event",
        hire_date=HIRE,
        starts_min=800,
        ends_min=1000,
        party_size=10,
        station="ALP",
        on=ON,
    )
    charters.quote_charter(line_store, ACTOR, clash["code"], price_cents=10000)
    with pytest.raises(FitnessError, match="already hired"):
        charters.confirm_charter(line_store, ACTOR, clash["code"], on=ON)
    billing.set_customer_status(line_store, ACTOR, "C0001", "blocked")
    with pytest.raises(ConflictError, match="blocked"):
        charters.create_charter(
            line_store,
            ACTOR,
            customer="C0001",
            kind="station_event",
            hire_date=HIRE,
            starts_min=60,
            ends_min=120,
            station="BEX",
            on=ON,
        )


def test_cancellation_tiers(line_store: Store) -> None:
    assert charters.cancellation_fee_cents(50000, 45) == 0
    assert charters.cancellation_fee_cents(50000, 30) == 0
    assert charters.cancellation_fee_cents(50000, 29) == 25000
    assert charters.cancellation_fee_cents(50000, 7) == 25000
    assert charters.cancellation_fee_cents(50000, 6) == 50000
    _customer(line_store)
    # Unpaid deposit, short notice: deposit invoice voided, fee invoiced.
    view = charters.create_charter(
        line_store,
        ACTOR,
        customer="C0001",
        kind="station_event",
        hire_date=date(2024, 6, 20),
        starts_min=600,
        ends_min=900,
        party_size=50,
        station="ALP",
        on=ON,
    )
    charters.quote_charter(
        line_store, ACTOR, view["code"], price_cents=100000, deposit_cents=40000
    )
    confirmed = charters.confirm_charter(line_store, ACTOR, view["code"], on=ON)
    deposit_code = confirmed["invoices"][0]["code"]
    cancelled = charters.cancel_charter(
        line_store,
        ACTOR,
        view["code"],
        on=date(2024, 6, 10),
        reason="rain forecast",
    )
    assert cancelled["cancellation_fee_cents"] == 20000  # 10 days: 50%
    assert cancelled["refund_due_cents"] == 0
    assert billing.show_invoice(line_store, deposit_code)["status"] == "void"
    fee = [
        i for i in cancelled["invoices"] if i["source_type"] == "charter_cancellation"
    ][0]
    assert fee["total_cents"] == 20000
    # Paid deposit, long notice: full refund due, no fee invoice.
    view = charters.create_charter(
        line_store,
        ACTOR,
        customer="C0001",
        kind="station_event",
        hire_date=date(2024, 9, 1),
        starts_min=600,
        ends_min=900,
        party_size=50,
        station="ALP",
        on=ON,
    )
    charters.quote_charter(
        line_store, ACTOR, view["code"], price_cents=100000, deposit_cents=40000
    )
    confirmed = charters.confirm_charter(line_store, ACTOR, view["code"], on=ON)
    billing.pay_invoice(
        line_store,
        ACTOR,
        confirmed["invoices"][0]["code"],
        amount_cents=40000,
        on=ON,
    )
    cancelled = charters.cancel_charter(line_store, ACTOR, view["code"], on=ON)
    assert cancelled["cancellation_fee_cents"] == 0
    assert cancelled["refund_due_cents"] == 40000


def test_cancellation_part_paid_deposit(line_store: Store) -> None:
    _customer(line_store)
    view = charters.create_charter(
        line_store,
        ACTOR,
        customer="C0001",
        kind="station_event",
        hire_date=date(2024, 6, 20),
        starts_min=600,
        ends_min=900,
        party_size=50,
        station="ALP",
        on=ON,
    )
    charters.quote_charter(
        line_store, ACTOR, view["code"], price_cents=100000, deposit_cents=40000
    )
    confirmed = charters.confirm_charter(line_store, ACTOR, view["code"], on=ON)
    deposit_code = confirmed["invoices"][0]["code"]
    billing.pay_invoice(line_store, ACTOR, deposit_code, amount_cents=10000, on=ON)
    # 5 days' notice: fee is the whole deposit; 10000 paid, 30000 short.
    cancelled = charters.cancel_charter(
        line_store, ACTOR, view["code"], on=date(2024, 6, 15)
    )
    assert cancelled["cancellation_fee_cents"] == 40000
    assert cancelled["refund_due_cents"] == 0
    deposit = billing.show_invoice(line_store, deposit_code)
    assert deposit["status"] == "paid"  # credited down to money moved
    assert deposit["balance_cents"] == 0
    fee = [
        i for i in cancelled["invoices"] if i["source_type"] == "charter_cancellation"
    ][0]
    assert fee["total_cents"] == 30000


def test_create_validation(line_store: Store) -> None:
    _customer(line_store)
    with pytest.raises(ValidationError, match="in the past"):
        charters.create_charter(
            line_store,
            ACTOR,
            customer="C0001",
            kind="station_event",
            hire_date=date(2024, 5, 1),
            starts_min=600,
            ends_min=900,
            station="ALP",
            on=ON,
        )
    with pytest.raises(ValidationError, match="needs --formation"):
        charters.create_charter(
            line_store,
            ACTOR,
            customer="C0001",
            kind="charter_train",
            hire_date=HIRE,
            starts_min=600,
            ends_min=900,
            on=ON,
        )
    with pytest.raises(ValidationError, match="deposit cannot exceed"):
        view = charters.create_charter(
            line_store,
            ACTOR,
            customer="C0001",
            kind="station_event",
            hire_date=HIRE,
            starts_min=600,
            ends_min=900,
            station="ALP",
            on=ON,
        )
        charters.quote_charter(
            line_store, ACTOR, view["code"], price_cents=100, deposit_cents=200
        )
    listed = charters.list_charters(line_store, status="enquiry")
    assert len(listed) == 1
