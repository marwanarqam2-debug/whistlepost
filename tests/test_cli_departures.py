"""CLI surface for departure boards and journey planning."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_trains import plan, ready_passenger

from whistlepost import line, trains
from whistlepost.store import Store


def seed(db: Path) -> None:
    with Store(db, create=True) as store:
        line.add_station(
            store,
            ACTOR,
            code="ALP",
            name="Alport",
            milepost_m=0,
            platforms=2,
            has_loop=True,
            has_water=True,
            has_coal=True,
            opened_year=1874,
        )
        line.add_station(
            store,
            ACTOR,
            code="BEX",
            name="Bexhill Road",
            milepost_m=6400,
            has_loop=True,
            has_water=True,
        )
        line.add_station(store, ACTOR, code="CIN", name="Cinderford", milepost_m=11800)
        line.add_section(
            store,
            ACTOR,
            code="S1",
            from_station="ALP",
            to_station="BEX",
            length_m=6400,
            gradient_denominator=75,
            speed_limit_kmh=40,
        )
        line.add_section(
            store,
            ACTOR,
            code="S2",
            from_station="BEX",
            to_station="CIN",
            length_m=5500,
            gradient_denominator=50,
            speed_limit_kmh=25,
        )
        ready_passenger(store)
        plan(store)
        trains.set_service_status(store, ACTOR, "2A01", "confirmed")


def test_departures_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    seed(db)
    code = run(db, "--json", "departures", "board", "BEX", "--on", "2024-06-06")
    assert code == 0
    board = json.loads(capsys.readouterr().out)
    assert board["departures"][0]["time"] == "09:19"

    code = run(
        db,
        "--json",
        "departures",
        "journey",
        "ALP",
        "CIN",
        "--on",
        "2024-06-06",
        "--after",
        "08:00",
    )
    assert code == 0
    journey = json.loads(capsys.readouterr().out)
    assert journey["options"][0]["arrive"] == "09:35"

    code = run(db, "--json", "departures", "day", "--on", "2024-06-06")
    assert code == 0
    day = json.loads(capsys.readouterr().out)
    assert day["count"] == 1


def test_departures_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    seed(db)
    assert run(db, "--json", "departures", "board", "NOPE") == 2
    capsys.readouterr()
