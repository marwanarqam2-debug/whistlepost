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
        ("person", "add", "GD01", "Gail Guard"),
        (
            "person",
            "competency",
            "GD01",
            "guard",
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
        ("locomotive", "status", "7820", "operational", "--on", "2026-09-05"),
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
        ("locomotive", "status", "8137", "operational", "--on", "2026-09-05"),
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
        ("vehicle", "status", "C1", "operational", "--on", "2026-09-05"),
        (
            "vehicle",
            "add",
            "C2",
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
        ("vehicle", "status", "C2", "operational", "--on", "2026-09-05"),
        ("formation", "create", "F1", "--purpose", "passenger", "--locomotive", "7820"),
        ("formation", "add", "F1", "C1"),
        ("formation", "add", "F1", "C2"),
        ("formation", "status", "F1", "ready", "--on", "2026-09-05"),
        (
            "service",
            "plan",
            "SVC1",
            "--date",
            "2026-09-05",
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
        (
            "service",
            "plan",
            "SVC2",
            "--date",
            "2026-09-05",
            "--formation",
            "F1",
            "--from",
            "CIN",
            "--to",
            "ALP",
            "--depart",
            "13:00",
            "--arrive",
            "14:00",
        ),
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args


def test_rescue_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup_line(db)
    capsys.readouterr()

    add_args = (
        "rescue",
        "add",
        "SVC1",
        "S1",
        "--chainage",
        "3200",
        "--cause",
        "loco_failure",
        "--passengers",
        "80",
        "--vulnerable",
        "6",
        "--reported-by",
        "GD01",
        "--at",
        "2026-09-05T10:20",
    )
    # Mutations need an actor; a malformed moment is unusable input.
    assert run(db, *add_args) == 2
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "rescue",
            "add",
            "SVC1",
            "S1",
            "--chainage",
            "1",
            "--cause",
            "medical",
            "--passengers",
            "1",
            "--at",
            "tomorrow",
        )
        == 2
    )
    capsys.readouterr()
    payload = call(db, capsys, *add_args)
    assert payload["code"] == "RES0001"
    assert payload["status"] == "reported"
    assert payload["failed_train_weight_kg"] == 124_500
    assert payload["passengers"]["remaining"] == 80

    # Dispatch before assessment/authority is a negative answer.
    assert (
        run(
            db,
            *ACTOR,
            "rescue",
            "dispatch",
            "RES0001",
            "--locomotive",
            "8137",
            "--driver",
            "DR01",
            "--at",
            "2026-09-05T10:30",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "rescue",
        "assess",
        "RES0001",
        "--by",
        "SM01",
        "--haul-to",
        "BEX",
        "--estimate",
        "90",
        "--at",
        "2026-09-05T10:35",
    )
    assert payload["status"] == "assessed"
    payload = call(
        db,
        capsys,
        "rescue",
        "authority",
        "RES0001",
        "--by",
        "SG01",
        "--valid-minutes",
        "30",
        "--at",
        "2026-09-05T10:40",
    )
    assert payload["issued_authority"]["code"] == "AUTH0001"
    assert payload["authority"]["expires_at"] == "2026-09-05T11:10"
    payload = call(
        db,
        capsys,
        "rescue",
        "dispatch",
        "RES0001",
        "--locomotive",
        "8137",
        "--driver",
        "DR01",
        "--at",
        "2026-09-05T10:50",
    )
    assert payload["status"] == "dispatched"
    assert payload["haulage"]["dead_train_kg"] == 124_500

    payload = call(
        db,
        capsys,
        "rescue",
        "detrain",
        "RES0001",
        "--count",
        "50",
        "--vulnerable",
        "4",
        "--supervised-by",
        "GD01",
        "--at",
        "2026-09-05T11:00",
    )
    assert payload["passengers"]["remaining"] == 30
    payload = call(
        db,
        capsys,
        "rescue",
        "welfare",
        "RES0001",
        "--by",
        "GD01",
        "--present",
        "30",
        "--water",
        "--at",
        "2026-09-05T11:05",
    )
    assert payload["welfare"]["checks"] == 1
    payload = call(
        db,
        capsys,
        "rescue",
        "transport",
        "RES0001",
        "--kind",
        "bus",
        "--provider",
        "Valley Coaches",
        "--capacity",
        "50",
        "--cost",
        "400",
        "--at",
        "2026-09-05T11:06",
    )
    assert payload["transport"]["code"] == "RTP0001"

    # The authority expired at 11:10; coupling at 11:15 is refused.
    assert (
        run(db, *ACTOR, "rescue", "couple", "RES0001", "--at", "2026-09-05T11:15") == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "rescue",
        "authority",
        "RES0001",
        "--by",
        "SG01",
        "--valid-minutes",
        "120",
        "--at",
        "2026-09-05T11:16",
    )
    assert payload["issued_authority"]["code"] == "AUTH0002"
    payload = call(
        db, capsys, "rescue", "couple", "RES0001", "--at", "2026-09-05T11:20"
    )
    assert payload["status"] == "coupled"
    payload = call(
        db,
        capsys,
        "rescue",
        "haul-clear",
        "RES0001",
        "--to",
        "BEX",
        "--at",
        "2026-09-05T11:50",
    )
    assert payload["cleared_to"] == "BEX"
    # Token still out: reopening is refused until it is surrendered.
    assert (
        run(
            db,
            *ACTOR,
            "rescue",
            "reopen",
            "RES0001",
            "--by",
            "SG01",
            "--at",
            "2026-09-05T12:00",
        )
        == 1
    )
    capsys.readouterr()
    call(db, capsys, "rescue", "surrender", "RES0001", "--at", "2026-09-05T11:55")
    payload = call(
        db,
        capsys,
        "rescue",
        "reopen",
        "RES0001",
        "--by",
        "SG01",
        "--at",
        "2026-09-05T12:10",
    )
    assert payload["delay_minutes"] == 110

    payload = call(
        db,
        capsys,
        "rescue",
        "cancel-service",
        "RES0001",
        "SVC2",
        "--affected",
        "40",
        "--at",
        "2026-09-05T12:15",
    )
    assert payload["cancellation"]["refund_liability_cents"] == 60_000
    payload = call(
        db,
        capsys,
        "rescue",
        "detrain",
        "RES0001",
        "--count",
        "30",
        "--vulnerable",
        "2",
        "--method",
        "platform",
        "--destination",
        "BEX",
        "--at",
        "2026-09-05T12:20",
    )
    assert payload["passengers"]["remaining"] == 0
    call(
        db,
        capsys,
        "rescue",
        "transport-update",
        "RTP0001",
        "--status",
        "arrived",
        "--at",
        "2026-09-05T12:25",
    )
    payload = call(
        db,
        capsys,
        "rescue",
        "transport-update",
        "RTP0001",
        "--status",
        "departed",
        "--carried",
        "50",
        "--at",
        "2026-09-05T12:35",
    )
    assert payload["passengers"]["carried_onward"] == 50
    call(
        db,
        capsys,
        "rescue",
        "transport-update",
        "RTP0001",
        "--status",
        "completed",
        "--at",
        "2026-09-05T13:10",
    )
    # No costs yet: closing is a negative answer.
    assert (
        run(db, *ACTOR, "rescue", "close", "RES0001", "--at", "2026-09-05T13:15") == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "rescue",
        "cost",
        "RES0001",
        "--kind",
        "crew",
        "--amount",
        "180",
        "--crew-minutes",
        "240",
        "--at",
        "2026-09-05T13:16",
    )
    # Crew 180 + bus 400 + refunds 600.
    assert payload["settlement"]["total_cents"] == 118_000
    payload = call(db, capsys, "rescue", "close", "RES0001", "--at", "2026-09-05T13:20")
    assert payload["status"] == "closed"

    assert run(db, "--json", "rescue", "list", "--at", "2026-09-05T14:00") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(db, "--json", "rescue", "show", "RES0001", "--at", "2026-09-05T14:00") == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["timeline"][0]["kind"] == "reported"
    assert payload["transport_rows"][0]["status"] == "completed"
    assert len(payload["authorities"]) == 2
    assert (
        run(db, "--json", "rescue", "compliance", "RES0001", "--at", "2026-09-05T14:00")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["compliant"] is True
    assert (
        run(db, "--json", "rescue", "settlement", "RES0001", "--at", "2026-09-05T14:00")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["total"] == "$1,180.00"
    assert run(db, "--json", "rescue", "report", "--at", "2026-09-05T14:00") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["by_status"] == {"closed": 1}
    assert payload["total_delay_minutes"] == 110
    assert run(db, "--json", "rescue", "due", "--at", "2026-09-05T14:00") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["welfare_overdue"] == []
    # Unknown rescue is unusable input.
    assert run(db, "--json", "rescue", "show", "RES9999") == 2
    capsys.readouterr()
