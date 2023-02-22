import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_disruption import ON, two_services
from test_store_cli import run

from whistlepost import line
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
        two_services(store)


def test_disruption_cli_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    seed(db)
    actor = ["--actor", "A. Signalman"]
    assert (
        run(
            db,
            *actor,
            "--json",
            "disruption",
            "declare",
            "--kind",
            "infrastructure",
            "--on",
            ON.isoformat(),
            "--at",
            "08:50",
            "--summary",
            "Fallen tree across S2",
            "--section",
            "S2",
            "--expected-clear",
            "12:00",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "DIS0001"
    assert payload["undecided"] == 2
    assert (
        run(
            db,
            *actor,
            "disruption",
            "assess",
            "DIS0001",
            "2A01",
            "--impact",
            "short_turned",
            "--turn-at",
            "BEX",
        )
        == 0
    )
    capsys.readouterr()
    # Clearing with 2A03 undecided is a negative answer, exit 1.
    assert (
        run(
            db,
            *actor,
            "disruption",
            "status",
            "DIS0001",
            "--status",
            "cleared",
            "--cleared-at",
            "11:00",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "disruption",
            "assess",
            "DIS0001",
            "2A03",
            "--impact",
            "delayed",
            "--delay-minutes",
            "20",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "disruption",
            "announce",
            "DIS0001",
            "--at",
            "09:05",
            "--channel",
            "station_pa",
            "--message",
            "Trains to Cinderford are delayed",
            "--next-update",
            "09:35",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "--json",
            "disruption",
            "status",
            "DIS0001",
            "--status",
            "cleared",
            "--cleared-at",
            "11:40",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "cleared"
    assert run(db, "--json", "disruption", "list", "--on", ON.isoformat()) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(
            db,
            "--json",
            "disruption",
            "report",
            "--from",
            ON.isoformat(),
            "--to",
            ON.isoformat(),
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["delay_minutes_total"] == 20
    assert run(db, "disruption", "show", "DIS9999") == 2
    capsys.readouterr()
