import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_radio_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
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
        ("person", "add", "SIG01", "Sue Signalman"),
        ("person", "add", "GRD01", "Gus Guard"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "radio",
            "add",
            "HAND-01",
            "--kind",
            "handset",
            "--station",
            "ALP",
            "--channel",
            "1",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # An unchecked handset is not fit to issue.
    assert (
        run(
            db,
            "--actor",
            "A",
            "radio",
            "issue",
            "HAND-01",
            "--to",
            "GRD01",
            "--on",
            "2026-06-06",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "radio",
            "check",
            "HAND-01",
            "--by",
            "SIG01",
            "--result",
            "pass",
            "--signal-bars",
            "4",
            "--battery-percent",
            "90",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "radio",
            "issue",
            "HAND-01",
            "--to",
            "GRD01",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "radio",
            "coverage",
            "S1",
            "--by",
            "SIG01",
            "--signal-bars",
            "1",
            "--set",
            "HAND-01",
            "--note",
            "dies in the cutting",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "radio", "coverage-report", "--on", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dead_spots"] == ["S1"]
    assert run(db, "--json", "radio", "report", "--on", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["sets"] == 1
    assert payload["issued_out"] == 1
