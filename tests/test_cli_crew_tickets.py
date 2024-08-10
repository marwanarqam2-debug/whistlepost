"""End-to-end CLI: build a train, crew it, sell seats on it."""

import json
from pathlib import Path

import pytest
from test_store_cli import run


def actor(db: Path, *args: str) -> int:
    return run(db, "--actor", "A. Signalman", *args)


def test_crew_and_tickets_via_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for code, name, km in (("ALP", "Alport", "0"), ("CIN", "Cinderford", "11.8")):
        assert actor(db, "station", "add", code, name, "--milepost-km", km) == 0
    assert (
        actor(
            db,
            "section",
            "add",
            "S1",
            "ALP",
            "CIN",
            "--length-km",
            "11.8",
            "--speed-limit",
            "40",
        )
        == 0
    )
    assert (
        actor(
            db,
            "locomotive",
            "add",
            "7802",
            "--kind",
            "steam",
            "--wheel-arrangement",
            "4-6-0",
            "--weight-t",
            "72",
            "--max-trailing-t",
            "300",
            "--max-speed",
            "60",
            "--tractive-effort-kn",
            "120",
            "--boiler-cert",
            "2025-01-01",
            "--exam-due",
            "2025-01-01",
        )
        == 0
    )
    assert (
        actor(db, "locomotive", "status", "7802", "operational", "--on", "2024-06-06")
        == 0
    )
    assert (
        actor(
            db,
            "vehicle",
            "add",
            "M1",
            "--kind",
            "carriage",
            "--seats",
            "64",
            "--weight-t",
            "32",
            "--length-m",
            "20",
            "--brake",
            "vacuum",
            "--exam-due",
            "2025-01-01",
        )
        == 0
    )
    assert (
        actor(db, "vehicle", "status", "M1", "operational", "--on", "2024-06-06") == 0
    )
    assert (
        actor(
            db,
            "formation",
            "create",
            "SET-A",
            "--purpose",
            "passenger",
            "--locomotive",
            "7802",
        )
        == 0
    )
    assert actor(db, "formation", "add", "SET-A", "M1") == 0
    assert actor(db, "formation", "status", "SET-A", "ready", "--on", "2024-06-06") == 0
    assert (
        actor(
            db,
            "service",
            "plan",
            "2A01",
            "--date",
            "2024-06-06",
            "--formation",
            "SET-A",
            "--from",
            "ALP",
            "--to",
            "CIN",
            "--depart",
            "10:00",
            "--arrive",
            "11:00",
        )
        == 0
    )

    for code, role in (("DR01", "driver"), ("FM01", "fireman"), ("GD01", "guard")):
        assert actor(db, "person", "add", code, f"Person {code}") == 0
        assert (
            actor(
                db,
                "person",
                "competency",
                code,
                role,
                "--assessed",
                "2023-01-01",
                "--expires",
                "2025-06-01",
            )
            == 0
        )
        assert (
            actor(
                db, "person", "route-knowledge", code, "S1", "--expires", "2025-06-01"
            )
            == 0
        )
        assert (
            actor(db, "roster", "assign", "2A01", code, role, "--on", "2024-06-06") == 0
        )
    capsys.readouterr()
    assert run(db, "--json", "roster", "service", "2A01", "--on", "2024-06-06") == 0
    roster = json.loads(capsys.readouterr().out)["roster"]
    assert roster["complete"] is True
    assert run(db, "person", "list") == 0
    assert run(db, "person", "show", "DR01") == 0
    assert run(db, "person", "expiring", "--within-days", "30") == 0
    assert run(db, "roster", "person", "DR01") == 0

    assert (
        actor(
            db,
            "fare",
            "add",
            "AD-RTN",
            "Adult return",
            "--category",
            "adult",
            "--journey",
            "return",
            "--price",
            "18.00",
        )
        == 0
    )
    assert run(db, "fare", "list") == 0
    assert (
        actor(
            db,
            "booking",
            "create",
            "2A01",
            "--fare",
            "AD-RTN",
            "--customer",
            "Sam",
            "--party",
            "2",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--json", "booking", "availability", "2A01", "--on", "2024-06-06") == 0
    )
    availability = json.loads(capsys.readouterr().out)["availability"]
    assert availability["taken"] == 2 and availability["available"] == 62
    assert actor(db, "booking", "amend", "WP-000001", "--party", "3") == 0
    assert actor(db, "booking", "status", "WP-000001", "paid") == 0
    assert run(db, "booking", "show", "WP-000001") == 0
    assert run(db, "booking", "list", "--service", "2A01", "--on", "2024-06-06") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "booking",
            "revenue",
            "--from",
            "2024-06-01",
            "--to",
            "2024-06-30",
        )
        == 0
    )
    revenue = json.loads(capsys.readouterr().out)["revenue"]
    assert revenue["gross_cents"] == 5400 and revenue["passengers"] == 3
    assert actor(db, "roster", "withdraw", "2A01", "GD01", "--on", "2024-06-06") == 0
    assert (
        actor(
            db,
            "person",
            "unavailable",
            "GD01",
            "--from",
            "2024-07-01",
            "--to",
            "2024-07-07",
            "--reason",
            "holiday",
        )
        == 0
    )
    assert actor(db, "person", "status", "GD01", "suspended") == 0
    assert actor(db, "fare", "price", "AD-RTN", "19.50") == 0
    assert actor(db, "fare", "status", "AD-RTN", "retired") == 0
