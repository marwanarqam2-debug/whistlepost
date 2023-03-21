import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_connections import ON, junction_services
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
        junction_services(store)


def test_connection_cli_flow(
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
            "connection",
            "protect",
            "2B01",
            "2B02",
            "--on",
            ON.isoformat(),
            "--min-change",
            "5",
            "--hold-max",
            "10",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "CON0001"
    assert payload["verdict"] == "safe"
    # A miss that did not happen is a negative answer, exit 1.
    assert (
        run(
            db,
            *actor,
            "connection",
            "close",
            "CON0001",
            "--status",
            "missed",
        )
        == 1
    )
    capsys.readouterr()
    assert run(db, "--json", "connection", "show", "CON0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["station"] == "BEX"
    assert (
        run(
            db,
            *actor,
            "--json",
            "connection",
            "close",
            "CON0001",
            "--status",
            "released",
            "--note",
            "Changed in good time",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "released"
    assert run(db, "--json", "connection", "list", "--on", ON.isoformat()) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(
            db,
            "--json",
            "connection",
            "report",
            "--from",
            ON.isoformat(),
            "--to",
            ON.isoformat(),
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["released"] == 1
    assert run(db, "connection", "show", "CON9999") == 2
    capsys.readouterr()
