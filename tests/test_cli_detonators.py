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
        (
            "station",
            "add",
            "ALP",
            "Alport",
            "--milepost-km",
            "0",
            "--platforms",
            "2",
            "--loop",
        ),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4", "--loop"),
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
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args
    for code, name, role in (
        ("SM01", "Sue Master", "station_master"),
        ("SM02", "Second Master", "station_master"),
        ("SG01", "Sid Signalman", "signalman"),
        ("KP01", "Kim Keeper", "signalman"),
        ("GD01", "Gail Guard", "guard"),
        ("DR01", "Dan Driver", "driver"),
    ):
        assert run(db, *ACTOR, "person", "add", code, name) == 0
        assert (
            run(
                db,
                *ACTOR,
                "person",
                "competency",
                code,
                role,
                "--assessed",
                "2024-01-01",
                "--expires",
                "2025-06-01",
            )
            == 0
        )
    assert (
        run(
            db,
            *ACTOR,
            "signalling",
            "add",
            "ALPBOX",
            "Alport box",
            "--kind",
            "signal_box",
            "--station",
            "ALP",
            "--milepost",
            "100",
            "--levers",
            "20",
            "--on",
            "2024-01-01",
        )
        == 0
    )


def setup_store(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    payload = call(
        db,
        capsys,
        "detonator",
        "store",
        "add",
        "EXP1",
        "Alport explosives store",
        "--station",
        "ALP",
        "--location",
        "Cabinet 2, lamp room",
        "--keeper",
        "KP01",
        "--min-stock",
        "24",
        "--capacity",
        "500",
        "--at",
        "2024-09-01T09:00",
    )
    assert payload["code"] == "EXP1"
    assert payload["low_stock"] is True
    payload = call(
        db,
        capsys,
        "detonator",
        "receive",
        "EXP1",
        "--supplier",
        "Acme Pyro",
        "--supplier-batch",
        "AP-100",
        "--quantity",
        "100",
        "--manufactured",
        "2024-01-15",
        "--expires",
        "2028-01-15",
        "--unit-cost",
        "2.50",
        "--by",
        "KP01",
        "--at",
        "2024-09-01T10:00",
    )
    assert payload["code"] == "DETB0001"
    assert payload["total_cost"] == "$250.00"
    payload = call(
        db,
        capsys,
        "detonator",
        "receive",
        "EXP1",
        "--supplier",
        "Acme Pyro",
        "--supplier-batch",
        "AP-90",
        "--quantity",
        "50",
        "--manufactured",
        "2023-06-01",
        "--expires",
        "2025-06-01",
        "--unit-cost",
        "2.00",
        "--by",
        "KP01",
        "--at",
        "2024-09-01T11:00",
    )
    assert payload["code"] == "DETB0002"


def test_detonator_book_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_line(db)
    capsys.readouterr()
    setup_store(db, capsys)

    payload = call(
        db,
        capsys,
        "detonator",
        "store",
        "show",
        "EXP1",
        "--at",
        "2024-09-01T12:00",
    )
    assert payload["on_shelf"] == 150
    assert payload["usable_stock"] == 150
    assert payload["low_stock"] is False

    # FEFO: the later-expiry batch cannot jump the queue (exit 1).
    assert (
        run(
            db,
            *ACTOR,
            "detonator",
            "issue",
            "DETB0001",
            "--store",
            "EXP1",
            "--quantity",
            "10",
            "--signal-box",
            "ALPBOX",
            "--custodian",
            "SG01",
            "--by",
            "KP01",
            "--at",
            "2024-09-02T09:00",
        )
        == 1
    )
    capsys.readouterr()
    # No actor is unusable input (exit 2).
    assert (
        run(
            db,
            "detonator",
            "issue",
            "DETB0002",
            "--store",
            "EXP1",
            "--quantity",
            "10",
            "--signal-box",
            "ALPBOX",
            "--custodian",
            "SG01",
            "--by",
            "KP01",
            "--at",
            "2024-09-02T09:00",
        )
        == 2
    )
    capsys.readouterr()

    payload = call(
        db,
        capsys,
        "detonator",
        "issue",
        "DETB0002",
        "--store",
        "EXP1",
        "--quantity",
        "20",
        "--signal-box",
        "ALPBOX",
        "--custodian",
        "SG01",
        "--by",
        "KP01",
        "--at",
        "2024-09-02T09:00",
    )
    assert payload["code"] == "DETI0001"
    assert payload["holder"] == "ALPBOX"
    assert payload["outstanding"] == 20
    assert payload["due_back_on"] == "2024-12-01"

    # Fog on 3 September, then a pair placed at Alport.
    payload = call(
        db,
        capsys,
        "weather",
        "observe",
        "--condition",
        "fog",
        "--date",
        "2024-09-03",
        "--time",
        "06:00",
        "--station",
        "ALP",
        "--visibility",
        "120",
    )
    observation = payload["observation"]["code"]
    payload = call(
        db,
        capsys,
        "detonator",
        "place",
        "DETI0001",
        "--quantity",
        "2",
        "--purpose",
        "fog_working",
        "--station",
        "ALP",
        "--weather",
        observation,
        "--by",
        "SG01",
        "--at",
        "2024-09-03T07:00",
    )
    assert payload["code"] == "DETU0001"
    assert payload["visibility_m"] == 120

    payload = call(
        db,
        capsys,
        "detonator",
        "explode",
        "DETU0001",
        "--quantity",
        "1",
        "--by",
        "SG01",
        "--at",
        "2024-09-03T08:00",
    )
    assert payload["status"] == "partially_exploded"
    payload = call(
        db,
        capsys,
        "detonator",
        "misfire",
        "DETU0001",
        "--by",
        "SG01",
        "--at",
        "2024-09-03T09:00",
    )
    assert payload["status"] == "misfired"
    assert payload["incident"] == "INC0001"
    assert payload["misfire_safe_after"] == "2024-09-03T09:30"

    # Inside the half hour, recovery is a negative answer.
    assert (
        run(
            db,
            *ACTOR,
            "detonator",
            "recover-misfire",
            "DETU0001",
            "--by",
            "SG01",
            "--at",
            "2024-09-03T09:15",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "detonator",
        "recover-misfire",
        "DETU0001",
        "--by",
        "SG01",
        "--at",
        "2024-09-03T09:31",
    )
    assert payload["quarantine"] == "DETQ0001"
    assert payload["status"] == "closed"

    # Returns: sound stock to the shelf, damaged to quarantine.
    payload = call(
        db,
        capsys,
        "detonator",
        "return",
        "DETI0001",
        "--quantity",
        "10",
        "--by",
        "KP01",
        "--at",
        "2024-09-03T12:00",
    )
    assert payload["outstanding"] == 8
    payload = call(
        db,
        capsys,
        "detonator",
        "return",
        "DETI0001",
        "--quantity",
        "3",
        "--condition",
        "damaged",
        "--by",
        "KP01",
        "--at",
        "2024-09-03T12:30",
    )
    assert payload["quarantine"] == "DETQ0002"
    payload = call(
        db,
        capsys,
        "detonator",
        "lost",
        "DETI0001",
        "--quantity",
        "1",
        "--reason",
        "tin tipped",
        "--by",
        "SG01",
        "--at",
        "2024-09-03T13:00",
    )
    assert payload["incident"] == "INC0002"
    assert payload["outstanding"] == 4

    payload = call(
        db,
        capsys,
        "detonator",
        "batch",
        "DETB0002",
        "--at",
        "2024-09-03T14:00",
    )
    assert payload["in_store"] == 40
    assert payload["issued"] == 4
    assert payload["quarantined"] == 4
    assert payload["consumed"] == 1
    assert payload["lost"] == 1
    assert payload["unaccounted"] == 0
    assert payload["movements"]

    # The misfire lot leaves only by witnessed disposal.
    assert (
        run(
            db,
            *ACTOR,
            "detonator",
            "release",
            "DETQ0001",
            "--reason",
            "looks fine",
            "--by",
            "KP01",
            "--at",
            "2024-09-04T09:00",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "detonator",
        "plan-disposal",
        "DETQ0001",
        "--quantity",
        "1",
        "--method",
        "contractor_detonation",
        "--authorised-by",
        "SM01",
        "--witness",
        "GD01",
        "--planned-for",
        "2024-09-10",
        "--at",
        "2024-09-04T09:00",
    )
    assert payload["code"] == "DETD0001"
    payload = call(
        db,
        capsys,
        "detonator",
        "complete-disposal",
        "DETD0001",
        "--certificate",
        "CERT-9",
        "--by",
        "SM01",
        "--at",
        "2024-09-10T09:00",
    )
    assert payload["status"] == "completed"

    payload = call(
        db,
        capsys,
        "detonator",
        "quarantines",
        "--open",
        "--at",
        "2024-09-10T10:00",
    )
    assert payload["count"] == 1
    assert payload["detonator_quarantines"][0]["code"] == "DETQ0002"

    payload = call(
        db,
        capsys,
        "detonator",
        "movements",
        "--batch",
        "DETB0002",
        "--kind",
        "exploded",
    )
    assert payload["count"] == 1
    assert payload["detonator_movements"][0]["consumed_delta"] == 1

    payload = call(db, capsys, "detonator", "report", "--at", "2024-09-10T11:00")
    assert payload["received"] == 150
    assert payload["accounted"] == 150
    assert payload["unaccounted"] == 0
    assert payload["disposed"] == 1
    assert payload["misfires"] == 1

    # Human rendering works too, and unknown codes are exit 2.
    assert run(db, *ACTOR, "detonator", "store", "list") == 0
    assert "EXP1" in capsys.readouterr().out
    assert run(db, "--json", "detonator", "batch", "DETB9999") == 2
    capsys.readouterr()


def test_inspection_stocktake_and_low_stock_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_line(db)
    capsys.readouterr()
    setup_store(db, capsys)

    # A failed inspection blocks issues until a pass.
    payload = call(
        db,
        capsys,
        "detonator",
        "inspect",
        "EXP1",
        "--by",
        "SM01",
        "--signage-fail",
        "--findings",
        "sign faded",
        "--at",
        "2024-09-05T09:00",
    )
    assert payload["result"] == "fail"
    assert (
        run(
            db,
            *ACTOR,
            "detonator",
            "issue",
            "DETB0002",
            "--store",
            "EXP1",
            "--quantity",
            "5",
            "--person",
            "GD01",
            "--by",
            "KP01",
            "--at",
            "2024-09-05T10:00",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "detonator",
        "compliance",
        "EXP1",
        "--at",
        "2024-09-05T10:00",
    )
    assert payload["compliant"] is False
    payload = call(
        db,
        capsys,
        "detonator",
        "inspect",
        "EXP1",
        "--by",
        "SM01",
        "--at",
        "2024-09-06T09:00",
    )
    assert payload["result"] == "pass"

    # A short count freezes the store; resolution unfreezes it.
    payload = call(
        db,
        capsys,
        "detonator",
        "stocktake",
        "EXP1",
        "--by",
        "SM01",
        "--second-checker",
        "GD01",
        "--count",
        "DETB0001=98",
        "--count",
        "DETB0002=50",
        "--at",
        "2024-09-07T09:00",
    )
    assert payload["result"] == "discrepancy"
    assert payload["discrepancy"] == -2
    stocktake = payload["code"]
    assert (
        run(
            db,
            *ACTOR,
            "detonator",
            "issue",
            "DETB0002",
            "--store",
            "EXP1",
            "--quantity",
            "5",
            "--person",
            "GD01",
            "--by",
            "KP01",
            "--at",
            "2024-09-07T10:00",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "detonator",
        "resolve-stocktake",
        stocktake,
        "--resolution",
        "two crushed, written off",
        "--by",
        "SM02",
        "--at",
        "2024-09-07T11:00",
    )
    assert payload["status"] == "resolved"
    payload = call(
        db,
        capsys,
        "detonator",
        "issue",
        "DETB0002",
        "--store",
        "EXP1",
        "--quantity",
        "5",
        "--person",
        "GD01",
        "--by",
        "KP01",
        "--at",
        "2024-09-07T12:00",
    )
    assert payload["outstanding"] == 5

    # Minimum stock and the low-stock answer.
    payload = call(
        db,
        capsys,
        "detonator",
        "store",
        "minimum",
        "EXP1",
        "--min-stock",
        "200",
        "--by",
        "KP01",
        "--at",
        "2024-09-08T09:00",
    )
    assert payload["low_stock"] is True
    payload = call(db, capsys, "detonator", "low-stock", "--at", "2024-09-08T10:00")
    assert payload["count"] == 1
    assert payload["low_stock"][0]["shortfall"] == 57

    payload = call(db, capsys, "detonator", "due", "--at", "2024-09-08T10:00")
    assert payload["low_stock"][0]["store"] == "EXP1"
    payload = call(
        db,
        capsys,
        "detonator",
        "batches",
        "--store",
        "EXP1",
        "--at",
        "2024-09-08T10:00",
    )
    assert payload["count"] == 2
    payload = call(
        db,
        capsys,
        "detonator",
        "issues",
        "--open",
        "--at",
        "2024-09-08T10:00",
    )
    assert payload["count"] == 1
    payload = call(
        db,
        capsys,
        "detonator",
        "inspections",
        "--store",
        "EXP1",
        "--at",
        "2024-09-08T10:00",
    )
    assert payload["count"] == 3

    # A malformed count is unusable input.
    assert (
        run(
            db,
            *ACTOR,
            "detonator",
            "stocktake",
            "EXP1",
            "--by",
            "SM01",
            "--second-checker",
            "GD01",
            "--count",
            "DETB0001",
            "--at",
            "2024-09-09T09:00",
        )
        == 2
    )
    capsys.readouterr()
