import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_track_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill", "--milepost-km", "6.4"),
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
        ("person", "add", "PW01", "Pat Way"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "track",
            "add",
            "S1-A",
            "Alport straight",
            "--section",
            "S1",
            "--from-m",
            "0",
            "--to-m",
            "3200",
            "--rail",
            "bs95r",
            "--ballast",
            "fouled",
            "--installed",
            "1980-05-01",
            "--on",
            "2024-01-01",
        )
        == 0
    )
    capsys.readouterr()
    # A failing inspection without a note is unusable input.
    assert (
        run(
            db,
            "--actor",
            "A",
            "track",
            "inspect",
            "S1-A",
            "--by",
            "PW01",
            "--gauge-mm",
            "1455",
            "--on",
            "2024-06-03",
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
            "track",
            "inspect",
            "S1-A",
            "--by",
            "PW01",
            "--gauge-mm",
            "1455",
            "--twist-mm",
            "20",
            "--on",
            "2024-06-03",
            "--note",
            "wide and twisted",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["inspection"]["verdict"] == "fail"
    assert payload["closed"] is True
    defect = payload["open_defects"][0]["code"]
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "track",
            "plan",
            "S1-A",
            "--kind",
            "gauge_correct",
            "--description",
            "Pull the gauge in and pack the twist out",
            "--planned",
            "2024-06-10",
            "--metres",
            "400",
            "--defect",
            defect,
            "--lead",
            "PW01",
        )
        == 0
    )
    work = json.loads(capsys.readouterr().out)["work"]["code"]
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "track",
            "complete",
            work,
            "--by",
            "PW01",
            "--cost-cents",
            "800000",
            "--note",
            "Gauge corrected over 400m",
            "--on",
            "2024-06-12",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["open_defects"] == []
    assert payload["reinspection_owed"] is True
    assert run(db, "--json", "track", "restriction", "S1", "--on", "2024-06-12") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["closed"] is False
    assert run(db, "track", "due", "--on", "2024-06-12") == 0
    assert run(db, "track", "report", "--on", "2024-06-12") == 0
    assert run(db, "track", "list", "--section", "S1") == 0
    assert run(db, "track", "show", "S1-A") == 0
