import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_tour_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    setup = (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("person", "add", "FT01", "Fay Fitter"),
        (
            "person",
            "competency",
            "FT01",
            "fitter",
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
            "tour",
            "add",
            "--kind",
            "shed_tour",
            "--guide",
            "FT01",
            "--station",
            "ALP",
            "--date",
            "2026-07-04",
            "--start",
            "10:00",
            "--end",
            "11:30",
            "--price",
            "15",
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
            "tour",
            "add",
            "--kind",
            "shed_tour",
            "--guide",
            "FT01",
            "--station",
            "ALP",
            "--date",
            "2026-07-04",
            "--start",
            "10:00",
            "--end",
            "11:30",
            "--price",
            "15",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "TOUR0001"
    assert payload["capacity"] == 12
    assert payload["status"] == "scheduled"

    assert (
        run(
            db,
            "--json",
            *actor,
            "tour",
            "book",
            "TOUR0001",
            "--lead",
            "Pat Guest",
            "--party",
            "4",
            "--youngest",
            "30",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "TOBK0001"
    assert payload["price_cents"] == 6000
    assert payload["deposit_due_cents"] == 1500

    # No deposit in hand yet: confirmation is a negative answer, and
    # the tour cannot commit below its minimum confirmed group.
    assert run(db, *actor, "tour", "confirm", "TOBK0001") == 1
    capsys.readouterr()
    assert run(db, *actor, "tour", "confirm-tour", "TOUR0001") == 1
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "tour",
            "pay",
            "TOBK0001",
            "--amount",
            "15",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["paid_cents"] == 1500
    assert payload["balance_cents"] == 4500
    assert (
        run(db, "--json", *actor, "tour", "confirm", "TOBK0001", "--on", "2026-06-01")
        == 0
    )
    assert json.loads(capsys.readouterr().out)["status"] == "confirmed"
    assert (
        run(
            db,
            "--json",
            *actor,
            "tour",
            "confirm-tour",
            "TOUR0001",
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
            "tour",
            "pay",
            "TOBK0001",
            "--amount",
            "45",
            "--method",
            "card",
            "--on",
            "2026-06-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--json", *actor, "tour", "complete", "TOUR0001", "--on", "2026-07-04")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    assert payload["attended_heads"] == 4

    assert run(db, "--json", "tour", "list", "--on", "2026-07-04") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert run(db, "--json", "tour", "show", "TOUR0001", "--on", "2026-07-04") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["booking_rows"][0]["status"] == "attended"
    assert run(db, "--json", "tour", "report", "--on", "2026-07-04") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["taken_cents"] == 6000
    assert payload["heads_attended"] == 4
    assert run(db, "--json", "tour", "due", "--on", "2026-07-04") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["past_unresolved"] == []
