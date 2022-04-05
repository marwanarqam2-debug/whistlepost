from datetime import date

import pytest
from conftest import ACTOR
from test_crew import plan_train
from test_trains import ON, ready_passenger

from whistlepost import billing, charters, groups, tickets
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store

BOOKED = date(2026, 5, 1)  # 36 days before travel


def setup_group_train(store: Store) -> None:
    ready_passenger(store)  # 128 seats in two 64-seat carriages
    plan_train(store)  # 2A01 on ON
    billing.add_customer(store, ACTOR, name="Riverside School", kind="organisation")
    tickets.add_fare(
        store,
        ACTOR,
        code="CH-RTN",
        name="Child return",
        category="child",
        journey="return",
        price_cents=800,
    )
    tickets.add_fare(
        store,
        ACTOR,
        code="AD-RTN",
        name="Adult return",
        category="adult",
        journey="return",
        price_cents=1800,
    )
    tickets.add_fare(
        store,
        ACTOR,
        code="GRP-RTN",
        name="Group return",
        category="group",
        journey="return",
        price_cents=1200,
        group_min=10,
    )


def create(store: Store, **kw: object) -> dict:
    args: dict = {
        "customer": "C0001",
        "service_ref": "2A01",
        "lines": [("CH-RTN", 30), ("AD-RTN", 4)],
        "organiser": "Ms Patel",
        "service_date": ON,
        "on": BOOKED,
    }
    args.update(kw)
    return groups.create_group(store, ACTOR, **args)  # type: ignore[arg-type]


def pay_charge(store: Store, view: dict, source: str, on: date = BOOKED) -> None:
    invoice = next(i for i in view["invoices"] if i["source_type"] == source)
    billing.pay_invoice(
        store, ACTOR, invoice["code"], amount_cents=invoice["balance_cents"], on=on
    )


def test_group_full_cycle(line_store: Store) -> None:
    setup_group_train(line_store)
    view = create(line_store)
    assert view["code"] == "GRP0001"
    assert view["status"] == "provisional"
    assert view["paying_passengers"] == 34
    assert view["free_places"] == 1  # one organiser place per 20 paying
    assert view["party_size"] == 35
    assert view["total_cents"] == 30 * 800 + 4 * 1800
    assert view["deposit_cents"] == 7800  # 25%
    assert view["hold_expires_on"] == "2026-05-15"
    # Amending the provisional hold reprices lines and free places.
    view = groups.amend_group(
        line_store, ACTOR, "GRP0001", lines=[("CH-RTN", 40), ("AD-RTN", 4)]
    )
    assert view["party_size"] == 46 and view["free_places"] == 2
    assert view["total_cents"] == 39200 and view["deposit_cents"] == 9800
    view = groups.request_deposit(line_store, ACTOR, "GRP0001", on=BOOKED)
    assert view["status"] == "deposit_pending"
    deposit = view["invoices"][0]
    assert deposit["source_type"] == "group_deposit"
    assert deposit["total_cents"] == 9800
    assert deposit["due_on"] == "2026-05-08"
    with pytest.raises(ConflictError, match="outstanding"):
        groups.confirm_group(line_store, ACTOR, "GRP0001", on=BOOKED)
    pay_charge(line_store, view, "group_deposit")
    view = groups.confirm_group(line_store, ACTOR, "GRP0001", on=date(2026, 5, 2))
    assert view["status"] == "confirmed"
    balance = next(i for i in view["invoices"] if i["source_type"] == "group_balance")
    assert balance["total_cents"] == 29400
    assert balance["due_on"] == "2026-05-16"
    with pytest.raises(ConflictError, match="cannot complete before"):
        groups.complete_group(line_store, ACTOR, "GRP0001", on=date(2026, 5, 20))
    with pytest.raises(ConflictError, match="outstanding"):
        groups.complete_group(line_store, ACTOR, "GRP0001", on=ON)
    pay_charge(line_store, view, "group_balance", on=date(2026, 5, 10))
    view = groups.complete_group(line_store, ACTOR, "GRP0001", on=ON)
    assert view["status"] == "completed"


def test_group_seats_count_against_individual_sales(line_store: Store) -> None:
    setup_group_train(line_store)
    create(line_store, lines=[("GRP-RTN", 100)])  # 100 paying + 5 free
    avail = tickets.availability(line_store, "2A01", on=ON)
    assert avail["taken"] == 105 and avail["available"] == 23
    with pytest.raises(FitnessError, match="only 23 of 128"):
        tickets.create_booking(
            line_store,
            ACTOR,
            service_ref="2A01",
            fare_ref="AD-RTN",
            customer_name="Sam",
            party_size=24,
            on=ON,
        )
    # Cancelling the provisional hold frees the train, free of charge.
    view = groups.cancel_group(line_store, ACTOR, "GRP0001", on=BOOKED)
    assert view["cancellation_fee_cents"] == 0
    assert tickets.availability(line_store, "2A01", on=ON)["available"] == 128


def test_group_validation_and_reserved_carriage(line_store: Store) -> None:
    setup_group_train(line_store)
    with pytest.raises(ValidationError, match="at least 10 paying"):
        create(line_store, lines=[("AD-RTN", 9)])
    with pytest.raises(ValidationError, match="appears twice"):
        create(line_store, lines=[("CH-RTN", 20), ("CH-RTN", 5)])
    with pytest.raises(ValidationError, match="at least 10 passengers"):
        create(line_store, lines=[("GRP-RTN", 5), ("CH-RTN", 20)])
    view = create(line_store, reserved_vehicle="SET-A-1")
    assert view["reserved_vehicle"] == "SET-A-1"
    with pytest.raises(ConflictError, match="already reserved by GRP0001"):
        create(line_store, reserved_vehicle="SET-A-1")
    with pytest.raises(FitnessError, match="does not fit"):
        create(line_store, lines=[("CH-RTN", 70)], reserved_vehicle="SET-A-2")


def test_hold_expiry(line_store: Store) -> None:
    setup_group_train(line_store)
    create(line_store)
    with pytest.raises(ConflictError, match="hold expired"):
        groups.request_deposit(line_store, ACTOR, "GRP0001", on=date(2026, 5, 16))
    expired = groups.expire_holds(line_store, ACTOR, on=date(2026, 5, 16))
    assert [g["code"] for g in expired] == ["GRP0001"]
    assert expired[0]["status"] == "expired"
    assert tickets.availability(line_store, "2A01", on=ON)["available"] == 128


def test_cancel_unpaid_deposit_invoices_the_fee(line_store: Store) -> None:
    setup_group_train(line_store)
    create(line_store)
    groups.request_deposit(line_store, ACTOR, "GRP0001", on=BOOKED)
    # 20 days' notice: fee is the deposit, nothing was paid.
    view = groups.cancel_group(line_store, ACTOR, "GRP0001", on=date(2026, 5, 17))
    assert view["cancellation_fee_cents"] == 7800
    assert view["refund_due_cents"] == 0
    by_source = {i["source_type"]: i for i in view["invoices"]}
    assert by_source["group_deposit"]["status"] == "void"
    assert by_source["group_cancellation"]["total_cents"] == 7800
    assert by_source["group_cancellation"]["status"] == "issued"


def test_cancel_early_refunds_everything_paid(line_store: Store) -> None:
    setup_group_train(line_store)
    create(line_store)
    view = groups.request_deposit(line_store, ACTOR, "GRP0001", on=BOOKED)
    pay_charge(line_store, view, "group_deposit")
    view = groups.confirm_group(line_store, ACTOR, "GRP0001", on=BOOKED)
    pay_charge(line_store, view, "group_balance")
    # 32 days' notice: no fee, the whole value is refund due.
    view = groups.cancel_group(line_store, ACTOR, "GRP0001", on=date(2026, 5, 5))
    assert view["cancellation_fee_cents"] == 0
    assert view["refund_due_cents"] == 31200


def test_cancel_late_fee_beyond_deposit(line_store: Store) -> None:
    setup_group_train(line_store)
    create(line_store)
    view = groups.request_deposit(line_store, ACTOR, "GRP0001", on=BOOKED)
    pay_charge(line_store, view, "group_deposit")
    groups.confirm_group(line_store, ACTOR, "GRP0001", on=BOOKED)
    # 3 days' notice: fee 75% of value; balance invoice voided, the
    # shortfall over the paid deposit invoiced as cancellation fee.
    view = groups.cancel_group(line_store, ACTOR, "GRP0001", on=date(2026, 6, 3))
    assert view["cancellation_fee_cents"] == 31200 * 3 // 4
    assert view["refund_due_cents"] == 0
    by_source = {i["source_type"]: i for i in view["invoices"]}
    assert by_source["group_balance"]["status"] == "void"
    assert by_source["group_cancellation"]["total_cents"] == 23400 - 7800


def test_group_report_and_charter_invoice_isolation(line_store: Store) -> None:
    setup_group_train(line_store)
    create(line_store)
    groups.request_deposit(line_store, ACTOR, "GRP0001", on=BOOKED)
    report = groups.group_report(line_store, from_date=ON, to_date=ON)
    assert report["groups"] == 1
    assert report["passengers"] == 35
    assert report["value_cents"] == 31200
    assert report["outstanding_cents"] == 7800
    # A group charge must not leak into a charter's invoice detail just
    # because both records share id 1.
    charters.create_charter(
        line_store,
        ACTOR,
        customer="C0001",
        kind="footplate",
        hire_date=date(2026, 7, 11),
        starts_min=600,
        ends_min=660,
        locomotive="7802",
        on=BOOKED,
    )
    assert charters.show_charter(line_store, "CH0001")["invoices"] == []
    listed = groups.list_groups(line_store, status="deposit_pending")
    assert [g["code"] for g in listed] == ["GRP0001"]
