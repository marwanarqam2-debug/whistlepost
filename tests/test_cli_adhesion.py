import json
from pathlib import Path

import pytest
from test_store_cli import run

ACTOR = ["--actor", "A. Signalman"]


def call(db: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    assert run(db, "--json", *ACTOR, *args) == 0, args
    return json.loads(capsys.readouterr().out)


def setup_line(db: Path) -> None:
    setup = (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4"),
        ("station", "add", "CIN", "Cinderford", "--milepost-km", "11.8"),
        (
            "section",
            "add",
            "S1",
            "ALP",
            "BEX",
            "--length-km",
            "6.4",
            "--gradient",
            "75",
            "--speed-limit",
            "40",
        ),
        (
            "section",
            "add",
            "S2",
            "BEX",
            "CIN",
            "--length-km",
            "5.5",
            "--gradient",
            "50",
            "--speed-limit",
            "25",
        ),
        ("person", "add", "SM01", "Sue Stationmaster"),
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
        ("person", "add", "SG01", "Sid Signalman"),
        (
            "person",
            "competency",
            "SG01",
            "signalman",
            "--assessed",
            "2026-01-01",
            "--expires",
            "2027-06-01",
        ),
        ("person", "add", "DR01", "Dan Driver"),
        (
            "person",
            "competency",
            "DR01",
            "driver",
            "--assessed",
            "2026-01-01",
            "--expires",
            "2027-06-01",
        ),
        ("person", "route-knowledge", "DR01", "S1", "--expires", "2027-06-01"),
        ("person", "add", "FT01", "Fred Fitter"),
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
        (
            "locomotive",
            "add",
            "8137",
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
            "2027-12-01",
        ),
        ("locomotive", "status", "8137", "operational", "--on", "2026-10-05"),
        (
            "vehicle",
            "add",
            "C1",
            "--kind",
            "carriage",
            "--weight-t",
            "30",
            "--length-m",
            "17",
            "--brake",
            "vacuum",
            "--exam-due",
            "2027-12-01",
            "--seats",
            "60",
        ),
        ("vehicle", "status", "C1", "operational", "--on", "2026-10-05"),
        ("formation", "create", "F1", "--purpose", "passenger", "--locomotive", "8137"),
        ("formation", "add", "F1", "C1"),
        ("formation", "status", "F1", "ready", "--on", "2026-10-05"),
        (
            "service",
            "plan",
            "SVC1",
            "--date",
            "2026-10-05",
            "--formation",
            "F1",
            "--from",
            "ALP",
            "--to",
            "CIN",
            "--depart",
            "10:00",
            "--arrive",
            "11:00",
        ),
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args


def test_adhesion_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup_line(db)
    capsys.readouterr()

    add_args = (
        "adhesion",
        "add",
        "S1",
        "--condition",
        "leaf_mulch",
        "--severity",
        "severe",
        "--effect",
        "both",
        "--service",
        "SVC1",
        "--reported-by",
        "DR01",
        "--chainage",
        "3200",
        "--overrun",
        "45",
        "--at",
        "2026-10-05T10:20",
    )
    # Mutations need an actor; a malformed moment is unusable input.
    assert run(db, *add_args) == 2
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "adhesion",
            "add",
            "S1",
            "--condition",
            "dew",
            "--severity",
            "minor",
            "--at",
            "tomorrow",
        )
        == 2
    )
    capsys.readouterr()
    payload = call(db, capsys, *add_args)
    assert payload["code"] == "ADH0001"
    assert payload["status"] == "reported"
    assert payload["season"] == "leaf_fall"

    # Restricting before assessment is a negative answer (exit 1).
    assert (
        run(
            db,
            *ACTOR,
            "adhesion",
            "restrict",
            "ADH0001",
            "--by",
            "SG01",
            "--max-speed",
            "10",
            "--at",
            "2026-10-05T10:30",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "adhesion",
        "assess",
        "ADH0001",
        "--by",
        "SM01",
        "--recommended-max",
        "10",
        "--at",
        "2026-10-05T10:35",
    )
    assert payload["status"] == "assessed"
    payload = call(
        db,
        capsys,
        "adhesion",
        "restrict",
        "ADH0001",
        "--by",
        "SG01",
        "--max-speed",
        "10",
        "--valid-minutes",
        "720",
        "--at",
        "2026-10-05T10:40",
    )
    assert payload["status"] == "restricted"
    assert payload["imposed_restriction"]["code"] == "ADHR0001"

    payload = call(
        db,
        capsys,
        "adhesion",
        "restrictions",
        "--in-force",
        "--at",
        "2026-10-05T11:00",
    )
    assert payload["count"] == 1
    assert payload["slowest_kmh"] == 10

    # Planning without a sander check is a fitness refusal (exit 1).
    assert (
        run(
            db,
            *ACTOR,
            "adhesion",
            "plan-treatment",
            "ADH0001",
            "--locomotive",
            "8137",
            "--driver",
            "DR01",
            "--planned-at",
            "2026-10-05T13:00",
            "--at",
            "2026-10-05T11:00",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "adhesion",
        "sander-check",
        "8137",
        "--by",
        "FT01",
        "--level-before",
        "80",
        "--at",
        "2026-10-05T11:05",
    )
    assert payload["result"] == "passed"
    payload = call(
        db,
        capsys,
        "adhesion",
        "sander-status",
        "8137",
        "--at",
        "2026-10-05T11:10",
    )
    assert payload["ready"] is True

    payload = call(
        db,
        capsys,
        "adhesion",
        "plan-treatment",
        "ADH0001",
        "--locomotive",
        "8137",
        "--driver",
        "DR01",
        "--planned-at",
        "2026-10-05T13:00",
        "--gel-price",
        "4.50",
        "--loco-rate",
        "85.00",
        "--at",
        "2026-10-05T11:15",
    )
    treatment = payload["planned_treatment"]
    assert treatment["code"] == "ADHT0001"
    assert treatment["planned_gel_ml"] == 16_000

    payload = call(
        db,
        capsys,
        "adhesion",
        "delay",
        "S1",
        "SVC1",
        "--minutes",
        "18",
        "--cause",
        "wheelslide",
        "--report",
        "ADH0001",
        "--by",
        "SG01",
        "--at",
        "2026-10-05T11:30",
    )
    assert payload["delay_minutes"] == 18

    payload = call(
        db,
        capsys,
        "adhesion",
        "complete-treatment",
        "ADHT0001",
        "--duration",
        "90",
        "--at",
        "2026-10-05T14:30",
    )
    assert payload["status"] == "treated"
    assert payload["completed_treatment"]["total_cost_cents"] == 19_950

    payload = call(
        db,
        capsys,
        "adhesion",
        "retest",
        "ADH0001",
        "--by",
        "DR01",
        "--at",
        "2026-10-05T15:00",
    )
    assert payload["status"] == "cleared"
    assert payload["lifted_restrictions"] == ["ADHR0001"]

    payload = call(
        db, capsys, "adhesion", "close", "ADH0001", "--at", "2026-10-05T15:30"
    )
    assert payload["status"] == "closed"

    payload = call(db, capsys, "adhesion", "list", "--status", "closed")
    assert payload["count"] == 1
    payload = call(db, capsys, "adhesion", "show", "ADH0001")
    assert payload["treatment_rows"][0]["total_cost"] == "$199.50"
    assert payload["delay_detail"][0]["cause"] == "wheelslide"
    payload = call(db, capsys, "adhesion", "delays")
    assert payload["worst_section"] == "S1"
    assert payload["total_delay_minutes"] == 18
    payload = call(db, capsys, "adhesion", "report", "--at", "2026-10-05T16:00")
    assert payload["treatment_cost_cents"] == 19_950
    payload = call(db, capsys, "adhesion", "due", "--at", "2026-10-05T16:00")
    assert payload["awaiting_assessment"] == []

    # Unknown report is unusable input; cancelling a closed one is not.
    assert run(db, "--json", "adhesion", "show", "ADH9999") == 2
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "adhesion",
            "cancel",
            "ADH0001",
            "--reason",
            "too late",
            "--at",
            "2026-10-05T16:30",
        )
        == 1
    )
    capsys.readouterr()
    # Human-readable output works too.
    assert run(db, "adhesion", "list") == 0
    capsys.readouterr()
