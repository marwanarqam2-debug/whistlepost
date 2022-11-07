import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_store_cli import run
from test_tickets import setup_train

from whistlepost import line
from whistlepost.store import Store


def test_block_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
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
        setup_train(store)
        qualified(store, "SG01", "signalman")
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "block",
            "accept",
            "--section",
            "S1",
            "--service",
            "2A01",
            "--signalman",
            "SG01",
            "--at",
            "08:55",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "block", "state", "S1") == 0
    state = json.loads(capsys.readouterr().out)
    assert state["occupied"] is True
    assert run(db, "--actor", ACTOR, "block", "enter", "BLK0001", "--at", "09:00") == 0
    assert run(db, "--actor", ACTOR, "block", "clear", "BLK0001", "--at", "09:11") == 0
    capsys.readouterr()
    assert run(db, "--json", "block", "list", "--on", "2026-06-06") == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["count"] == 1
    assert listing["movements"][0]["occupation_min"] == 11
    assert (
        run(
            db,
            "--json",
            "block",
            "report",
            "--from",
            "2026-06-01",
            "--to",
            "2026-06-30",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["cleared"] == 1 and report["irregularities"] == []
