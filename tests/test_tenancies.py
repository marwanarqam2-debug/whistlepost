from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import billing, tenancies
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store


def setup_tenancy(store: Store) -> None:
    tenancies.add_unit(
        store,
        ACTOR,
        code="ALP-CAFE",
        station_ref="ALP",
        name="Station cafe",
        kind="cafe",
        area_sqm=64,
    )
    billing.add_customer(
        store, ACTOR, name="Tea Room Ltd", kind="organisation", code="TEA"
    )


def reserve(store: Store, **kw: object) -> dict:
    args: dict = {
        "unit_ref": "ALP-CAFE",
        "tenant_ref": "TEA",
        "starts_on": date(2026, 4, 1),
        "ends_on": date(2027, 3, 31),
        "monthly_rent_cents": 80_000,
        "deposit_cents": 160_000,
    }
    args.update(kw)
    return tenancies.reserve_tenancy(store, ACTOR, **args)  # type: ignore[arg-type]


def test_let_charge_and_no_double_billing(line_store: Store) -> None:
    setup_tenancy(line_store)
    view = reserve(line_store)
    assert view["code"] == "TEN0001"
    assert view["rent_periods"] == 12
    with pytest.raises(ConflictError):  # the cafe is not let twice
        reserve(line_store, starts_on=date(2026, 9, 1), ends_on=date(2027, 8, 31))
    with pytest.raises(ConflictError):  # deposit exactly, or no keys
        tenancies.activate_tenancy(
            line_store, ACTOR, "TEN0001", deposit_paid_cents=80_000
        )
    view = tenancies.activate_tenancy(
        line_store,
        ACTOR,
        "TEN0001",
        deposit_paid_cents=160_000,
        on=date(2026, 3, 25),
    )
    assert view["status"] == "active"
    units = tenancies.list_units(line_store, on=date(2026, 4, 15))
    assert units[0]["occupied_by"] == "TEN0001"
    # Two months started by mid-May; both invoiced once.
    view = tenancies.charge_rent(line_store, ACTOR, "TEN0001", on=date(2026, 5, 15))
    assert len(view["invoiced_now"]) == 2
    assert view["rent_invoiced_cents"] == 160_000
    view = tenancies.charge_rent(line_store, ACTOR, "TEN0001", on=date(2026, 5, 16))
    assert view["invoiced_now"] == []  # the rent run is idempotent
    # Unpaid past the due date is arrears.
    view = tenancies.show_tenancy(line_store, "TEN0001", on=date(2026, 6, 15))
    assert view["arrears_cents"] == 160_000
    due = tenancies.tenancies_due(line_store, on=date(2026, 6, 15))
    assert [t["code"] for t in due["tenancies_in_arrears"]] == ["TEN0001"]
    assert due["vacant_units"] == []


def test_part_month_pro_rata_and_rent_review(line_store: Store) -> None:
    setup_tenancy(line_store)
    # 15 April to 14 October: first period a full month from the
    # 15th, last period clipped pro-rata.
    view = reserve(line_store, starts_on=date(2026, 4, 15), ends_on=date(2026, 10, 20))
    assert view["rent_periods"] == 7
    shown = tenancies.show_tenancy(line_store, "TEN0001")
    periods = shown["period_list"]
    assert periods[0]["amount_cents"] == 80_000
    # 15-20 Oct is 6 days of a 31-day period month.
    assert periods[-1]["amount_cents"] == 80_000 * 6 // 31
    tenancies.activate_tenancy(
        line_store, ACTOR, "TEN0001", deposit_paid_cents=160_000, on=date(2026, 4, 10)
    )
    tenancies.charge_rent(line_store, ACTOR, "TEN0001", on=date(2026, 5, 20))
    # Review lifts unbilled periods only; billed months keep theirs.
    view = tenancies.review_rent(
        line_store,
        ACTOR,
        "TEN0001",
        new_monthly_cents=88_000,
        from_on=date(2026, 4, 1),
    )
    assert view["monthly_rent_cents"] == 88_000
    shown = tenancies.show_tenancy(line_store, "TEN0001")
    assert shown["period_list"][0]["amount_cents"] == 80_000  # billed
    assert shown["period_list"][2]["amount_cents"] == 88_000  # unbilled


def test_end_settles_deposit_against_damage(line_store: Store) -> None:
    setup_tenancy(line_store)
    reserve(line_store)
    tenancies.activate_tenancy(
        line_store, ACTOR, "TEN0001", deposit_paid_cents=160_000, on=date(2026, 3, 25)
    )
    tenancies.charge_rent(line_store, ACTOR, "TEN0001", on=date(2026, 4, 1))
    invoice = tenancies.show_tenancy(line_store, "TEN0001")["period_list"][0]["invoice"]
    billing.pay_invoice(
        line_store,
        ACTOR,
        invoice,
        amount_cents=80_000,
        method="bank",
        on=date(2026, 4, 5),
    )
    view = tenancies.end_tenancy(
        line_store,
        ACTOR,
        "TEN0001",
        reason="term expired",
        dilapidations_cents=50_000,
        on=date(2027, 3, 31),
    )
    # Every started month was billed at the end; arrears eat the
    # deposit first, so nothing comes back and a balance is owed.
    assert view["status"] == "ended"
    assert view["deposit_refund_cents"] == 0
    assert view["balance_due_cents"] > 0
    # The unit is free to let again.
    view = reserve(line_store, starts_on=date(2027, 4, 1), ends_on=date(2028, 3, 31))
    assert view["code"] == "TEN0002"


def test_clean_end_refunds_deposit(line_store: Store) -> None:
    setup_tenancy(line_store)
    reserve(line_store, ends_on=date(2026, 6, 30))
    tenancies.activate_tenancy(
        line_store, ACTOR, "TEN0001", deposit_paid_cents=160_000, on=date(2026, 3, 25)
    )
    tenancies.charge_rent(line_store, ACTOR, "TEN0001", on=date(2026, 6, 30))
    for period in tenancies.show_tenancy(line_store, "TEN0001")["period_list"]:
        billing.pay_invoice(
            line_store,
            ACTOR,
            period["invoice"],
            amount_cents=period["amount_cents"],
            method="bank",
            on=date(2026, 6, 30),
        )
    view = tenancies.end_tenancy(
        line_store,
        ACTOR,
        "TEN0001",
        reason="term expired",
        dilapidations_cents=25_000,
        on=date(2026, 6, 30),
    )
    assert view["deposit_refund_cents"] == 160_000 - 25_000
    assert view["balance_due_cents"] == 0


def test_break_clause_and_validation(line_store: Store) -> None:
    setup_tenancy(line_store)
    with pytest.raises(ValidationError):  # break outside the term
        reserve(line_store, break_on=date(2027, 4, 1))
    reserve(line_store, break_on=date(2026, 10, 1))
    tenancies.activate_tenancy(
        line_store, ACTOR, "TEN0001", deposit_paid_cents=160_000, on=date(2026, 3, 25)
    )
    with pytest.raises(ConflictError):  # rent owed to the break date
        tenancies.end_tenancy(
            line_store,
            ACTOR,
            "TEN0001",
            reason="giving up the cafe",
            on=date(2026, 8, 1),
            early=True,
        )
    view = tenancies.end_tenancy(
        line_store,
        ACTOR,
        "TEN0001",
        reason="break exercised",
        on=date(2026, 10, 1),
        early=True,
    )
    assert view["status"] == "terminated"
    report = tenancies.tenancies_report(
        line_store, from_date=date(2026, 1, 1), to_date=date(2026, 12, 31)
    )
    assert report["tenancies"] == 1
    assert report["units"] == 1
