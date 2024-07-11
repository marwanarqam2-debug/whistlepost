import json
from pathlib import Path

import pytest
from test_store_cli import run


def _setup(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("person", "add", "DRV01", "Dana Driver"),
        (
            "feeder",
            "route-add",
            "F1",
            "Milltown link",
            "--station",
            "ALP",
            "--terminus",
            "Milltown",
            "--distance-km",
            "12",
            "--minutes",
            "30",
            "--kind",
            "mainline_link",
            "--on",
            "2026-06-01",
        ),
        (
            "feeder",
            "stop-add",
            "F1",
            "Milltown market square",
            "--offset",
            "0",
            "--interchange",
            "--on",
            "2026-06-01",
        ),
        (
            "feeder",
            "stop-add",
            "F1",
            "Alport station",
            "--offset",
            "30",
            "--at-station",
            "--on",
            "2026-06-01",
        ),
        (
            "feeder",
            "bus-add",
            "AB12 CDE",
            "--seats",
            "20",
            "--wheelchair-spaces",
            "2",
            "--step-free",
            "--test-expires",
            "2027-06-01",
            "--insurance-expires",
            "2027-06-01",
            "--on",
            "2026-06-01",
        ),
        (
            "feeder",
            "driver-add",
            "DRV01",
            "--licence-category",
            "D",
            "--licence-expires",
            "2027-06-01",
            "--medical-expires",
            "2027-06-01",
            "--on",
            "2026-06-01",
        ),
        (
            "feeder",
            "trip-schedule",
            "F1",
            "--date",
            "2026-06-06",
            "--departs",
            "09:00",
            "--bus",
            "AB12 CDE",
            "--driver",
            "FDR0001",
            "--on",
            "2026-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()


def test_feeder_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    assert run(db, "--json", "feeder", "route-show", "F1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is True
    assert payload["adult_fare_cents"] == 500
    assert run(db, "--json", "feeder", "trip-list", "--date", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["trips"][0]["departs"] == "09:00"
    assert payload["trips"][0]["arrives"] == "09:30"
    # Book, pay, board, check in, depart late, arrive.
    assert (
        run(
            db,
            "--actor",
            "A",
            "feeder",
            "booking-add",
            "FTP0001",
            "--passenger",
            "The Hart family",
            "--party",
            "4",
            "--wheelchair-spaces",
            "1",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "feeder",
            "booking-pay",
            "FBK0001",
            "--payment-method",
            "card",
        )
        == 0
    )
    capsys.readouterr()
    # Check-in before boarding is a negative answer, exit 1.
    assert run(db, "--actor", "A", "feeder", "booking-check-in", "FBK0001") == 1
    capsys.readouterr()
    for args in (
        ("feeder", "trip-boarding", "FTP0001", "--at", "08:50"),
        ("feeder", "booking-check-in", "FBK0001"),
        ("feeder", "trip-depart", "FTP0001", "--at", "09:08"),
        ("feeder", "trip-arrive", "FTP0001", "--at", "09:41"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    assert run(db, "--json", "feeder", "trip-show", "FTP0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "arrived"
    assert payload["departure_delay_minutes"] == 8
    assert payload["arrival_delay_minutes"] == 11
    assert payload["checked_in_passengers"] == 4
    assert payload["revenue_cents"] == 2000
    assert payload["bookings"][0]["status"] == "checked_in"
    # Revenue and report read back over the same rows.
    assert (
        run(
            db,
            "--json",
            "feeder",
            "revenue",
            "--from",
            "2026-06-06",
            "--to",
            "2026-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["totals"]["revenue_cents"] == 2000
    assert payload["totals"]["load_factor_percent"] == 20.0
    assert run(db, "--json", "feeder", "report", "--on", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["routes_active"] == 1
    assert payload["trips_today"] == 1
    assert run(db, "--json", "feeder", "expiring", "--on", "2027-05-15") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 4
    assert (
        run(
            db,
            "--json",
            "feeder",
            "driver-day",
            "FDR0001",
            "--date",
            "2026-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["driving_minutes"] == 30


def test_feeder_cli_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    # Missing actor on a write: exit 2.
    assert run(db, "feeder", "booking-add", "FTP0001", "--passenger", "No Actor") == 2
    capsys.readouterr()
    # Unknown route: exit 2 with a stable code in JSON.
    assert run(db, "--json", "feeder", "route-show", "NOPE") == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"] == "not_found"
    # Over-capacity booking: exit 1.
    assert (
        run(
            db,
            "--actor",
            "A",
            "feeder",
            "booking-add",
            "FTP0001",
            "--passenger",
            "Too many",
            "--party",
            "21",
        )
        == 1
    )
    capsys.readouterr()
    # Suspended route takes no new trips: exit 1.
    assert (
        run(
            db,
            "--actor",
            "A",
            "feeder",
            "route-status",
            "F1",
            "suspended",
            "--reason",
            "roadworks",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "feeder",
            "trip-schedule",
            "F1",
            "--date",
            "2026-06-07",
            "--departs",
            "09:00",
            "--on",
            "2026-06-01",
        )
        == 1
    )
    capsys.readouterr()
    # Human rendering works for lists.
    assert run(db, "feeder", "bus-list", "--on", "2026-06-01") == 0
    out = capsys.readouterr().out
    assert "AB12 CDE" in out
