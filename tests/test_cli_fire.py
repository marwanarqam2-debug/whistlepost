import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_fire_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("person", "add", "FS01", "Fran Safety"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "fire",
            "add",
            "EXT-ALP-1",
            "--kind",
            "extinguisher_foam",
            "--station",
            "ALP",
            "--location",
            "booking hall",
            "--capacity",
            "9l",
            "--on",
            "2024-01-01",
        )
        == 0
    )
    capsys.readouterr()
    for kind in ("routine", "service"):
        assert (
            run(
                db,
                "--actor",
                "A",
                "fire",
                "check",
                "EXT-ALP-1",
                "--kind",
                kind,
                "--result",
                "pass",
                "--by",
                "FS01",
                "--on",
                "2024-06-01",
            )
            == 0
        )
    capsys.readouterr()
    # A failed drill without a follow-up note is unusable input.
    assert (
        run(
            db,
            "--actor",
            "A",
            "fire",
            "drill",
            "ALP",
            "--scenario",
            "station_building",
            "--by",
            "FS01",
            "--present",
            "10",
            "--evacuated",
            "9",
            "--minutes",
            "3",
            "--on",
            "2024-06-06",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "fire",
            "drill",
            "ALP",
            "--scenario",
            "station_building",
            "--by",
            "FS01",
            "--present",
            "42",
            "--evacuated",
            "42",
            "--minutes",
            "4",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["drill"]["verdict"] == "pass"
    assert payload["ready"] is True
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "fire",
            "discharge",
            "EXT-ALP-1",
            "--reason",
            "training",
            "--by",
            "FS01",
            "--note",
            "new volunteer practice",
            "--on",
            "2024-06-07",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "discharged"
    assert run(db, "fire", "due", "--on", "2024-06-07") == 0
    assert run(db, "fire", "report", "--on", "2024-06-07") == 0
    assert run(db, "fire", "list", "--station", "ALP") == 0
    assert run(db, "fire", "readiness", "ALP", "--on", "2024-06-07") == 0
