import pytest
from conftest import ACTOR

from whistlepost import line
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store


def test_add_and_list_stations(line_store: Store) -> None:
    stations = line.list_stations(line_store)
    assert [s["code"] for s in stations] == ["ALP", "BEX", "CIN"]
    assert stations[0]["has_loop"] is True
    assert stations[0]["milepost"] == "0km"
    assert [s["code"] for s in line.list_stations(line_store, status="open")] == [
        "ALP",
        "BEX",
        "CIN",
    ]
    with pytest.raises(ValidationError):
        line.list_stations(line_store, status="demolished")


def test_station_validation(store: Store) -> None:
    with pytest.raises(ValidationError):
        line.add_station(store, None, code="ALP", name="Alport", milepost_m=0)
    with pytest.raises(ValidationError):
        line.add_station(store, ACTOR, code="A", name="Alport", milepost_m=0)
    with pytest.raises(ValidationError):
        line.add_station(store, ACTOR, code="ALP", name=" ", milepost_m=0)
    with pytest.raises(ValidationError):
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=-1)
    with pytest.raises(ValidationError):
        line.add_station(
            store, ACTOR, code="ALP", name="Alport", milepost_m=0, platforms=0
        )
    line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
    with pytest.raises(ConflictError):
        line.add_station(store, ACTOR, code="ALP", name="Again", milepost_m=100)
    with pytest.raises(ConflictError):
        line.add_station(store, ACTOR, code="BEX", name="Same spot", milepost_m=0)


def test_show_station_neighbours_and_sections(line_store: Store) -> None:
    view = line.show_station(line_store, "bex")
    assert view["name"] == "Bexhill Road"
    assert [s["code"] for s in view["sections"]] == ["S1", "S2"]
    assert view["nearest_stations"][0] == {"code": "CIN", "distance": "5.4km"}
    with pytest.raises(NotFoundError):
        line.show_station(line_store, "ZZZ")


def test_station_status_machine(line_store: Store) -> None:
    with pytest.raises(ConflictError):
        line.set_station_status(line_store, ACTOR, "BEX", "closed")
    view = line.set_station_status(line_store, ACTOR, "CIN", "seasonal")
    assert view["status"] == "seasonal"
    with pytest.raises(TransitionError):
        line.set_station_status(line_store, ACTOR, "CIN", "seasonal")
    line.set_section_status(line_store, ACTOR, "S2", "closed")
    view = line.set_station_status(line_store, ACTOR, "CIN", "closed")
    assert view["status"] == "closed"
    with pytest.raises(TransitionError):
        line.set_station_status(line_store, ACTOR, "CIN", "seasonal")


def test_section_validation(line_store: Store) -> None:
    with pytest.raises(ValidationError):
        line.add_section(
            line_store,
            ACTOR,
            code="S9",
            from_station="ALP",
            to_station="ALP",
            length_m=100,
        )
    with pytest.raises(ValidationError):  # shorter than milepost span
        line.add_section(
            line_store,
            ACTOR,
            code="S9",
            from_station="ALP",
            to_station="CIN",
            length_m=1000,
        )
    with pytest.raises(ConflictError):  # duplicate pair, reversed
        line.add_section(
            line_store,
            ACTOR,
            code="S9",
            from_station="BEX",
            to_station="ALP",
            length_m=6400,
        )
    with pytest.raises(ConflictError):  # duplicate code
        line.add_section(
            line_store,
            ACTOR,
            code="S1",
            from_station="ALP",
            to_station="CIN",
            length_m=11800,
        )
    with pytest.raises(ValidationError):
        line.add_section(
            line_store,
            ACTOR,
            code="S9",
            from_station="ALP",
            to_station="CIN",
            length_m=11800,
            track="triple",
        )
    with pytest.raises(ValidationError):
        line.add_section(
            line_store,
            ACTOR,
            code="S9",
            from_station="ALP",
            to_station="CIN",
            length_m=11800,
            gradient_denominator=10,
        )
    with pytest.raises(NotFoundError):
        line.add_section(
            line_store,
            ACTOR,
            code="S9",
            from_station="ALP",
            to_station="ZZZ",
            length_m=11800,
        )


def test_section_view_and_status(line_store: Store) -> None:
    view = line.show_section(line_store, "S2")
    assert view["gradient"] == "1 in 50"
    assert view["gradient_percent"] == 2.0
    assert view["minutes_at_limit"] == 13.2
    line.set_section_status(line_store, ACTOR, "S2", "closed")
    line.set_station_status(line_store, ACTOR, "CIN", "closed")
    with pytest.raises(ConflictError):
        line.set_section_status(line_store, ACTOR, "S2", "open")
    line.set_station_status(line_store, ACTOR, "CIN", "open")
    assert line.set_section_status(line_store, ACTOR, "S2", "open")["status"] == "open"
    assert [s["code"] for s in line.list_sections(line_store, status="open")] == [
        "S1",
        "S2",
    ]


def test_sections_between(line_store: Store) -> None:
    alp = line.get_station(line_store, "ALP")
    cin = line.get_station(line_store, "CIN")
    forward = line.sections_between(line_store, alp["id"], cin["id"])
    assert [s["code"] for s in forward] == ["S1", "S2"]
    backward = line.sections_between(line_store, cin["id"], alp["id"])
    assert [s["code"] for s in backward] == ["S2", "S1"]


def test_line_summary(line_store: Store) -> None:
    summary = line.line_summary(line_store)
    assert summary["stations"] == 3
    assert summary["route_length"] == "11.8km"
    assert summary["steepest_open_gradient"] == "S2 1 in 50"
    assert summary["slowest_open_section"] == "S2 25km/h"
    assert summary["water_stations"] == ["ALP", "BEX"]
    assert summary["passing_loops"] == ["ALP", "BEX"]
    line.set_section_status(line_store, ACTOR, "S2", "closed")
    summary = line.line_summary(line_store)
    assert summary["steepest_open_gradient"] == "S1 1 in 75"


def test_audit_trail(line_store: Store) -> None:
    rows = line_store.all("SELECT * FROM audit_log ORDER BY id")
    assert [r["action"] for r in rows] == [
        "station.add",
        "station.add",
        "station.add",
        "section.add",
        "section.add",
    ]
    assert all(r["actor"] == ACTOR for r in rows)
