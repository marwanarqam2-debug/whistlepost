import json
from pathlib import Path

import pytest
from test_store_cli import run


def _setup(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("person", "add", "CON01", "Cora Conservator"),
        (
            "archives",
            "location-add",
            "STORE1",
            "Archive store",
            "--building",
            "Goods shed",
            "--room",
            "Bay 2",
            "--station",
            "ALP",
            "--env-class",
            "controlled",
            "--capacity",
            "10",
            "--on",
            "2026-06-01",
        ),
        (
            "archives",
            "item-add",
            "Working timetable 1962",
            "--category",
            "document",
            "--location",
            "STORE1",
            "--condition",
            "fair",
            "--valuation",
            "100.00",
            "--provenance",
            "found in the booking office",
            "--on",
            "2026-06-01",
        ),
        (
            "archives",
            "item-add",
            "Torn poster",
            "--category",
            "artwork",
            "--location",
            "STORE1",
            "--condition",
            "poor",
            "--valuation",
            "400.00",
            "--donor-name",
            "E. Hart",
            "--on",
            "2026-06-01",
        ),
        ("archives", "item-status", "ARC0001", "catalogued", "--on", "2026-06-01"),
        ("archives", "item-status", "ARC0002", "catalogued", "--on", "2026-06-01"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()


def test_archives_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    assert run(db, "--json", "archives", "item-show", "ARC0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["insurance_cents"] == 12_500
    assert payload["status"] == "catalogued"
    # An excursion reading is flagged against the controlled targets.
    assert (
        run(
            db,
            "--actor",
            "A",
            "archives",
            "reading-add",
            "STORE1",
            "--temperature",
            "24.5",
            "--humidity",
            "70",
            "--taken-on",
            "2026-06-02",
            "--on",
            "2026-06-02",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "archives", "reading-list", "--excursions-only") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["readings"][0]["excursion"] is True
    # Loan: cover must meet the derived insurance before agreement.
    for args in (
        (
            "archives",
            "loan-add",
            "County Museum",
            "--starts-on",
            "2026-07-01",
            "--ends-on",
            "2026-09-30",
            "--cover",
            "100.00",
            "--purpose",
            "Steam exhibition",
            "--on",
            "2026-06-01",
        ),
        (
            "archives",
            "loan-line-add",
            "ARL0001",
            "--item",
            "ARC0001",
            "--on",
            "2026-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "archives",
            "loan-agree",
            "ARL0001",
            "--on",
            "2026-06-01",
        )
        == 1
    )
    capsys.readouterr()
    for args in (
        (
            "archives",
            "loan-cover",
            "ARL0001",
            "--cover",
            "125.00",
            "--on",
            "2026-06-01",
        ),
        ("archives", "loan-agree", "ARL0001", "--on", "2026-06-01"),
        (
            "archives",
            "loan-check-out",
            "ARL0001",
            "--item",
            "ARC0001",
            "--condition",
            "fair",
            "--on",
            "2026-06-25",
        ),
        ("archives", "loan-dispatch", "ARL0001", "--on", "2026-06-25"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    assert (
        run(db, "--json", "archives", "loan-show", "ARL0001", "--on", "2026-10-05") == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["overdue"] is True
    assert payload["days_overdue"] == 5
    assert payload["required_insurance_cents"] == 12_500
    # Damaged return quarantines the item and plans a follow-up.
    assert (
        run(
            db,
            "--actor",
            "A",
            "archives",
            "loan-return",
            "ARL0001",
            "--item",
            "ARC0001",
            "--condition",
            "poor",
            "--damaged",
            "--damage-notes",
            "torn corner",
            "--on",
            "2026-10-06",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "archives", "item-show", "ARC0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "withdrawn"
    assert payload["active_treatment"] == "ACN0001"
    for args in (
        (
            "archives",
            "treatment-assign",
            "ACN0001",
            "--conservator",
            "CON01",
            "--on",
            "2026-10-07",
        ),
        ("archives", "treatment-start", "ACN0001", "--on", "2026-10-07"),
        (
            "archives",
            "treatment-cost",
            "ACN0001",
            "--kind",
            "labour",
            "--amount",
            "50.00",
            "--on",
            "2026-10-08",
        ),
        (
            "archives",
            "treatment-complete",
            "ACN0001",
            "--condition-after",
            "good",
            "--on",
            "2026-10-20",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    # Digitise the repaired timetable; rights cleared makes it publishable.
    for args in (
        (
            "archives",
            "digitise-plan",
            "ARC0001",
            "--format",
            "tiff",
            "--planned-on",
            "2026-11-01",
            "--resolution-dpi",
            "600",
            "--on",
            "2026-10-21",
        ),
        ("archives", "digitise-start", "ADG0001", "--on", "2026-11-01"),
        (
            "archives",
            "digitise-complete",
            "ADG0001",
            "--checksum",
            "a" * 64,
            "--rights",
            "cleared",
            "--on",
            "2026-11-02",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    # Deaccession needs a second person to approve.
    assert (
        run(
            db,
            "--actor",
            "Pat",
            "archives",
            "deaccession-propose",
            "ARC0002",
            "--reason",
            "duplicate print",
            "--method",
            "transfer",
            "--on",
            "2026-11-03",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "Pat",
            "archives",
            "deaccession-approve",
            "ADE0001",
            "--on",
            "2026-11-03",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "Ann",
            "archives",
            "deaccession-approve",
            "ADE0001",
            "--on",
            "2026-11-03",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "archives", "report", "--on", "2026-11-03") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["by_status"] == {"catalogued": 1, "deaccessioned": 1}
    assert payload["digitisation_coverage_percent"] == 100.0
    assert payload["conservation_spend_cents"] == 5_000
    assert payload["total_valuation_cents"] == 10_000
    assert run(db, "--json", "archives", "location-list") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["locations"][0]["occupancy"] == 1
    assert run(db, "--json", "archives", "due", "--on", "2026-11-03") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["overdue_loans"] == []


def test_archives_cli_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    # Unknown references and bad money are unusable input.
    assert run(db, "archives", "item-show", "ARC9999") == 2
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "archives",
            "item-add",
            "Bad",
            "--category",
            "document",
            "--location",
            "STORE1",
            "--valuation",
            "1.005",
            "--on",
            "2026-06-01",
        )
        == 2
    )
    capsys.readouterr()
    # A poor item cannot go on display or out on loan: negative answers.
    assert (
        run(
            db,
            "--actor",
            "A",
            "archives",
            "item-status",
            "ARC0002",
            "on_display",
            "--on",
            "2026-06-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "archives",
            "loan-add",
            "County Museum",
            "--starts-on",
            "2026-07-01",
            "--ends-on",
            "2026-09-30",
            "--cover",
            "999.00",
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
            "archives",
            "loan-line-add",
            "ARL0001",
            "--item",
            "ARC0002",
            "--on",
            "2026-06-01",
        )
        == 1
    )
    capsys.readouterr()
    # Cancelling the empty draft loan works; repeating it does not.
    assert (
        run(
            db,
            "--actor",
            "A",
            "archives",
            "loan-cancel",
            "ARL0001",
            "--reason",
            "exhibition off",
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
            "archives",
            "loan-cancel",
            "ARL0001",
            "--reason",
            "again",
            "--on",
            "2026-06-01",
        )
        == 1
    )
    capsys.readouterr()
    assert run(db, "--json", "archives", "item-list", "--status", "catalogued") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 2
    assert run(db, "--json", "archives", "treatment-list") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 0
