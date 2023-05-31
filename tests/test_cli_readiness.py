import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_readiness import ON, ready_day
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
        ready_day(store)


def test_day_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    seed(db)
    actor = ["--actor", "A. Signalman"]
    assert (
        run(
            db,
            *actor,
            "--json",
            "day",
            "open",
            "--on",
            ON.isoformat(),
            "--officer",
            "D. Officer",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "DAY0001"
    assert payload["status"] == "draft"
    assert run(db, *actor, "--json", "day", "assess", "DAY0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "ready"
    assert run(db, *actor, "--json", "day", "sign-off", "DAY0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "signed_off"
    # Frozen: re-assessment is a negative answer, exit 1.
    assert run(db, *actor, "day", "assess", "DAY0001") == 1
    capsys.readouterr()
    assert run(db, "--json", "day", "list", "--status", "signed_off") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(
            db,
            "--json",
            "day",
            "report",
            "--from",
            ON.isoformat(),
            "--to",
            ON.isoformat(),
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["signed_off"] == 1
    assert run(db, "--json", "day", "show", "DAY0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["duty_officer"] == "D. Officer"
