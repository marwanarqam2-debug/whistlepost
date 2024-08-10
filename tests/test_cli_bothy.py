import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_bothy_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert run(db, *actor, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    assert run(db, *actor, "person", "add", "V1", "Volunteer One") == 0
    assert run(db, *actor, "person", "add", "V2", "Volunteer Two") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "bothy",
            "room-add",
            "ALP-BTH",
            "Bunk room",
            "--station",
            "ALP",
            "--max-occupants",
            "2",
            "--deposit",
            "20.00",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["deposit_cents"] == 2000
    assert payload["needs_cleaning"] is False
    assert (
        run(db, *actor, "bothy", "bed-add", "ALP-BTH", "B1", "--kind", "bunk_lower")
        == 0
    )
    assert (
        run(db, *actor, "bothy", "bed-add", "ALP-BTH", "B2", "--kind", "bunk_upper")
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "bothy",
            "book",
            "ALP-BTH/B1",
            "V1",
            "--check-in",
            "2024-04-10",
            "--check-out",
            "2024-04-12",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    booking = payload["code"]
    assert payload["status"] == "booked" and payload["nights"] == 2
    # The same bed over the same nights is a conflict, exit 1.
    assert (
        run(
            db,
            *actor,
            "bothy",
            "book",
            "ALP-BTH/B1",
            "V2",
            "--check-in",
            "2024-04-11",
            "--check-out",
            "2024-04-13",
        )
        == 1
    )
    capsys.readouterr()
    # No deposit, no key: check-in is refused, exit 1.
    assert run(db, *actor, "bothy", "check-in", booking, "--on", "2024-04-10") == 1
    capsys.readouterr()
    assert (
        run(db, "--json", *actor, "bothy", "deposit", booking, "--on", "2024-04-08")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["deposit_paid_on"] == "2024-04-08"
    assert (
        run(db, "--json", *actor, "bothy", "check-in", booking, "--on", "2024-04-10")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "checked_in"
    assert payload["key_issued_on"] == "2024-04-10"
    assert run(db, "--json", "bothy", "occupancy", "--on", "2024-04-10") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_in_house"] == 1
    assert payload["rooms"][0]["guests"][0]["person"] == "V1"
    # Checkout waits for the key.
    assert run(db, *actor, "bothy", "check-out", booking, "--on", "2024-04-12") == 1
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "bothy",
            "check-out",
            booking,
            "--key-returned",
            "--deduction",
            "5.00",
            "--deduction-reason",
            "broken mug",
            "--on",
            "2024-04-12",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "checked_out"
    assert payload["refund_cents"] == 1500
    assert run(db, "--json", "bothy", "rooms") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rooms"][0]["needs_cleaning"] is True
    assert (
        run(
            db,
            "--json",
            *actor,
            "bothy",
            "clean",
            "ALP-BTH",
            "--cleaner",
            "Warden",
            "--on",
            "2024-04-12",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["needs_cleaning"] is False
    assert run(db, "--json", "bothy", "bookings", "--status", "checked_out") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert run(db, "--json", "bothy", "show", booking) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["bed"] == "ALP-BTH/B1" and payload["person"] == "V1"
    assert run(db, "--json", "bothy", "beds", "--room", "ALP-BTH") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 2
    assert run(db, "--json", "bothy", "room-show", "ALP-BTH") == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["bed_list"]) == 2 and len(payload["cleanings"]) == 1
    # A cancelled booking frees the bed; the rebooking then no-shows.
    assert (
        run(
            db,
            "--json",
            *actor,
            "bothy",
            "book",
            "ALP-BTH/B2",
            "V2",
            "--check-in",
            "2024-04-17",
            "--check-out",
            "2024-04-18",
        )
        == 0
    )
    second = json.loads(capsys.readouterr().out)["code"]
    assert (
        run(db, "--json", *actor, "bothy", "cancel", second, "--on", "2024-04-15") == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "cancelled"
    assert (
        run(
            db,
            "--json",
            *actor,
            "bothy",
            "book",
            "ALP-BTH/B2",
            "V2",
            "--check-in",
            "2024-04-17",
            "--check-out",
            "2024-04-18",
        )
        == 0
    )
    second = json.loads(capsys.readouterr().out)["code"]
    assert (
        run(db, "--json", *actor, "bothy", "no-show", second, "--on", "2024-04-17") == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "no_show"
    assert (
        run(
            db,
            *actor,
            "bothy",
            "bed-status",
            "ALP-BTH/B2",
            "--status",
            "out_of_service",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "bothy", "beds", "--status", "out_of_service") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert run(db, *actor, "bothy", "room-close", "ALP-BTH") == 0
    capsys.readouterr()
    assert run(db, "--json", "bothy", "rooms", "--status", "closed") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert run(db, *actor, "bothy", "room-reopen", "ALP-BTH") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "bothy",
            "report",
            "--from",
            "2024-04-01",
            "--to",
            "2024-04-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["nights_stayed"] == 2
    assert payload["deposits_refunded_cents"] == 1500
    assert payload["deductions_cents"] == 500
    assert payload["cancellations"] == 1 and payload["no_shows"] == 1
    assert payload["rooms_needing_cleaning"] == []
