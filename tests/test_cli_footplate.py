import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_footplate_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    setup = (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        (
            "locomotive",
            "add",
            "7802",
            "--kind",
            "steam",
            "--wheel-arrangement",
            "2-6-0",
            "--weight-t",
            "52",
            "--max-trailing-t",
            "240",
            "--max-speed",
            "60",
            "--tractive-effort-kn",
            "85",
            "--exam-due",
            "2026-12-01",
            "--boiler-cert",
            "2027-03-31",
            "--home",
            "ALP",
        ),
        ("locomotive", "status", "7802", "operational", "--on", "2026-06-01"),
        ("person", "add", "DR01", "Dee Driver"),
        (
            "person",
            "competency",
            "DR01",
            "driver",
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
    assert (
        run(
            db,
            "footplate",
            "book",
            "--kind",
            "steam_driver",
            "--locomotive",
            "7802",
            "--instructor",
            "DR01",
            "--participant",
            "Pat Guest",
            "--age",
            "40",
            "--date",
            "2026-07-04",
            "--start",
            "10:00",
            "--end",
            "12:00",
            "--price",
            "400",
            "--on",
            "2026-06-01",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "footplate",
            "book",
            "--kind",
            "steam_driver",
            "--locomotive",
            "7802",
            "--instructor",
            "DR01",
            "--participant",
            "Pat Guest",
            "--age",
            "40",
            "--date",
            "2026-07-04",
            "--start",
            "10:00",
            "--end",
            "12:00",
            "--price",
            "400",
            "--station",
            "ALP",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "FXP0001"
    assert payload["deposit_due_cents"] == 10000
    assert payload["status"] == "booked"

    # No deposit in hand yet: confirmation is a negative answer.
    assert run(db, *actor, "footplate", "confirm", "FXP0001") == 1
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "footplate",
            "pay",
            "FXP0001",
            "--amount",
            "100",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["paid_cents"] == 10000
    assert payload["balance_cents"] == 30000
    assert (
        run(
            db,
            "--json",
            *actor,
            "footplate",
            "confirm",
            "FXP0001",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["status"] == "confirmed"
    assert (
        run(
            db,
            *actor,
            "footplate",
            "pay",
            "FXP0001",
            "--amount",
            "300",
            "--method",
            "card",
            "--on",
            "2026-06-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "footplate",
            "complete",
            "FXP0001",
            "--trips",
            "3",
            "--briefing-signed",
            "--on",
            "2026-07-04",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    assert payload["trips"] == 3

    assert run(db, "--json", "footplate", "list", "--on", "2026-07-04") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert run(db, "--json", "footplate", "report", "--on", "2026-07-04") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["taken_cents"] == 40000
    assert payload["completed_trips"] == 3
    assert run(db, "--json", "footplate", "due", "--on", "2026-07-04") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["past_unresolved"] == []
