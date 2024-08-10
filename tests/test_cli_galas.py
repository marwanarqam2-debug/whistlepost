import json
from pathlib import Path

import pytest
from test_store_cli import run

ACTOR = ["--actor", "A. Signalman"]


def call(db: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    assert run(db, "--json", *ACTOR, *args) == 0, args
    return json.loads(capsys.readouterr().out)


def test_gala_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup = (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0", "--platforms", "2"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4"),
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
            "180",
            "--max-speed",
            "80",
            "--tractive-effort-kn",
            "90",
            "--boiler-cert",
            "2025-03-01",
            "--exam-due",
            "2024-12-01",
            "--home",
            "ALP",
        ),
        ("locomotive", "status", "7820", "operational", "--on", "2024-06-01"),
        ("person", "add", "DR01", "Dan Driver"),
        (
            "person",
            "competency",
            "DR01",
            "driver",
            "--assessed",
            "2024-01-01",
            "--expires",
            "2025-06-01",
        ),
        ("person", "add", "GD01", "Gail Guard"),
        (
            "person",
            "competency",
            "GD01",
            "guard",
            "--assessed",
            "2024-01-01",
            "--expires",
            "2025-06-01",
        ),
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args
    capsys.readouterr()

    add_args = (
        "gala",
        "add",
        "--name",
        "Autumn Steam Gala",
        "--theme",
        "Great Western",
        "--starts",
        "2024-09-04",
        "--ends",
        "2024-09-06",
        "--on",
        "2024-06-01",
    )
    # Mutations need an actor.
    assert run(db, *add_args) == 2
    capsys.readouterr()
    payload = call(db, capsys, *add_args)
    assert payload["code"] == "GAL0001"
    assert payload["status"] == "draft"
    assert payload["gala_days"] == 3

    # Publishing with nothing rostered is a negative answer.
    assert run(db, *ACTOR, "gala", "publish", "GAL0001", "--on", "2024-06-01") == 1
    capsys.readouterr()

    payload = call(
        db,
        capsys,
        "gala",
        "roster-loco",
        "GAL0001",
        "--loco",
        "7820",
        "--hire-fee",
        "900",
        "--on",
        "2024-06-01",
    )
    roster_id = payload["locomotive"]["roster_id"]
    assert payload["locomotive"]["hire_fee_cents"] == 90_000
    assert payload["hire_fees_outstanding_cents"] == 90_000

    for day in ("2024-09-04", "2024-09-05", "2024-09-06"):
        payload = call(
            db,
            capsys,
            "gala",
            "slot",
            "GAL0001",
            "--roster-id",
            str(roster_id),
            "--section",
            "S1",
            "--date",
            day,
            "--departs",
            "10:00",
            "--arrives",
            "10:40",
            "--direction",
            "up",
            "--origin",
            "ALP",
            "--platform",
            "1",
            "--trailing",
            "150",
            "--on",
            "2024-06-01",
        )
        assert payload["slot"]["engine"] == "7820"
    # An overlapping single-line slot is refused with exit 1.
    assert (
        run(
            db,
            *ACTOR,
            "gala",
            "slot",
            "GAL0001",
            "--roster-id",
            str(roster_id),
            "--section",
            "S1",
            "--date",
            "2024-09-04",
            "--departs",
            "10:20",
            "--arrives",
            "11:00",
            "--direction",
            "down",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()

    payload = call(
        db,
        capsys,
        "gala",
        "product",
        "GAL0001",
        "--name",
        "Three-day rover",
        "--kind",
        "multi_day",
        "--price",
        "60",
        "--concession-price",
        "45",
        "--capacity",
        "200",
        "--on",
        "2024-06-01",
    )
    assert payload["product"]["code"] == "GPR0001"
    assert payload["product"]["validity_days"] == 3

    # Tickets do not sell before publication.
    assert (
        run(
            db,
            *ACTOR,
            "gala",
            "sell",
            "GPR0001",
            "--buyer",
            "Ada",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()

    for day in ("2024-09-04", "2024-09-05", "2024-09-06"):
        for person, role in (("DR01", "driver"), ("GD01", "guard")):
            call(
                db,
                capsys,
                "gala",
                "shift",
                "GAL0001",
                "--person",
                person,
                "--role",
                role,
                "--date",
                day,
                "--starts",
                "08:00",
                "--ends",
                "16:00",
                "--on",
                "2024-06-01",
            )

    payload = call(db, capsys, "gala", "readiness", "GAL0001", "--on", "2024-06-01")
    assert payload["ready"] is True
    payload = call(db, capsys, "gala", "publish", "GAL0001", "--on", "2024-06-01")
    assert payload["status"] == "published"

    payload = call(
        db,
        capsys,
        "gala",
        "sell",
        "GPR0001",
        "--buyer",
        "Ada Lovelace",
        "--quantity",
        "10",
        "--on",
        "2024-06-01",
    )
    assert payload["sale"]["code"] == "GSA0001"
    assert payload["sale"]["total_cents"] == 60_000

    payload = call(db, capsys, "gala", "start", "GAL0001", "--on", "2024-09-04")
    assert payload["status"] == "running"
    payload = call(db, capsys, "gala", "check-in", "GSA0001", "--on", "2024-09-04")
    assert payload["sale"]["wristband_code"] == "WB-GSA0001"

    # Closing unsettled is a negative answer; paying the fee opens it.
    assert run(db, *ACTOR, "gala", "close", "GAL0001", "--on", "2024-09-07") == 1
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "gala",
        "pay-fee",
        "GAL0001",
        str(roster_id),
        "--amount",
        "900",
        "--on",
        "2024-09-07",
    )
    assert payload["locomotive"]["fee_status"] == "paid"
    payload = call(db, capsys, "gala", "close", "GAL0001", "--on", "2024-09-07")
    assert payload["status"] == "closed"
    assert payload["settlement"]["net_revenue_cents"] == 60_000
    assert payload["settlement"]["net_position_cents"] == -30_000

    payload = call(db, capsys, "gala", "list", "--status", "closed")
    assert payload["count"] == 1
    payload = call(db, capsys, "gala", "show", "GAL0001", "--on", "2024-09-07")
    assert len(payload["slots"]) == 3
    assert len(payload["shifts"]) == 6
    payload = call(db, capsys, "gala", "report", "--on", "2024-09-07")
    assert payload["galas"] == 1
    assert payload["by_status"] == {"closed": 1}

    # Unknown references are unusable input.
    assert run(db, *ACTOR, "gala", "show", "GAL9999") == 2
    capsys.readouterr()


def test_gala_cli_cancel_and_refund(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup = (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4"),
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
            "locomotive",
            "add",
            "D7017",
            "--kind",
            "diesel",
            "--wheel-arrangement",
            "B",
            "--weight-t",
            "52",
            "--max-trailing-t",
            "120",
            "--max-speed",
            "60",
            "--tractive-effort-kn",
            "70",
            "--exam-due",
            "2024-12-01",
        ),
        ("locomotive", "status", "D7017", "operational", "--on", "2024-06-01"),
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args
    capsys.readouterr()

    call(
        db,
        capsys,
        "gala",
        "add",
        "--name",
        "Diesel Weekend",
        "--starts",
        "2024-09-04",
        "--ends",
        "2024-09-05",
        "--on",
        "2024-06-01",
    )
    payload = call(
        db,
        capsys,
        "gala",
        "roster-loco",
        "GAL0001",
        "--loco",
        "D7017",
        "--on",
        "2024-06-01",
    )
    roster_id = payload["locomotive"]["roster_id"]
    call(
        db,
        capsys,
        "gala",
        "slot",
        "GAL0001",
        "--roster-id",
        str(roster_id),
        "--section",
        "S1",
        "--date",
        "2024-09-04",
        "--departs",
        "10:00",
        "--arrives",
        "10:40",
        "--direction",
        "up",
        "--on",
        "2024-06-01",
    )
    call(
        db,
        capsys,
        "gala",
        "product",
        "GAL0001",
        "--name",
        "Day rover",
        "--kind",
        "one_day",
        "--price",
        "25",
        "--capacity",
        "50",
        "--on",
        "2024-06-01",
    )
    call(db, capsys, "gala", "publish", "GAL0001", "--on", "2024-06-01")
    payload = call(
        db,
        capsys,
        "gala",
        "sell",
        "GPR0001",
        "--buyer",
        "Bob",
        "--quantity",
        "2",
        "--on",
        "2024-06-01",
    )
    assert payload["sale"]["total_cents"] == 5_000
    payload = call(
        db,
        capsys,
        "gala",
        "cancel",
        "GAL0001",
        "--reason",
        "Flooded cutting",
        "--on",
        "2024-08-20",
    )
    assert payload["status"] == "cancelled"
    assert payload["refunded_cents"] == 5_000
    payload = call(db, capsys, "gala", "settlement", "GAL0001")
    assert payload["net_revenue_cents"] == 0
    assert payload["settled"] is True
    payload = call(db, capsys, "gala", "due", "--on", "2024-08-20")
    assert payload["fees_outstanding"] == []
