import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_waste_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("person", "add", "YARD1", "Yusuf Yard"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "waste",
            "carrier-add",
            "HAZCO",
            "HazCo Environmental",
            "--licence",
            "CBDU-789012",
            "--licence-expires",
            "2025-12-31",
            "--hazardous",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "waste",
            "add",
            "OIL-ALP",
            "Waste oil tank",
            "--category",
            "oil",
            "--station",
            "ALP",
            "--container",
            "tank",
            "--capacity-kg",
            "1000",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "waste",
            "deposit",
            "OIL-ALP",
            "--kg",
            "400",
            "--by",
            "YARD1",
            "--source",
            "7802 oil change",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # Hazardous waste without a consignment note is unusable input.
    assert (
        run(
            db,
            "--actor",
            "A",
            "waste",
            "collect",
            "OIL-ALP",
            "--carrier",
            "HAZCO",
            "--destination",
            "Oil reprocessor",
            "--on",
            "2024-06-20",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "waste",
            "collect",
            "OIL-ALP",
            "--carrier",
            "HAZCO",
            "--destination",
            "Oil reprocessor",
            "--consignment",
            "HAZ-001",
            "--cost-cents",
            "22000",
            "--on",
            "2024-06-20",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "waste", "show", "OIL-ALP", "--on", "2024-06-21") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["stored_kg"] == 0
    assert payload["collections"][0]["consignment_note"] == "HAZ-001"
    assert run(db, "--json", "waste", "report", "--on", "2024-06-21") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["hazardous_collections"] == 1
    assert payload["collection_cost_cents"] == 22000
