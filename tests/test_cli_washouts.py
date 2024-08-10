import json
from pathlib import Path

import pytest
from test_store_cli import run

ACTOR = ["--actor", "A. Signalman"]


def call(db: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    assert run(db, "--json", *ACTOR, *args) == 0, args
    return json.loads(capsys.readouterr().out)


def stage(
    db: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    by: str,
    at: str,
) -> dict:
    return call(db, capsys, "washout", name, "WSH0001", "--by", by, "--at", at)


def setup_shed(db: Path) -> None:
    setup = (
        ("person", "add", "FT01", "Fay Fitter"),
        (
            "person",
            "competency",
            "FT01",
            "fitter",
            "--assessed",
            "2024-01-01",
            "--expires",
            "2025-06-01",
        ),
        ("person", "add", "SH01", "Sam Shedhand"),
        (
            "locomotive",
            "add",
            "7820",
            "--kind",
            "steam",
            "--wheel-arrangement",
            "4-6-0",
            "--weight-t",
            "64.5",
            "--max-trailing-t",
            "200",
            "--max-speed",
            "80",
            "--tractive-effort-kn",
            "120",
            "--exam-due",
            "2025-12-01",
            "--boiler-cert",
            "2025-12-01",
        ),
        ("locomotive", "status", "7820", "operational", "--on", "2024-08-01"),
        (
            "locomotive",
            "add",
            "D1",
            "--kind",
            "diesel",
            "--wheel-arrangement",
            "B",
            "--weight-t",
            "40",
            "--max-trailing-t",
            "150",
            "--max-speed",
            "60",
            "--tractive-effort-kn",
            "90",
            "--exam-due",
            "2025-12-01",
        ),
        ("locomotive", "status", "D1", "operational", "--on", "2024-08-01"),
        ("steaming", "washout", "7820", "--by", "SH01", "--on", "2024-08-01"),
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args


def test_washout_job_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_shed(db)
    capsys.readouterr()

    # 43 calendar days after the baseline washout: overdue.
    payload = call(
        db,
        capsys,
        "washout",
        "due",
        "--locomotive",
        "7820",
        "--on",
        "2024-09-13",
    )
    assert payload["overdue"] is True
    assert payload["calendar_days_since"] == 43
    assert payload["calendar_deadline"] == "2024-09-12"

    # A diesel has no boiler: a negative answer, exit 1.
    assert (
        run(
            db,
            *ACTOR,
            "washout",
            "plan",
            "D1",
            "--for",
            "2024-09-14",
            "--by",
            "SH01",
            "--lead",
            "FT01",
            "--at",
            "2024-09-13T09:00",
        )
        == 1
    )
    capsys.readouterr()
    # No actor is unusable input, exit 2.
    assert (
        run(
            db,
            "washout",
            "plan",
            "7820",
            "--for",
            "2024-09-14",
            "--by",
            "SH01",
            "--lead",
            "FT01",
            "--at",
            "2024-09-13T09:00",
        )
        == 2
    )
    capsys.readouterr()

    payload = call(
        db,
        capsys,
        "washout",
        "plan",
        "7820",
        "--for",
        "2024-09-14",
        "--by",
        "SH01",
        "--lead",
        "FT01",
        "--at",
        "2024-09-13T09:00",
    )
    assert payload["code"] == "WSH0001"
    assert payload["status"] == "planned"
    assert payload["calendar_days_at_plan"] == 43

    # Out of order is an illegal transition, exit 1.
    assert (
        run(
            db,
            *ACTOR,
            "washout",
            "wash",
            "WSH0001",
            "--by",
            "SH01",
            "--at",
            "2024-09-14T08:00",
        )
        == 1
    )
    capsys.readouterr()

    stage(db, capsys, "drain", "SH01", "2024-09-14T08:00")
    # Plugs out before the boiler cools: exit 1.
    assert (
        run(
            db,
            *ACTOR,
            "washout",
            "plugs",
            "WSH0001",
            "--by",
            "SH01",
            "--at",
            "2024-09-14T10:00",
        )
        == 1
    )
    capsys.readouterr()
    stage(db, capsys, "plugs", "SH01", "2024-09-14T12:00")
    stage(db, capsys, "wash", "SH01", "2024-09-14T14:00")
    payload = call(
        db,
        capsys,
        "washout",
        "finding",
        "WSH0001",
        "--kind",
        "scale",
        "--severity",
        "minor",
        "--scale-mm",
        "3.5",
        "--description",
        "3.5mm scale on the barrel",
        "--by",
        "FT01",
        "--at",
        "2024-09-14T14:30",
    )
    # 3.5mm of scale is major whatever the recorder claimed.
    assert payload["finding"]["severity"] == "major"
    assert payload["finding"]["code"] == "WSHF0001"
    stage(db, capsys, "inspect", "FT01", "2024-09-14T15:00")
    stage(db, capsys, "refill", "SH01", "2024-09-14T16:00")
    payload = call(
        db,
        capsys,
        "washout",
        "steam-test",
        "WSH0001",
        "--by",
        "FT01",
        "--pressure-psi",
        "180",
        "--leaks",
        "1",
        "--at",
        "2024-09-14T20:00",
    )
    assert payload["steam_test_passed"] is False
    assert payload["status"] == "refilled"
    payload = call(
        db,
        capsys,
        "washout",
        "steam-test",
        "WSH0001",
        "--by",
        "FT01",
        "--pressure-psi",
        "180",
        "--at",
        "2024-09-14T21:00",
    )
    assert payload["steam_test_passed"] is True
    assert payload["steam_test_attempts"] == 2

    # The open major finding blocks the return.
    assert (
        run(
            db,
            *ACTOR,
            "washout",
            "return",
            "WSH0001",
            "--by",
            "FT01",
            "--at",
            "2024-09-14T21:45",
        )
        == 1
    )
    capsys.readouterr()
    call(
        db,
        capsys,
        "washout",
        "resolve-finding",
        "WSHF0001",
        "--resolution",
        "barrel descaled",
        "--by",
        "FT01",
        "--at",
        "2024-09-14T21:50",
    )
    # Still no fresh water test after the refill.
    assert (
        run(
            db,
            *ACTOR,
            "washout",
            "return",
            "WSH0001",
            "--by",
            "FT01",
            "--at",
            "2024-09-14T21:55",
        )
        == 1
    )
    capsys.readouterr()
    # A pH finer than a tenth is unusable input, exit 2.
    assert (
        run(
            db,
            *ACTOR,
            "washout",
            "water-test",
            "7820",
            "--by",
            "SH01",
            "--tds",
            "1800",
            "--ph",
            "10.85",
            "--hardness",
            "20",
            "--job",
            "WSH0001",
            "--at",
            "2024-09-14T22:00",
        )
        == 2
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "washout",
        "water-test",
        "7820",
        "--by",
        "SH01",
        "--tds",
        "1800",
        "--ph",
        "10.8",
        "--hardness",
        "20",
        "--chemical",
        "tannin compound",
        "--dose-kg",
        "2.5",
        "--job",
        "WSH0001",
        "--at",
        "2024-09-14T22:00",
    )
    assert payload["verdict"] == "in_spec"
    assert payload["dose_kg"] == 2.5
    payload = call(
        db,
        capsys,
        "washout",
        "return",
        "WSH0001",
        "--by",
        "FT01",
        "--at",
        "2024-09-14T22:15",
    )
    assert payload["status"] == "returned_to_service"
    assert payload["washout_cycle_reset_on"] == "2024-09-14"

    payload = call(
        db,
        capsys,
        "washout",
        "cost",
        "WSH0001",
        "--kind",
        "labour",
        "--labour-minutes",
        "600",
        "--rate",
        "25.00",
        "--at",
        "2024-09-15T09:00",
    )
    assert payload["costs"]["labour_cents"] == 25_000
    payload = call(
        db,
        capsys,
        "washout",
        "cost",
        "WSH0001",
        "--kind",
        "chemicals",
        "--chemical-kg",
        "12.5",
        "--price-kg",
        "8.40",
        "--at",
        "2024-09-15T09:05",
    )
    assert payload["costs"]["total_cents"] == 35_500
    payload = call(
        db,
        capsys,
        "washout",
        "costs",
        "WSH0001",
        "--at",
        "2024-09-15T10:00",
    )
    assert payload["total"] == "$355.00"

    payload = call(db, capsys, "washout", "show", "WSH0001", "--at", "2024-09-15T10:00")
    assert payload["findings"][0]["status"] == "resolved"
    assert payload["water_tests"][0]["verdict"] == "in_spec"
    assert payload["due"]["last_washout_on"] == "2024-09-14"
    payload = call(db, capsys, "washout", "list", "--status", "returned_to_service")
    assert payload["count"] == 1
    payload = call(db, capsys, "washout", "due", "--on", "2024-09-15")
    assert payload["overdue_count"] == 0
    assert payload["in_washout_count"] == 0
    payload = call(db, capsys, "washout", "report", "--on", "2024-09-15")
    assert payload["returned_jobs"] == 1
    assert payload["cost_total_cents"] == 35_500
    assert payload["average_turnaround_hours"] == 14.2
    payload = call(db, capsys, "washout", "water-tests", "--locomotive", "7820")
    assert payload["count"] == 1
    # Unknown job is unusable input.
    assert run(db, "--json", "washout", "show", "WSH9999") == 2
    capsys.readouterr()
