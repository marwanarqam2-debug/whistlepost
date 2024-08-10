from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import stock
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2024, 6, 1)


def add_steam(store: Store, number: str = "7802", **kw: object) -> dict:
    args: dict = {
        "number": number,
        "kind": "steam",
        "wheel_arrangement": "2-6-0",
        "weight_kg": 52000,
        "max_trailing_kg": 240000,
        "max_speed_kmh": 60,
        "tractive_effort_deci_kn": 850,
        "boiler_cert_expires": date(2025, 3, 31),
        "exam_due": date(2024, 12, 1),
        "home_station": "ALP",
    }
    args.update(kw)
    return stock.add_locomotive(store, ACTOR, **args)  # type: ignore[arg-type]


def test_add_and_fitness(line_store: Store) -> None:
    view = add_steam(line_store, name="Bradley Manor", built_year=1938)
    assert view["status"] == "stored"
    assert view["fit"] is False  # stored, not operational
    view = stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    assert view["fit"] is True
    assert view["home_station"] == "ALP"
    assert view["tractive_effort_kn"] == 85.0
    # Same locomotive after the boiler ticket expires.
    later = stock.show_locomotive(line_store, "7802", on=date(2025, 4, 1))
    assert later["fit"] is False
    assert any("boiler" in r for r in later["unfit_reasons"])


def test_locomotive_validation(line_store: Store) -> None:
    with pytest.raises(ValidationError):  # steam without boiler cert
        add_steam(line_store, boiler_cert_expires=None)
    with pytest.raises(ValidationError):  # diesel with boiler cert
        stock.add_locomotive(
            line_store,
            ACTOR,
            number="D1",
            kind="diesel",
            wheel_arrangement="B",
            weight_kg=30000,
            max_trailing_kg=150000,
            max_speed_kmh=45,
            tractive_effort_deci_kn=600,
            boiler_cert_expires=date(2025, 1, 1),
            exam_due=date(2024, 12, 1),
        )
    with pytest.raises(ValidationError):
        add_steam(line_store, wheel_arrangement="round")
    with pytest.raises(ValidationError):
        add_steam(line_store, kind="electric")
    add_steam(line_store)
    with pytest.raises(ConflictError):
        add_steam(line_store)
    with pytest.raises(NotFoundError):
        stock.show_locomotive(line_store, "9999")


def test_operational_refused_with_expired_papers(line_store: Store) -> None:
    add_steam(line_store, exam_due=date(2024, 1, 1))
    with pytest.raises(FitnessError):
        stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    stock.renew_locomotive_papers(line_store, ACTOR, "7802", exam_due=date(2025, 1, 1))
    view = stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    assert view["fit"] is True


def test_paper_renewals_never_go_backwards(line_store: Store) -> None:
    add_steam(line_store)
    with pytest.raises(ValidationError):
        stock.renew_locomotive_papers(line_store, ACTOR, "7802")
    with pytest.raises(ValidationError):
        stock.renew_locomotive_papers(
            line_store, ACTOR, "7802", exam_due=date(2024, 12, 1)
        )
    view = stock.renew_locomotive_papers(
        line_store, ACTOR, "7802", boiler_cert_expires=date(2028, 3, 31)
    )
    assert view["boiler_cert_expires"] == "2028-03-31"


def test_stock_status_machine(line_store: Store) -> None:
    add_steam(line_store)
    stock.set_locomotive_status(line_store, ACTOR, "7802", "withdrawn", on=ON)
    with pytest.raises(TransitionError):
        stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    stock.set_locomotive_status(line_store, ACTOR, "7802", "stored", on=ON)
    assert stock.list_locomotives(line_store, status="stored", on=ON)
    with pytest.raises(ValidationError):
        stock.list_locomotives(line_store, status="scrapped")


def add_carriage(store: Store, number: str = "M123", **kw: object) -> dict:
    args: dict = {
        "number": number,
        "kind": "carriage",
        "seats": 64,
        "weight_kg": 32000,
        "length_m": 18,
        "brake_type": "vacuum",
        "exam_due": date(2024, 11, 1),
    }
    args.update(kw)
    return stock.add_vehicle(store, ACTOR, **args)  # type: ignore[arg-type]


def test_vehicles(line_store: Store) -> None:
    view = add_carriage(line_store)
    assert view["seats"] == 64
    stock.set_vehicle_status(line_store, ACTOR, "M123", "operational", on=ON)
    assert stock.show_vehicle(line_store, "M123", on=ON)["fit"] is True
    with pytest.raises(ValidationError):
        add_carriage(line_store, "M124", seats=0)
    with pytest.raises(ValidationError):
        add_carriage(line_store, "W1", kind="wagon", seats=10)
    with pytest.raises(ValidationError):
        add_carriage(line_store, "B1", kind="brake_van", seats=0, brake_type="none")
    with pytest.raises(ConflictError):
        add_carriage(line_store)
    with pytest.raises(ValidationError):
        stock.renew_vehicle_exam(line_store, ACTOR, "M123", exam_due=date(2024, 11, 1))
    stock.renew_vehicle_exam(line_store, ACTOR, "M123", exam_due=date(2025, 11, 1))
    assert stock.list_vehicles(line_store, on=ON)[0]["exam_due"] == "2025-11-01"


def test_vehicle_operational_refused_when_exam_overdue(line_store: Store) -> None:
    add_carriage(line_store, exam_due=date(2024, 1, 1))
    with pytest.raises(FitnessError):
        stock.set_vehicle_status(line_store, ACTOR, "M123", "operational", on=ON)


def test_expiring_papers(line_store: Store) -> None:
    add_steam(line_store)  # exam 2024-12-01, boiler 2025-03-31
    add_carriage(line_store, exam_due=date(2024, 6, 20))
    report = stock.expiring_papers(line_store, within_days=30, on=ON)
    assert [(i["number"], i["paper"]) for i in report["expiring"]] == [("M123", "exam")]
    report = stock.expiring_papers(line_store, within_days=400, on=ON)
    assert len(report["expiring"]) == 3
    overdue = stock.expiring_papers(line_store, within_days=0, on=date(2025, 1, 1))
    assert any(i["overdue"] for i in overdue["expiring"])
