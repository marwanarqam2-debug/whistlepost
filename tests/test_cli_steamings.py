import json
from datetime import date
from pathlib import Path

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_stock import add_steam
from test_store_cli import run

from whistlepost import line, stock
from whistlepost.store import Store


def test_steaming_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        line.add_station(store, ACTOR, code="BEX", name="Bexhill Road", milepost_m=6400)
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
        line.add_station(store, ACTOR, code="CIN", name="Cinderford", milepost_m=11800)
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
        add_steam(store, name="Bradley Manor")
        stock.set_locomotive_status(
            store, ACTOR, "7802", "operational", on=date(2024, 6, 6)
        )
        qualified(store, "DR01", "driver")
        qualified(store, "FM01", "fireman")
        qualified(store, "SM01", "station_master")
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "steaming",
            "washout",
            "7802",
            "--by",
            "SM01",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "steaming", "check", "7802", "--on", "2024-06-06") == 0
    check = json.loads(capsys.readouterr().out)
    assert check["may_steam"] is True
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "--json",
            "steaming",
            "light-up",
            "7802",
            "--driver",
            "DR01",
            "--fireman",
            "FM01",
            "--at",
            "06:00",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    view = json.loads(capsys.readouterr().out)
    assert view["code"] == "STM0001"
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "--json",
            "steaming",
            "dispose",
            "STM0001",
            "--at",
            "18:00",
            "--distance-km",
            "16.093",
            "--coal-kg",
            "500",
            "--water-litres",
            "9000",
        )
        == 0
    )
    disposed = json.loads(capsys.readouterr().out)
    assert disposed["coal_kg_per_mile"] == 50.0
    assert run(db, "--json", "steaming", "list") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "steaming",
            "report",
            "--from",
            "2024-01-01",
            "--to",
            "2024-12-31",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["disposed"] == 1
