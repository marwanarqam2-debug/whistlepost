from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_retail import ON, _stocked

from whistlepost import billing, membership, reconciliation, retail
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store


def money_day(store: Store) -> None:
    """Cash and card sales, a donation, and an invoice paid by bank."""
    _stocked(store)
    retail.record_sale(
        store,
        ACTOR,
        station="ALP",
        lines=[("TEA", 2)],
        payment_method="cash",
        on=ON,
    )
    retail.record_sale(
        store,
        ACTOR,
        station="ALP",
        lines=[("GUIDE", 1)],
        payment_method="card",
        on=ON,
    )
    membership.record_donation(store, ACTOR, amount_cents=2500, donor_name="Tin", on=ON)
    billing.add_customer(store, ACTOR, name="Wedding Party")
    billing.create_invoice(store, ACTOR, customer="C0001")
    billing.add_line(store, ACTOR, "INV0001", description="Charter", unit_cents=40000)
    billing.issue_invoice(store, ACTOR, "INV0001", on=ON)
    billing.pay_invoice(
        store, ACTOR, "INV0001", amount_cents=40000, method="bank", on=ON
    )


def open_and_build(store: Store) -> dict:
    reconciliation.open_close(store, ACTOR, on=ON, tolerance_cents=500)
    return reconciliation.build(store, ACTOR, "CLS0001")


def count_all(store: Store, view: dict, delta: int = 0) -> dict:
    for line in view["lines"]:
        view = reconciliation.count_line(
            store,
            ACTOR,
            "CLS0001",
            source=line["source"],
            method=line["method"],
            counted_cents=line["expected_cents"] + delta,
        )
    return view


def test_build_count_and_close(line_store: Store) -> None:
    money_day(line_store)
    view = open_and_build(line_store)
    assert view["code"] == "CLS0001"
    assert view["status"] == "counting"
    lines = {(ln["source"], ln["method"]): ln["expected_cents"] for ln in view["lines"]}
    assert lines[("retail", "cash")] == 700
    assert lines[("retail", "card")] == 895
    assert lines[("donations", "other")] == 2500
    assert lines[("invoices", "bank")] == 40000
    assert view["expected_cents"] == 44095
    # Cash taken at ALP with no cash-up is named as an exception.
    assert any("no cash-up" in e for e in view["exceptions"])
    with pytest.raises(ConflictError, match="uncounted"):
        reconciliation.close_day(line_store, ACTOR, "CLS0001")
    view = count_all(line_store, view)
    assert view["variance_cents"] == 0
    view = reconciliation.close_day(line_store, ACTOR, "CLS0001")
    assert view["status"] == "closed"
    assert view["closed_by"] == ACTOR
    with pytest.raises(ConflictError, match="reopen"):
        reconciliation.build(line_store, ACTOR, "CLS0001")
    view = reconciliation.reopen(
        line_store, ACTOR, "CLS0001", note="late card batch found"
    )
    assert view["status"] == "counting"
    assert view["closed_by"] is None


def test_variance_beyond_tolerance_needs_explanation(
    line_store: Store,
) -> None:
    money_day(line_store)
    view = open_and_build(line_store)
    view = count_all(line_store, view)
    view = reconciliation.count_line(
        line_store,
        ACTOR,
        "CLS0001",
        source="retail",
        method="cash",
        counted_cents=100,
    )
    with pytest.raises(ConflictError, match="beyond tolerance"):
        reconciliation.close_day(line_store, ACTOR, "CLS0001")
    reconciliation.count_line(
        line_store,
        ACTOR,
        "CLS0001",
        source="retail",
        method="cash",
        counted_cents=100,
        note="float taken to the bank at noon",
    )
    view = reconciliation.close_day(line_store, ACTOR, "CLS0001")
    assert view["variance_cents"] == -600


def test_rebuild_keeps_counts_and_validation(line_store: Store) -> None:
    money_day(line_store)
    view = open_and_build(line_store)
    reconciliation.count_line(
        line_store,
        ACTOR,
        "CLS0001",
        source="retail",
        method="cash",
        counted_cents=700,
    )
    retail.record_sale(
        line_store,
        ACTOR,
        station="ALP",
        lines=[("TEA", 1)],
        payment_method="cash",
        on=ON,
    )
    view = reconciliation.build(line_store, ACTOR, "CLS0001")
    cash = next(
        ln
        for ln in view["lines"]
        if ln["source"] == "retail" and ln["method"] == "cash"
    )
    assert cash["expected_cents"] == 1050
    assert cash["counted_cents"] == 700  # count survived the rebuild
    with pytest.raises(ConflictError, match="already has day close"):
        reconciliation.open_close(line_store, ACTOR, on=ON)
    with pytest.raises(NotFoundError):
        reconciliation.show(line_store, "CLS9999")
    with pytest.raises(ValidationError):
        reconciliation.count_line(
            line_store,
            ACTOR,
            "CLS0001",
            source="banana",
            method="cash",
            counted_cents=1,
        )
    with pytest.raises(NotFoundError):
        reconciliation.count_line(
            line_store,
            ACTOR,
            "CLS0001",
            source="parking",
            method="cash",
            counted_cents=1,
        )
    with pytest.raises(ValidationError):
        reconciliation.list_closes(line_store, status="banana")
    with pytest.raises(ValidationError):
        reconciliation.close_report(
            line_store, from_date=ON, to_date=ON - timedelta(days=1)
        )
    report = reconciliation.close_report(
        line_store, from_date=ON, to_date=ON + timedelta(days=6)
    )
    assert report["closes"] == 1
    assert report["by_source"]["invoices"]["expected_cents"] == 40000
    assert report["by_method"]["bank"]["expected_cents"] == 40000
    assert date(2024, 6, 6) == ON
