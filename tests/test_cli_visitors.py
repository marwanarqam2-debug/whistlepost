import json
from pathlib import Path

import pytest
from test_store_cli import run

ACTOR = ["--actor", "A. Signalman"]


def call(db: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    assert run(db, "--json", *ACTOR, *args) == 0, args
    return json.loads(capsys.readouterr().out)


def test_visitor_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
        ("person", "add", "SE01", "Sue Examiner"),
        (
            "person",
            "competency",
            "SE01",
            "structures_examiner",
            "--assessed",
            "2024-01-01",
            "--expires",
            "2025-06-01",
        ),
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
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args
    capsys.readouterr()

    add_args = (
        "visitor",
        "add",
        "--owner",
        "Northmoor Railway",
        "--number",
        "7820",
        "--name",
        "Dinmore Manor",
        "--class",
        "Manor",
        "--kind",
        "steam",
        "--wheel",
        "4-6-0",
        "--weight",
        "64.5",
        "--axles",
        "5",
        "--length",
        "17",
        "--max-speed",
        "80",
        "--boiler-expires",
        "2025-03-01",
        "--exam-due",
        "2024-12-01",
        "--arrival",
        "2024-09-04",
        "--departure",
        "2024-09-13",
        "--transport",
        "low_loader",
        "--daily-fee",
        "1200",
        "--planned-days",
        "6",
        "--min-days",
        "1",
        "--on",
        "2024-06-01",
    )
    # Mutations need an actor.
    assert run(db, *add_args) == 2
    capsys.readouterr()
    payload = call(db, capsys, *add_args)
    assert payload["code"] == "VIS0001"
    assert payload["axle_load_kg"] == 12_900
    assert payload["invoice"]["deposit_cents"] == 180_000
    assert payload["status"] == "agreed"

    # No cover yet: arrival is a negative answer.
    assert run(db, *ACTOR, "visitor", "arrive", "VIS0001", "--on", "2024-09-04") == 1
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "visitor",
        "insurance",
        "VIS0001",
        "--insurer",
        "Heritage Mutual",
        "--policy",
        "HM-7820",
        "--cover",
        "2500000",
        "--starts",
        "2024-09-01",
        "--expires",
        "2024-09-13",
        "--on",
        "2024-06-01",
    )
    assert payload["insurance_spans_visit"] is True
    payload = call(
        db,
        capsys,
        "visitor",
        "pay",
        "VIS0001",
        "--amount",
        "1800",
        "--on",
        "2024-06-01",
    )
    assert payload["invoice"]["paid_cents"] == 180_000
    payload = call(
        db,
        capsys,
        "visitor",
        "movement",
        "VIS0001",
        "--direction",
        "inbound",
        "--mode",
        "low_loader",
        "--date",
        "2024-09-03",
        "--carrier",
        "Heavy Haul Ltd",
        "--capacity",
        "80",
        "--cost",
        "2500",
        "--on",
        "2024-06-01",
    )
    assert payload["movement"]["status"] == "booked"
    payload = call(db, capsys, "visitor", "arrive", "VIS0001", "--on", "2024-09-04")
    assert payload["status"] == "on_site"

    payload = call(
        db,
        capsys,
        "visitor",
        "assess",
        "VIS0001",
        "S1",
        "--axle-limit",
        "13",
        "--gauging",
        "passed",
        "--by",
        "SE01",
        "--date",
        "2024-09-04",
        "--on",
        "2024-09-04",
    )
    assert payload["clearance"]["permitted"] is True
    assert payload["clearance"]["permitted_speed_kmh"] == 40
    payload = call(
        db,
        capsys,
        "visitor",
        "gauging",
        "VIS0001",
        "--result",
        "passed",
        "--by",
        "FT01",
        "--date",
        "2024-09-04",
        "--on",
        "2024-09-04",
    )
    assert payload["gauging_result"] == "passed"
    payload = call(
        db,
        capsys,
        "visitor",
        "pilot",
        "VIS0001",
        "--pilot",
        "DR01",
        "--role",
        "driver",
        "--on",
        "2024-09-04",
    )
    assert payload["pilot"] == "DR01"
    payload = call(
        db,
        capsys,
        "visitor",
        "run-day",
        "VIS0001",
        "--date",
        "2024-09-05",
        "--coal-kg",
        "800",
        "--water-litres",
        "4500",
    )
    assert payload["running_day"]["day_total_cents"] == 161_350

    payload = call(
        db,
        capsys,
        "visitor",
        "damage",
        "VIS0001",
        "--date",
        "2024-09-05",
        "--description",
        "Scuffed buffer",
        "--liability",
        "railway",
        "--estimate",
        "100",
    )
    assert payload["code"] == "VDAM0001"
    payload = call(
        db,
        capsys,
        "visitor",
        "notify-damage",
        "VDAM0001",
        "--date",
        "2024-09-06",
    )
    assert payload["status"] == "notified"
    payload = call(
        db,
        capsys,
        "visitor",
        "resolve-damage",
        "VDAM0001",
        "--actual",
        "90",
        "--date",
        "2024-09-07",
    )
    assert payload["railway_share_cents"] == 9000

    payload = call(
        db,
        capsys,
        "visitor",
        "movement",
        "VIS0001",
        "--direction",
        "outbound",
        "--mode",
        "low_loader",
        "--date",
        "2024-09-13",
        "--carrier",
        "Heavy Haul Ltd",
        "--capacity",
        "80",
        "--cost",
        "2400",
        "--on",
        "2024-09-10",
    )
    assert payload["movement"]["direction"] == "outbound"
    payload = call(db, capsys, "visitor", "depart", "VIS0001", "--on", "2024-09-13")
    assert payload["status"] == "departed"
    payload = call(db, capsys, "visitor", "invoice", "VIS0001", "--on", "2024-09-13")
    assert payload["total_cents"] == 660_350
    assert payload["balance_cents"] == 480_350
    payload = call(
        db,
        capsys,
        "visitor",
        "pay",
        "VIS0001",
        "--amount",
        "4803.50",
        "--method",
        "card",
        "--on",
        "2024-09-14",
    )
    assert payload["balance_cents"] == 0
    payload = call(db, capsys, "visitor", "settle", "VIS0001", "--on", "2024-09-15")
    assert payload["status"] == "settled"

    assert run(db, "--json", "visitor", "list", "--on", "2024-09-15") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert run(db, "--json", "visitor", "show", "VIS0001", "--on", "2024-09-15") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["running_day_rows"][0]["coal_kg"] == 800
    assert payload["damage_rows"][0]["status"] == "resolved"
    assert len(payload["payments"]) == 2
    assert run(db, "--json", "visitor", "report", "--on", "2024-09-15") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["by_status"] == {"settled": 1}
    assert payload["fees_due_cents"] == 0
    assert run(db, "--json", "visitor", "due", "--on", "2024-09-15") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["unnotified_damage"] == []
