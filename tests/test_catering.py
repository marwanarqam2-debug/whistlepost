from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import catering, retail
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store


def stocked(store: Store) -> None:
    retail.add_product(
        store,
        ACTOR,
        code="TEA",
        name="Pot of tea",
        category="drink",
        station="ALP",
        price_cents=350,
        cost_cents=80,
    )
    retail.receive_stock(store, ACTOR, "TEA", quantity=20, on=ON)
    retail.add_product(
        store,
        ACTOR,
        code="SCONE",
        name="Cream scone",
        category="food",
        station="ALP",
        price_cents=450,
        cost_cents=150,
    )
    retail.receive_stock(store, ACTOR, "SCONE", quantity=10, on=ON)
    retail.add_product(
        store,
        ACTOR,
        code="GUIDE",
        name="Line guidebook",
        category="book",
        station="ALP",
        price_cents=895,
        cost_cents=400,
    )
    retail.add_product(
        store,
        ACTOR,
        code="BEXBUN",
        name="Bexhill bun",
        category="food",
        station="BEX",
        price_cents=300,
        cost_cents=100,
    )


def place(store: Store, booking: dict, **kw: object) -> dict:
    args: dict = {
        "booking_ref": booking["reference"],
        "serve_station": "BEX",
        "lines": [("TEA", 2), ("SCONE", 1)],
        "on": ON - timedelta(days=3),
    }
    args.update(kw)
    return catering.place_order(store, ACTOR, **args)  # type: ignore[arg-type]


def stock(store: Store, code: str) -> int:
    return int(retail.get_product(store, code)["stock_qty"])


def test_place_pay_and_stock_moves(line_store: Store) -> None:
    setup_train(line_store)
    stocked(line_store)
    booking = book(line_store, party=2)
    order = place(line_store, booking)
    assert order["code"] == "CAT0001"
    assert order["total_cents"] == 2 * 350 + 450
    assert order["lines"][0]["line_total_cents"] == 700
    # Placing alone does not touch stock; paying does, exactly.
    assert stock(line_store, "TEA") == 20
    with pytest.raises(ConflictError, match="exact"):
        catering.pay_order(
            line_store, ACTOR, order["code"], amount_cents=1000, method="card"
        )
    paid = catering.pay_order(
        line_store,
        ACTOR,
        order["code"],
        amount_cents=1150,
        method="card",
        on=ON - timedelta(days=3),
    )
    assert paid["status"] == "paid"
    assert stock(line_store, "TEA") == 18
    assert stock(line_store, "SCONE") == 9
    kitchen = catering.kitchen_list(line_store, on=ON)
    assert {r["product"]: r["quantity"] for r in kitchen["to_prepare"]} == {
        "SCONE": 1,
        "TEA": 2,
    }
    with pytest.raises(ValidationError, match="cannot be preparing"):
        catering.set_order_status(
            line_store,
            ACTOR,
            order["code"],
            status="preparing",
            on=ON - timedelta(days=1),
        )
    catering.set_order_status(
        line_store, ACTOR, order["code"], status="preparing", on=ON
    )
    served = catering.set_order_status(
        line_store, ACTOR, order["code"], status="served", on=ON
    )
    assert served["status"] == "served"
    with pytest.raises(TransitionError):
        catering.cancel_order(line_store, ACTOR, order["code"], on=ON)


def test_order_rules(line_store: Store) -> None:
    setup_train(line_store)
    stocked(line_store)
    booking = book(line_store, party=2)
    with pytest.raises(ValidationError, match="day before"):
        place(line_store, booking, on=ON)
    with pytest.raises(ValidationError, match="allergy note"):
        place(line_store, booking, allergy=True, dietary_notes="")
    with pytest.raises(ValidationError, match="food and drink"):
        place(line_store, booking, lines=[("GUIDE", 1)])
    with pytest.raises(ValidationError, match="loads catering at ALP"):
        place(line_store, booking, lines=[("BEXBUN", 1)])
    with pytest.raises(ValidationError, match="twice"):
        place(line_store, booking, lines=[("TEA", 1), ("TEA", 1)])
    with pytest.raises(ValidationError, match="at least one line"):
        place(line_store, booking, lines=[])
    allergic = place(
        line_store,
        booking,
        allergy=True,
        dietary_notes="no nuts anywhere near the scones",
    )
    assert allergic["allergy"] is True
    catering.pay_order(
        line_store, ACTOR, allergic["code"], amount_cents=1150, method="cash"
    )
    kitchen = catering.kitchen_list(line_store, on=ON)
    assert kitchen["allergy_orders"] == [allergic["code"]]
    with pytest.raises(NotFoundError):
        catering.show_order(line_store, "CAT9999")


def test_cancel_refunds_and_restocks(line_store: Store) -> None:
    setup_train(line_store)
    stocked(line_store)
    assert catering.refund_for(1000, days_before=2) == 1000
    assert catering.refund_for(1000, days_before=1) == 500
    assert catering.refund_for(1000, days_before=0) == 0
    booking = book(line_store, party=2)
    order = place(line_store, booking)
    catering.pay_order(
        line_store, ACTOR, order["code"], amount_cents=1150, method="card"
    )
    assert stock(line_store, "TEA") == 18
    cancelled = catering.cancel_order(
        line_store, ACTOR, order["code"], on=ON - timedelta(days=1)
    )
    assert cancelled["refund_cents"] == 575
    assert stock(line_store, "TEA") == 20  # not yet made, back on shelf
    # Unpaid order cancels free.
    order2 = place(line_store, booking, lines=[("TEA", 1)])
    cancelled2 = catering.cancel_order(
        line_store, ACTOR, order2["code"], on=ON - timedelta(days=2)
    )
    assert cancelled2["refund_cents"] == 0


def test_oversell_and_no_show(line_store: Store) -> None:
    setup_train(line_store)
    stocked(line_store)
    booking = book(line_store, party=2)
    greedy = place(line_store, booking, lines=[("SCONE", 11)])
    with pytest.raises(ConflictError, match="in stock"):
        catering.pay_order(
            line_store,
            ACTOR,
            greedy["code"],
            amount_cents=11 * 450,
            method="card",
        )
    assert stock(line_store, "SCONE") == 10  # nothing half-taken
    order = place(line_store, booking, lines=[("TEA", 1)])
    catering.pay_order(
        line_store, ACTOR, order["code"], amount_cents=350, method="bank"
    )
    gone = catering.set_order_status(
        line_store, ACTOR, order["code"], status="no_show", on=ON
    )
    assert gone["status"] == "no_show" and gone["refund_cents"] == 0


def test_report(line_store: Store) -> None:
    setup_train(line_store)
    stocked(line_store)
    booking = book(line_store, party=2)
    order = place(line_store, booking)
    catering.pay_order(
        line_store, ACTOR, order["code"], amount_cents=1150, method="card"
    )
    report = catering.catering_report(
        line_store, from_date=date(2024, 6, 1), to_date=date(2024, 6, 30)
    )
    assert report["orders"] == 1 and report["items"] == 3
    assert report["collected_cents"] == 1150
    assert report["gross_margin_cents"] == 2 * (350 - 80) + (450 - 150)
    assert catering.list_orders(line_store, status="paid", on=ON)
    with pytest.raises(ValidationError):
        catering.list_orders(line_store, status="eaten")
    with pytest.raises(ValidationError):
        catering.catering_report(
            line_store, from_date=date(2024, 7, 1), to_date=date(2024, 6, 1)
        )
