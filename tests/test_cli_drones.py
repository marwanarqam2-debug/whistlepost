import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_drones_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    setup = (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4"),
        ("person", "add", "DP01", "Dana Pilot"),
        (
            "person",
            "competency",
            "DP01",
            "drone_pilot",
            "--assessed",
            "2026-01-01",
            "--expires",
            "2027-06-01",
        ),
        ("person", "add", "SM01", "Sue Master"),
        (
            "person",
            "competency",
            "SM01",
            "station_master",
            "--assessed",
            "2026-01-01",
            "--expires",
            "2027-01-01",
        ),
    )
    for args in setup:
        assert run(db, *actor, *args) == 0, args
    capsys.readouterr()

    # Mutations need an actor.
    assert run(db, "drones", "pilot-add", "DP01", "--operator-ref", "OP-DANA-1") == 2
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "drones",
            "pilot-add",
            "DP01",
            "--operator-ref",
            "OP-DANA-1",
            "--commercial",
            "--insurance-ref",
            "INS-1",
            "--insurance-expires",
            "2026-12-31",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "DRP0001"
    assert payload["insurance_valid"] is True

    assert (
        run(
            db,
            "--json",
            *actor,
            "drones",
            "request",
            "--pilot",
            "DRP0001",
            "--purpose",
            "filming",
            "--station",
            "ALP",
            "--date",
            "2026-06-06",
            "--start",
            "07:00",
            "--end",
            "08:00",
            "--altitude",
            "80",
            "--distance",
            "40",
            "--neighbouring-land",
            "--consent",
            "--consent-ref",
            "FARM-9",
            "--fee-cents",
            "25000",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "DRF0001"
    assert payload["status"] == "requested"

    # The pilot cannot approve their own flight: negative answer, exit 1.
    assert (
        run(
            db,
            *actor,
            "drones",
            "approve",
            "DRF0001",
            "--by",
            "DP01",
            "--on",
            "2026-06-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "drones",
            "approve",
            "DRF0001",
            "--by",
            "SM01",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "approved"
    assert payload["approver"] == "SM01"

    assert (
        run(
            db,
            "--json",
            *actor,
            "drones",
            "complete",
            "DRF0001",
            "--note",
            "footage delivered",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "flown"

    assert run(db, "--json", "drones", "pilot-list", "--on", "2026-06-06") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    assert run(db, "--json", "drones", "list", "--status", "flown") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    assert run(db, "--json", "drones", "show", "DRF0001") == 0
    assert json.loads(capsys.readouterr().out)["fee_cents"] == 25000
    assert run(db, "--json", "drones", "due", "--on", "2026-11-15") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["insurance_expiring"][0]["pilot"] == "DRP0001"
    assert run(db, "--json", "drones", "report", "--on", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["flights"] == 1
    assert payload["fees_flown_cents"] == 25000
