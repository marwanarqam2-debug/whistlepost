from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_steam

from whistlepost import fuel, stock, trains
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 1)


def add_diesel(store: Store) -> dict:
    return stock.add_locomotive(
        store,
        ACTOR,
        number="D1",
        kind="diesel",
        wheel_arrangement="B",
        weight_kg=30000,
        max_trailing_kg=150000,
        max_speed_kmh=45,
        tractive_effort_deci_kn=600,
        exam_due=date(2024, 12, 1),
        home_station="ALP",
    )


def coal_stock(store: Store) -> dict:
    return fuel.configure_stock(
        store,
        ACTOR,
        station="ALP",
        commodity="coal",
        capacity=20000,
        reorder_level=3000,
        opening_quantity=10000,
        unit_cost_cents=30,
    )


def test_configure_facility_rules(line_store: Store) -> None:
    view = coal_stock(line_store)
    assert view["quantity"] == 10000
    assert view["value_cents"] == 300000
    assert view["low"] is False
    # CIN has neither coal stage nor water column.
    with pytest.raises(ConflictError):
        fuel.configure_stock(
            line_store, ACTOR, station="CIN", commodity="coal", capacity=1000
        )
    with pytest.raises(ConflictError):
        fuel.configure_stock(
            line_store, ACTOR, station="CIN", commodity="water", capacity=1000
        )
    # A diesel tank can go anywhere open.
    diesel = fuel.configure_stock(
        line_store, ACTOR, station="CIN", commodity="diesel", capacity=5000
    )
    assert diesel["unit"] == "litres"
    with pytest.raises(ValidationError):
        fuel.configure_stock(
            line_store,
            ACTOR,
            station="ALP",
            commodity="coal",
            capacity=1000,
            reorder_level=1000,
        )
    with pytest.raises(ValidationError):
        fuel.configure_stock(
            line_store, ACTOR, station="ALP", commodity="peat", capacity=1000
        )


def test_configure_resize_rules(line_store: Store) -> None:
    coal_stock(line_store)
    resized = fuel.configure_stock(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        capacity=30000,
        reorder_level=5000,
    )
    assert resized["capacity"] == 30000
    assert resized["quantity"] == 10000
    with pytest.raises(ConflictError):  # below what's in the pile
        fuel.configure_stock(
            line_store, ACTOR, station="ALP", commodity="coal", capacity=5000
        )
    with pytest.raises(ConflictError):  # opening only on creation
        fuel.configure_stock(
            line_store,
            ACTOR,
            station="ALP",
            commodity="coal",
            capacity=30000,
            opening_quantity=10,
        )


def test_delivery_weighted_average_and_overflow(line_store: Store) -> None:
    coal_stock(line_store)
    move = fuel.record_delivery(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        quantity=10000,
        unit_cost_cents=50,
        on=ON,
        note="summer stockpile",
    )
    assert move["total_cents"] == 500000
    stocks = fuel.list_stocks(line_store, commodity="coal")
    assert stocks[0]["quantity"] == 20000
    assert stocks[0]["avg_unit_cost_cents"] == 40  # (10k*30 + 10k*50) / 20k
    with pytest.raises(ConflictError):  # pile is full
        fuel.record_delivery(
            line_store, ACTOR, station="ALP", commodity="coal", quantity=1, on=ON
        )
    with pytest.raises(NotFoundError):  # never configured
        fuel.record_delivery(
            line_store, ACTOR, station="BEX", commodity="coal", quantity=1, on=ON
        )


def test_issue_rules(line_store: Store) -> None:
    coal_stock(line_store)
    add_steam(line_store)
    add_diesel(line_store)
    move = fuel.record_issue(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        quantity=800,
        locomotive="7802",
        on=ON,
    )
    assert move["quantity"] == -800
    assert move["total_cents"] == 800 * 30
    with pytest.raises(ValidationError):  # diesel loco takes no coal
        fuel.record_issue(
            line_store,
            ACTOR,
            station="ALP",
            commodity="coal",
            quantity=10,
            locomotive="D1",
            on=ON,
        )
    with pytest.raises(ValidationError):  # steam takes no diesel
        fuel.record_issue(
            line_store,
            ACTOR,
            station="ALP",
            commodity="diesel",
            quantity=10,
            locomotive="7802",
            on=ON,
        )
    with pytest.raises(ConflictError):  # more than the pile holds
        fuel.record_issue(
            line_store,
            ACTOR,
            station="ALP",
            commodity="coal",
            quantity=999999,
            locomotive="7802",
            on=ON,
        )
    stock.set_locomotive_status(line_store, ACTOR, "7802", "withdrawn", on=ON)
    with pytest.raises(ConflictError):
        fuel.record_issue(
            line_store,
            ACTOR,
            station="ALP",
            commodity="coal",
            quantity=10,
            locomotive="7802",
            on=ON,
        )


def test_issue_against_service(line_store: Store) -> None:
    coal_stock(line_store)
    add_steam(line_store)
    stock.add_vehicle(
        line_store,
        ACTOR,
        number="C1",
        kind="carriage",
        seats=40,
        weight_kg=24000,
        length_m=17,
        brake_type="vacuum",
        exam_due=date(2024, 12, 1),
    )
    stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    stock.set_vehicle_status(line_store, ACTOR, "C1", "operational", on=ON)
    trains.create_formation(
        line_store, ACTOR, code="F1", purpose="passenger", locomotive="7802"
    )
    trains.add_vehicle_to_formation(line_store, ACTOR, "F1", "C1")
    trains.set_formation_status(line_store, ACTOR, "F1", "ready", on=ON)
    trains.plan_service(
        line_store,
        ACTOR,
        code="2A10",
        service_date=ON,
        formation_ref="F1",
        from_station="ALP",
        to_station="BEX",
        depart_min=600,
        arrive_min=640,
    )
    move = fuel.record_issue(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        quantity=500,
        locomotive="7802",
        service="2A10",
        on=ON,
    )
    assert move["service_id"] is not None
    add_diesel(line_store)
    fuel.configure_stock(
        line_store,
        ACTOR,
        station="ALP",
        commodity="diesel",
        capacity=5000,
        opening_quantity=1000,
        unit_cost_cents=90,
    )
    with pytest.raises(ValidationError):  # service hauled by the steam loco
        fuel.record_issue(
            line_store,
            ACTOR,
            station="ALP",
            commodity="diesel",
            quantity=10,
            locomotive="D1",
            service="2A10",
            on=ON,
        )
    trains.set_service_status(line_store, ACTOR, "2A10", "cancelled", on=ON)
    with pytest.raises(ConflictError):
        fuel.record_issue(
            line_store,
            ACTOR,
            station="ALP",
            commodity="coal",
            quantity=10,
            locomotive="7802",
            service="2A10",
            on=ON,
        )


def test_adjustment_and_low_stock(line_store: Store) -> None:
    coal_stock(line_store)
    move = fuel.record_adjustment(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        delta=-7500,
        reason="stocktake: weathered fines",
        on=ON,
    )
    assert move["kind"] == "adjustment"
    low = fuel.list_stocks(line_store, low_only=True)
    assert [s["commodity"] for s in low] == ["coal"]
    with pytest.raises(ConflictError):
        fuel.record_adjustment(
            line_store,
            ACTOR,
            station="ALP",
            commodity="coal",
            delta=-9999,
            reason="too much",
            on=ON,
        )
    with pytest.raises(ValidationError):
        fuel.record_adjustment(
            line_store,
            ACTOR,
            station="ALP",
            commodity="coal",
            delta=0,
            reason="nothing",
            on=ON,
        )
    with pytest.raises(ValidationError):
        fuel.record_adjustment(
            line_store,
            ACTOR,
            station="ALP",
            commodity="coal",
            delta=5,
            reason="  ",
            on=ON,
        )


def test_report_and_movements(line_store: Store) -> None:
    coal_stock(line_store)
    add_steam(line_store)
    fuel.record_delivery(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        quantity=5000,
        unit_cost_cents=40,
        on=ON,
    )
    fuel.record_issue(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        quantity=1000,
        locomotive="7802",
        on=ON,
    )
    report = fuel.fuel_report(line_store, from_date=ON, to_date=ON)
    coal = report["by_commodity"][0]
    assert coal["delivered"] == 5000
    assert coal["issued"] == 1000
    assert report["consumption"][0]["locomotive"] == "7802"
    assert report["consumption"][0]["quantity"] == 1000
    assert report["stock_value_cents"] > 0
    moves = fuel.list_movements(line_store, locomotive="7802")
    assert len(moves) == 1 and moves[0]["kind"] == "issue"
    with pytest.raises(ValidationError):
        fuel.fuel_report(line_store, from_date=ON, to_date=date(2024, 5, 1))
    with pytest.raises(ValidationError):
        fuel.list_movements(line_store, commodity="peat")
