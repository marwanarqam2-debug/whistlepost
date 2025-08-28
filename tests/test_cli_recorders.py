import json
from pathlib import Path

import pytest
from test_store_cli import run

ACTOR = ["--actor", "A. Signalman"]
CHECKSUM_A = "a" * 64
CHECKSUM_B = "b" * 64


def call(db: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    assert run(db, "--json", *ACTOR, *args) == 0, args
    return json.loads(capsys.readouterr().out)


def setup_line(db: Path) -> None:
    setup = (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0", "--loop"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4", "--loop"),
        (
            "section",
            "add",
            "S1",
            "ALP",
            "BEX",
            "--length-km",
            "6.4",
            "--speed-limit",
            "40",
        ),
        ("person", "add", "FT01", "Fay Fitter"),
        (
            "person",
            "competency",
            "FT01",
            "fitter",
            "--assessed",
            "2026-01-01",
            "--expires",
            "2027-06-01",
        ),
        ("person", "add", "SM01", "Stan Stationmaster"),
        (
            "person",
            "competency",
            "SM01",
            "station_master",
            "--assessed",
            "2026-01-01",
            "--expires",
            "2027-06-01",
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
            "2027-12-01",
            "--boiler-cert",
            "2027-12-01",
        ),
        ("locomotive", "status", "7820", "operational", "--on", "2026-09-01"),
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args


def test_recorder_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_line(db)
    capsys.readouterr()

    # No actor is unusable input, exit 2.
    assert (
        run(
            db,
            "recorder",
            "add",
            "OTMR-001",
            "--calibration-due",
            "2027-03-01",
        )
        == 2
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "recorder",
        "add",
        "OTMR-001",
        "--calibration-due",
        "2027-03-01",
        "--manufacturer",
        "Hasler",
        "--at",
        "2026-08-01T08:00",
    )
    assert payload["code"] == "RCR0001"
    assert payload["status"] == "spare"

    # An out-of-calibration unit cannot be fitted: exit 1.
    call(
        db,
        capsys,
        "recorder",
        "add",
        "OTMR-OLD",
        "--calibration-due",
        "2026-08-01",
        "--at",
        "2026-08-01T08:05",
    )
    assert (
        run(
            db,
            *ACTOR,
            "recorder",
            "fit",
            "RCR0002",
            "--locomotive",
            "7820",
            "--by",
            "FT01",
            "--at",
            "2026-09-01T08:00",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "recorder",
        "fit",
        "OTMR-001",
        "--locomotive",
        "7820",
        "--by",
        "FT01",
        "--at",
        "2026-09-01T08:00",
    )
    assert payload["status"] == "fitted"
    assert payload["locomotive"] == "7820"

    # Removal before any download is refused: exit 1.
    assert (
        run(
            db,
            *ACTOR,
            "recorder",
            "remove",
            "RCR0001",
            "--reason",
            "swap",
            "--by",
            "FT01",
            "--at",
            "2026-09-03T09:00",
        )
        == 1
    )
    capsys.readouterr()
    # A malformed checksum is unusable input, exit 2.
    assert (
        run(
            db,
            *ACTOR,
            "recorder",
            "download",
            "RCR0001",
            "--period-start",
            "2026-09-01T09:00",
            "--period-end",
            "2026-09-08T09:00",
            "--file",
            "7820.otmr",
            "--checksum",
            "xyz",
            "--size-bytes",
            "10000000",
            "--by",
            "SH01",
            "--at",
            "2026-09-08T10:00",
        )
        == 2
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "recorder",
        "download",
        "RCR0001",
        "--period-start",
        "2026-09-01T09:00",
        "--period-end",
        "2026-09-08T09:00",
        "--file",
        "7820.otmr",
        "--checksum",
        CHECKSUM_A,
        "--size-bytes",
        "10000000",
        "--by",
        "SH01",
        "--at",
        "2026-09-08T10:00",
    )
    assert payload["code"] == "RDL0001"
    assert payload["calibration_in_date"] is True
    assert payload["complete"] is True

    # A speed finer than a tenth is unusable input, exit 2.
    assert (
        run(
            db,
            *ACTOR,
            "recorder",
            "event",
            "RDL0001",
            "--kind",
            "overspeed",
            "--severity",
            "minor",
            "--description",
            "fast through the limit",
            "--occurred",
            "2026-09-02T10:10",
            "--section",
            "S1",
            "--speed",
            "45.55",
            "--by",
            "SM01",
            "--at",
            "2026-09-08T11:00",
        )
        == 2
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "recorder",
        "event",
        "RDL0001",
        "--kind",
        "overspeed",
        "--severity",
        "minor",
        "--description",
        "45.5 km/h through the 40 limit",
        "--occurred",
        "2026-09-02T10:10",
        "--section",
        "S1",
        "--speed",
        "45.5",
        "--by",
        "SM01",
        "--at",
        "2026-09-08T11:00",
    )
    # Claimed minor; 5.5 km/h over the section limit is major.
    assert payload["code"] == "REV0001"
    assert payload["severity"] == "major"
    assert payload["excess_kmh"] == 5.5
    assert payload["limit_kmh"] == 40.0

    # Wrong checksum quarantines; the true one releases and verifies.
    payload = call(
        db,
        capsys,
        "recorder",
        "verify",
        "RDL0001",
        "--checksum",
        CHECKSUM_B,
        "--by",
        "SH01",
        "--at",
        "2026-09-08T12:00",
    )
    assert payload["checksum_matched"] is False
    assert payload["status"] == "quarantined"
    payload = call(
        db,
        capsys,
        "recorder",
        "verify",
        "RDL0001",
        "--checksum",
        CHECKSUM_A,
        "--by",
        "SH01",
        "--at",
        "2026-09-08T13:00",
    )
    assert payload["checksum_matched"] is True
    assert payload["status"] == "received"
    payload = call(
        db,
        capsys,
        "recorder",
        "analyse",
        "RDL0001",
        "--by",
        "SM01",
        "--at",
        "2026-09-08T14:00",
    )
    assert payload["status"] == "analysed"

    # Archiving waits for the event to close.
    assert (
        run(
            db,
            *ACTOR,
            "recorder",
            "archive",
            "RDL0001",
            "--archive-ref",
            "BOX-7",
            "--by",
            "SH01",
            "--at",
            "2026-09-09T09:00",
        )
        == 1
    )
    capsys.readouterr()
    call(
        db,
        capsys,
        "recorder",
        "review",
        "REV0001",
        "--notes",
        "trace checked",
        "--by",
        "SM01",
        "--at",
        "2026-09-09T10:00",
    )
    call(
        db,
        capsys,
        "recorder",
        "action",
        "REV0001",
        "--action",
        "brief the driver",
        "--owner",
        "SM01",
        "--due",
        "2026-09-20",
        "--by",
        "SM01",
        "--at",
        "2026-09-09T11:00",
    )
    payload = call(
        db,
        capsys,
        "recorder",
        "close-event",
        "REV0001",
        "--closure",
        "briefed",
        "--by",
        "SM01",
        "--at",
        "2026-09-10T09:00",
    )
    assert payload["status"] == "closed"
    payload = call(
        db,
        capsys,
        "recorder",
        "archive",
        "RDL0001",
        "--archive-ref",
        "BOX-7",
        "--by",
        "SH01",
        "--at",
        "2026-09-10T10:00",
    )
    assert payload["status"] == "archived"

    # Claimed pass at +0.8 km/h error fails anyway; +0.2 passes.
    payload = call(
        db,
        capsys,
        "recorder",
        "calibrate",
        "RCR0001",
        "--error",
        "+0.8",
        "--cost",
        "120.00",
        "--by",
        "FT01",
        "--at",
        "2026-09-12T09:00",
    )
    assert payload["calibration"]["result"] == "fail"
    assert payload["status"] == "faulty"
    assert payload["defect_id"] is not None
    payload = call(
        db,
        capsys,
        "recorder",
        "calibrate",
        "RCR0001",
        "--error",
        "+0.2",
        "--cost",
        "120.00",
        "--by",
        "FT01",
        "--at",
        "2026-09-13T09:00",
    )
    assert payload["calibration"]["result"] == "pass"
    assert payload["calibration"]["next_due_on"] == "2027-09-13"
    assert payload["status"] == "fitted"

    payload = call(db, capsys, "recorder", "list", "--status", "fitted")
    assert payload["count"] == 1
    payload = call(db, capsys, "recorder", "show", "RCR0001", "--on", "2026-09-14")
    assert payload["downloads"] == 1
    assert payload["events"] == 1
    assert payload["download_rows"][0]["status"] == "archived"
    payload = call(db, capsys, "recorder", "downloads", "--locomotive", "7820")
    assert payload["count"] == 1
    payload = call(db, capsys, "recorder", "download-show", "RDL0001")
    assert payload["event_rows"][0]["code"] == "REV0001"
    payload = call(db, capsys, "recorder", "events", "--severity", "major")
    assert payload["count"] == 1
    payload = call(db, capsys, "recorder", "event-show", "REV0001")
    assert payload["status"] == "closed"
    payload = call(db, capsys, "recorder", "calibrations", "--unit", "RCR0001")
    assert payload["count"] == 2
    payload = call(
        db, capsys, "recorder", "compliance", "RCR0001", "--on", "2026-09-14"
    )
    assert payload["compliant"] is True
    payload = call(db, capsys, "recorder", "locomotive", "7820", "--on", "2026-09-14")
    assert payload["recorder"]["code"] == "RCR0001"
    assert payload["reliance_blocked"] == []
    payload = call(db, capsys, "recorder", "due", "--on", "2026-10-10")
    assert payload["overdue_download_count"] == 1
    payload = call(db, capsys, "recorder", "league")
    assert payload["by_locomotive"][0]["name"] == "7820"
    assert payload["by_locomotive"][0]["worst_excess_kmh"] == 5.5
    payload = call(db, capsys, "recorder", "report", "--on", "2026-09-14")
    assert payload["units"] == 2
    assert payload["events"] == 1
    assert payload["calibrations_failed"] == 1
    assert payload["calibration_cost"] == "$240.00"
    # Unknown unit is unusable input.
    assert run(db, "--json", "recorder", "show", "RCR9999") == 2
    capsys.readouterr()
