from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import membership, retail
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def _stocked(store: Store) -> None:
    retail.add_product(
        store,
        ACTOR,
        code="TEA",
        name="Pot of tea",
        category="drink",
        station="ALP",
        price_cents=350,
        cost_cents=80,
        reorder_level=10,
    )
    retail.receive_stock(store, ACTOR, "TEA", quantity=50, on=ON)
    retail.add_product(
        store,
        ACTOR,
        code="GUIDE",
        name="Line guidebook",
        category="book",
        station="ALP",
        price_cents=895,
        cost_cents=400,
        reorder_level=5,
    )
    retail.receive_stock(store, ACTOR, "GUIDE", quantity=20, on=ON)


def test_sale_stock_and_member_discount(line_store: Store) -> None:
    _stocked(line_store)
    membership.add_type(
        line_store, ACTOR, code="STD", name="Standard", price_cents=3000
    )
    membership.join(line_store, ACTOR, name="Molly Member", type_ref="STD", on=ON)
    sale = retail.record_sale(
        line_store,
        ACTOR,
        station="ALP",
        lines=[("TEA", 2), ("GUIDE", 1)],
        member="M0001",
        payment_method="cash",
        on=ON,
    )
    assert sale["code"] == "SALE0001"
    assert sale["subtotal_cents"] == 2 * 350 + 895
    assert sale["discount_cents"] == 159  # 10% of 1595, floored
    assert sale["total_cents"] == 1595 - 159
    tea = retail.list_products(line_store, station="ALP")[1]
    assert tea["code"] == "TEA" and tea["stock_qty"] == 48
    # Overselling and wrong-station stock are refused.
    with pytest.raises(ConflictError, match="in stock"):
        retail.record_sale(
            line_store, ACTOR, station="ALP", lines=[("GUIDE", 99)], on=ON
        )
    with pytest.raises(ConflictError, match="stocked at ALP"):
        retail.record_sale(line_store, ACTOR, station="BEX", lines=[("TEA", 1)], on=ON)
    # Lapsed member: discount refused loudly.
    membership.lapse_sweep(line_store, ACTOR, on=date(2025, 7, 1))
    with pytest.raises(ConflictError, match="not in date"):
        retail.record_sale(
            line_store,
            ACTOR,
            station="ALP",
            lines=[("TEA", 1)],
            member="M0001",
            on=date(2025, 7, 1),
        )


def test_refund_restocks_and_reprice_snapshots(line_store: Store) -> None:
    _stocked(line_store)
    sale = retail.record_sale(
        line_store,
        ACTOR,
        station="ALP",
        lines=[("TEA", 3)],
        payment_method="cash",
        on=ON,
    )
    retail.reprice_product(line_store, ACTOR, "TEA", price_cents=400)
    # The sold line keeps the old price.
    listed = retail.list_sales(line_store, station="ALP")[0]
    assert listed["lines"][0]["unit_price_cents"] == 350
    refunded = retail.refund_sale(line_store, ACTOR, sale["code"], on=ON)
    assert refunded["status"] == "refunded"
    tea = [p for p in retail.list_products(line_store) if p["code"] == "TEA"][0]
    assert tea["stock_qty"] == 50
    with pytest.raises(ConflictError, match="already refunded"):
        retail.refund_sale(line_store, ACTOR, sale["code"], on=ON)


def test_stock_movements_and_weighted_cost(line_store: Store) -> None:
    retail.add_product(
        line_store,
        ACTOR,
        code="CAKE",
        name="Fruit cake",
        category="food",
        station="ALP",
        price_cents=450,
        reorder_level=5,
    )
    retail.receive_stock(
        line_store, ACTOR, "CAKE", quantity=10, unit_cost_cents=100, on=ON
    )
    view = retail.receive_stock(
        line_store, ACTOR, "CAKE", quantity=10, unit_cost_cents=200, on=ON
    )
    assert view["cost_cents"] == 150  # weighted average
    assert view["stock_qty"] == 20
    view = retail.adjust_stock(
        line_store, ACTOR, "CAKE", delta=-3, reason="stale", wastage=True, on=ON
    )
    assert view["stock_qty"] == 17
    with pytest.raises(ValidationError, match="wastage removes"):
        retail.adjust_stock(
            line_store, ACTOR, "CAKE", delta=1, reason="?", wastage=True, on=ON
        )
    with pytest.raises(ConflictError, match="cannot move"):
        retail.adjust_stock(line_store, ACTOR, "CAKE", delta=-99, reason="count", on=ON)
    retail.adjust_stock(line_store, ACTOR, "CAKE", delta=-13, reason="stocktake", on=ON)
    low = retail.list_products(line_store, low_stock_only=True)
    assert [p["code"] for p in low] == ["CAKE"]


def test_cash_up_and_report(line_store: Store) -> None:
    _stocked(line_store)
    retail.record_sale(
        line_store,
        ACTOR,
        station="ALP",
        lines=[("TEA", 2)],
        payment_method="cash",
        on=ON,
    )
    retail.record_sale(
        line_store,
        ACTOR,
        station="ALP",
        lines=[("GUIDE", 1)],
        payment_method="card",
        on=ON,
    )
    retail.adjust_stock(
        line_store, ACTOR, "TEA", delta=-2, reason="spilt", wastage=True, on=ON
    )
    cash_up = retail.cash_up(line_store, ACTOR, station="ALP", on=ON, counted_cents=650)
    assert cash_up["expected_cash_cents"] == 700
    assert cash_up["variance_cents"] == -50
    with pytest.raises(ConflictError, match="already cashed up"):
        retail.cash_up(line_store, ACTOR, station="ALP", on=ON, counted_cents=700)
    report = retail.retail_report(line_store, from_date=ON, to_date=date(2024, 6, 30))
    assert report["sales"] == 2
    assert report["takings_cents"] == 700 + 895
    # Margin: tea (350-80)*2 + guide (895-400) = 540 + 495.
    assert report["gross_margin_cents"] == 1035
    assert report["wastage_cents"] == 2 * 80
    assert report["cash_variance_cents"] == -50
    categories = {row["category"]: row["amount_cents"] for row in report["by_category"]}
    assert categories == {"book": 895, "drink": 700}
