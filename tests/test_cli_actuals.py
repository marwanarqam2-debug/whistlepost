import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_actuals import confirmed
from test_store_cli import run
from test_trains import ready_passenger

from whistlepost import line
from whistlepost.store import Store


def test_actual_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        line.add_station(store, ACTOR, code="BEX", name="Bexhill", milepost_m=6400)
        line.add_station(store, ACTOR, code="CIN", name="Cinderford", milepost_m=11800)
        line.add_section(
            store,
            ACTOR,
            code="S1",
            from_station="ALP",
            to_station="BEX",
            length_m=6400,
            speed_limit_kmh=40,
        )
        line.add_section(
            store,
            ACTOR,
            code="S2",
            from_station="BEX",
            to_station="CIN",
            length_m=5500,
            speed_limit_kmh=25,
        )
        ready_passenger(store)
        confirmed(store)
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "actual",
            "missing",
            "--from",
            "2026-06-06",
            "--to",
            "2026-06-06",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["missing_count"] == 1
    base = ["--json", "--actor", ACTOR, "actual"]
    assert (
        run(
            db,
            *base,
            "record",
            "2A01",
            "--on",
            "2026-06-06",
            "--depart",
            "09:10",
            "--arrive",
            "09:50",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["actual"]["arrive_delay_min"] == 15
    assert (
        run(
            db,
            *base,
            "delay-add",
            "2A01",
            "--on",
            "2026-06-06",
            "--minutes",
            "10",
            "--cause",
            "locomotive",
            "--station",
            "ALP",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "actual", "delays", "2A01", "--on", "2026-06-06") == 0
    assert len(json.loads(capsys.readouterr().out)["delays"]) == 1
    assert (
        run(
            db,
            "--json",
            "actual",
            "report",
            "--from",
            "2026-06-01",
            "--to",
            "2026-06-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["ran"] == 1 and payload["on_time"] == 0
    # Recording twice is a negative answer, exit 1.
    assert (
        run(
            db,
            *base,
            "record",
            "2A01",
            "--on",
            "2026-06-06",
            "--depart",
            "09:00",
            "--arrive",
            "09:35",
        )
        == 1
    )
    capsys.readouterr()
