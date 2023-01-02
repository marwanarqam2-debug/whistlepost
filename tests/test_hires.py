from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_steam

from whistlepost import billing, hires, stock
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_hire(store: Store) -> None:
    add_steam(store, name="Bradley Manor")
    stock.set_locomotive_status(store, ACTOR, "7802", "operational", on=ON)
    billing.add_customer(
        store, ACTOR, name="Neighbour Railway", kind="organisation", code="NBRLY"
    )


def book(store: Store, **kw: object) -> dict:
    args: dict = {
        "locomotive_ref": "7802",
        "customer_ref": "NBRLY",
        "direction": "out",
        "starts_on": date(2026, 7, 1),
        "ends_on": date(2026, 7, 10),
        "daily_rate_cents": 85_000,
        "transport_cents": 120_000,
    }
    args.update(kw)
    return hires.book_hire(store, ACTOR, **args)  # type: ignore[arg-type]


def test_hire_billed_for_days_actually_held(line_store: Store) -> None:
    setup_hire(line_store)
    view = book(line_store)
    assert view["code"] == "HIR0001"
    assert view["booked_days"] == 10
    assert view["booked_total_cents"] == 10 * 85_000 + 120_000
    hires.arrive_hire(line_store, ACTOR, "HIR0001", on=date(2026, 7, 1))
    # Kept three days late: billed for thirteen days, not ten.
    view = hires.return_hire(line_store, ACTOR, "HIR0001", on=date(2026, 7, 13))
    assert view["billable_days"] == 13
    assert view["billed_cents"] == 13 * 85_000 + 120_000
    assert view["invoice"] is not None
    invoice = billing.show_invoice(line_store, view["invoice"], on=date(2026, 7, 13))
    assert invoice["total_cents"] == view["billed_cents"]
    with pytest.raises(ConflictError):  # no second return, no double bill
        hires.return_hire(line_store, ACTOR, "HIR0001", on=date(2026, 7, 14))


def test_overlapping_hires_refused(line_store: Store) -> None:
    setup_hire(line_store)
    book(line_store)
    with pytest.raises(ConflictError):
        book(line_store, starts_on=date(2026, 7, 10), ends_on=date(2026, 7, 20))
    view = book(line_store, starts_on=date(2026, 7, 11), ends_on=date(2026, 7, 20))
    assert view["code"] == "HIR0002"
    hires.cancel_hire(
        line_store, ACTOR, "HIR0001", reason="gala moved", on=date(2026, 5, 1)
    )
    # The cancelled slot is free again.
    view = book(line_store, starts_on=date(2026, 7, 1), ends_on=date(2026, 7, 10))
    assert view["code"] == "HIR0003"


def test_cancellation_fee_by_notice(line_store: Store) -> None:
    setup_hire(line_store)
    book(line_store)  # starts 2026-07-01, booked total 970_000
    view = hires.cancel_hire(
        line_store, ACTOR, "HIR0001", reason="early change", on=date(2026, 5, 15)
    )
    assert view["cancellation_fee_cents"] == 0  # 47 days notice
    assert view["cancellation_invoice"] is None
    book(line_store)
    view = hires.cancel_hire(
        line_store, ACTOR, "HIR0002", reason="late change", on=date(2026, 6, 20)
    )
    assert view["cancellation_fee_cents"] == 970_000 * 25 // 100  # 11 days
    assert view["cancellation_invoice"] is not None
    book(line_store)
    view = hires.cancel_hire(
        line_store, ACTOR, "HIR0003", reason="very late", on=date(2026, 6, 28)
    )
    assert view["cancellation_fee_cents"] == 970_000 * 50 // 100  # 3 days
    report = hires.hires_report(
        line_store, from_date=date(2026, 7, 1), to_date=date(2026, 7, 31)
    )
    assert report["cancelled"] == 3
    assert report["cancellation_fees_cents"] == 242_500 + 485_000


def test_hire_state_rules(line_store: Store) -> None:
    setup_hire(line_store)
    book(line_store)
    with pytest.raises(ConflictError):  # return before arrival
        hires.return_hire(line_store, ACTOR, "HIR0001", on=date(2026, 7, 2))
    hires.arrive_hire(line_store, ACTOR, "HIR0001", on=date(2026, 7, 1))
    with pytest.raises(ConflictError):  # cancel after arrival
        hires.cancel_hire(
            line_store, ACTOR, "HIR0001", reason="changed mind", on=date(2026, 7, 2)
        )
    with pytest.raises(ValidationError):  # return before arrival date
        hires.return_hire(line_store, ACTOR, "HIR0001", on=date(2026, 6, 30))
    with pytest.raises(ValidationError):
        book(
            line_store,
            starts_on=date(2026, 8, 10),
            ends_on=date(2026, 8, 1),
        )
    with pytest.raises(ValidationError):
        book(line_store, direction="sideways")
    assert len(hires.list_hires(line_store, direction="out")) == 1
    assert hires.show_hire(line_store, "HIR0001")["status"] == "active"
    with pytest.raises(ValidationError):
        hires.list_hires(line_store, status="lost")
    with pytest.raises(ValidationError):
        hires.hires_report(
            line_store, from_date=date(2026, 8, 1), to_date=date(2026, 7, 1)
        )
