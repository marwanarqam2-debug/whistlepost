from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_carriage, add_steam

from whistlepost import stock, trains
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)  # a Saturday


def ready_passenger(store: Store, code: str = "SET-A", loco: str = "7802") -> dict:
    add_steam(store, loco)
    stock.set_locomotive_status(store, ACTOR, loco, "operational", on=ON)
    trains.create_formation(
        store, ACTOR, code=code, purpose="passenger", locomotive=loco
    )
    for number in (f"{code}-1", f"{code}-2"):
        add_carriage(store, number)
        stock.set_vehicle_status(store, ACTOR, number, "operational", on=ON)
        trains.add_vehicle_to_formation(store, ACTOR, code, number)
    return trains.set_formation_status(store, ACTOR, code, "ready", on=ON)


def test_formation_lifecycle(line_store: Store) -> None:
    view = ready_passenger(line_store)
    assert view["status"] == "ready"
    assert view["seats"] == 128
    assert view["fit"] is True
    # Ready formations are frozen.
    add_carriage(line_store, "M999")
    with pytest.raises(ConflictError):
        trains.add_vehicle_to_formation(line_store, ACTOR, "SET-A", "M999")
    trains.set_formation_status(line_store, ACTOR, "SET-A", "draft", on=ON)
    trains.add_vehicle_to_formation(line_store, ACTOR, "SET-A", "M999", position=1)
    view = trains.show_formation(line_store, "SET-A", on=ON)
    assert view["vehicles"][0] == "M999"
    trains.remove_vehicle_from_formation(line_store, ACTOR, "SET-A", "M999")
    view = trains.show_formation(line_store, "SET-A", on=ON)
    assert view["vehicles"] == ["SET-A-1", "SET-A-2"]


def test_formation_exclusivity(line_store: Store) -> None:
    ready_passenger(line_store)
    with pytest.raises(ConflictError):  # locomotive already in a formation
        trains.create_formation(
            line_store, ACTOR, code="SET-B", purpose="passenger", locomotive="7802"
        )
    add_steam(line_store, "7803")
    trains.create_formation(
        line_store, ACTOR, code="SET-B", purpose="passenger", locomotive="7803"
    )
    with pytest.raises(ConflictError):  # vehicle already in SET-A
        trains.add_vehicle_to_formation(line_store, ACTOR, "SET-B", "SET-A-1")


def test_formation_not_ready_problems(line_store: Store) -> None:
    add_steam(line_store, max_trailing_kg=40000)  # two carriages = 64t
    stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    trains.create_formation(
        line_store, ACTOR, code="SET-A", purpose="passenger", locomotive="7802"
    )
    with pytest.raises(FitnessError, match="no vehicles"):
        trains.set_formation_status(line_store, ACTOR, "SET-A", "ready", on=ON)
    for number in ("M1", "M2"):
        add_carriage(line_store, number)
        stock.set_vehicle_status(line_store, ACTOR, number, "operational", on=ON)
        trains.add_vehicle_to_formation(line_store, ACTOR, "SET-A", number)
    with pytest.raises(FitnessError, match="haulage"):
        trains.set_formation_status(line_store, ACTOR, "SET-A", "ready", on=ON)


def test_freight_shape_and_brakes(line_store: Store) -> None:
    add_steam(line_store)
    stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    trains.create_formation(
        line_store, ACTOR, code="GOODS", purpose="freight", locomotive="7802"
    )
    add_carriage(
        line_store, "W1", kind="wagon", seats=0, brake_type="none", weight_kg=12000
    )
    stock.set_vehicle_status(line_store, ACTOR, "W1", "operational", on=ON)
    trains.add_vehicle_to_formation(line_store, ACTOR, "GOODS", "W1")
    view = trains.show_formation(line_store, "GOODS", on=ON)
    assert any("brake van" in p for p in view["problems"])
    assert any("braked weight" in p for p in view["problems"])
    add_carriage(line_store, "BV1", kind="brake_van", seats=0, weight_kg=20000)
    stock.set_vehicle_status(line_store, ACTOR, "BV1", "operational", on=ON)
    trains.add_vehicle_to_formation(line_store, ACTOR, "GOODS", "BV1")
    view = trains.set_formation_status(line_store, ACTOR, "GOODS", "ready", on=ON)
    assert view["status"] == "ready"


def plan(store: Store, code: str = "2A01", **kw: object) -> dict:
    args: dict = {
        "code": code,
        "service_date": ON,
        "formation_ref": "SET-A",
        "from_station": "ALP",
        "to_station": "CIN",
        "depart_min": 9 * 60,
        "arrive_min": 9 * 60 + 35,
    }
    args.update(kw)
    return trains.plan_service(store, ACTOR, **args)  # type: ignore[arg-type]


def test_plan_service(line_store: Store) -> None:
    ready_passenger(line_store)
    view = plan(line_store)
    assert view["sections"] == ["S1", "S2"]
    assert view["duration_min"] == 35
    assert trains.list_services(line_store, on=ON)[0]["code"] == "2A01"
    with pytest.raises(FitnessError):
        plan(line_store)  # same formation, same time
    view = trains.set_service_status(line_store, ACTOR, "2A01", "confirmed", on=ON)
    assert view["status"] == "confirmed"
    view = trains.set_service_status(line_store, ACTOR, "2A01", "completed", on=ON)
    assert view["status"] == "completed"


def test_service_conflicts(line_store: Store) -> None:
    ready_passenger(line_store)
    ready_passenger(line_store, code="SET-B", loco="7803")
    plan(line_store)
    # Opposing train over the same single line at an overlapping time.
    with pytest.raises(FitnessError, match="single-line"):
        plan(
            line_store,
            "2A02",
            formation_ref="SET-B",
            from_station="CIN",
            to_station="ALP",
            depart_min=9 * 60 + 10,
            arrive_min=9 * 60 + 45,
        )
    # Same formation double-booked.
    with pytest.raises(FitnessError, match="already booked"):
        plan(line_store, "2A03", depart_min=9 * 60 + 20, arrive_min=10 * 60)
    # After the first train clears, the road is free.
    view = plan(
        line_store,
        "2A04",
        formation_ref="SET-B",
        from_station="CIN",
        to_station="ALP",
        depart_min=9 * 60 + 35,
        arrive_min=10 * 60 + 10,
    )
    assert view["status"] == "planned"
    # Cancelling frees the path again.
    trains.set_service_status(line_store, ACTOR, "2A01", "cancelled", on=ON)
    view = plan(line_store, "2A05", depart_min=9 * 60, arrive_min=9 * 60 + 35)
    assert view["code"] == "2A05"


def test_service_too_fast_and_closed_section(line_store: Store) -> None:
    ready_passenger(line_store)
    with pytest.raises(FitnessError, match="faster than"):
        plan(line_store, arrive_min=9 * 60 + 10)
    from whistlepost import line

    line.set_section_status(line_store, ACTOR, "S2", "closed")
    with pytest.raises(FitnessError, match="closed"):
        plan(line_store)


def test_service_needs_ready_formation(line_store: Store) -> None:
    add_steam(line_store)
    trains.create_formation(
        line_store, ACTOR, code="SET-A", purpose="passenger", locomotive="7802"
    )
    with pytest.raises(FitnessError, match="not ready"):
        plan(line_store)
    with pytest.raises(ValidationError):
        plan(line_store, arrive_min=9 * 60)  # arrival not after departure


def test_confirm_revalidates(line_store: Store) -> None:
    ready_passenger(line_store)
    plan(line_store)
    from whistlepost import line

    line.set_section_status(line_store, ACTOR, "S1", "closed")
    with pytest.raises(FitnessError, match="cannot be confirmed"):
        trains.set_service_status(line_store, ACTOR, "2A01", "confirmed", on=ON)


def test_disband_blocked_by_live_service(line_store: Store) -> None:
    ready_passenger(line_store)
    plan(line_store)
    with pytest.raises(ConflictError):
        trains.set_formation_status(line_store, ACTOR, "SET-A", "disbanded", on=ON)
    trains.set_service_status(line_store, ACTOR, "2A01", "cancelled", on=ON)
    view = trains.set_formation_status(line_store, ACTOR, "SET-A", "disbanded", on=ON)
    assert view["status"] == "disbanded"
    # Stock is free for a new formation afterwards.
    trains.create_formation(
        line_store, ACTOR, code="SET-C", purpose="passenger", locomotive="7802"
    )
