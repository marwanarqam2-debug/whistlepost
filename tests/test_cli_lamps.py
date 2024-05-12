import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_lamp_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4"),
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
            "lamp",
            "add",
            "TAIL-01",
            "--kind",
            "tail",
            "--power",
            "oil",
            "--station",
            "ALP",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # An unserviced lamp is not fit to issue.
    assert (
        run(
            db,
            "--actor",
            "A",
            "lamp",
            "issue",
            "TAIL-01",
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
            "lamp",
            "service",
            "TAIL-01",
            "--by",
            "SIG01",
            "--result",
            "pass",
            "--fuel-level-ml",
            "800",
            "--wick-trimmed",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # Fit now, but the lamp room holds no paraffin to draw the top-up.
    assert (
        run(
            db,
            "--actor",
            "A",
            "lamp",
            "issue",
            "TAIL-01",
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
            "lamp",
            "fuel-deliver",
            "ALP",
            "--ml",
            "20000",
            "--by",
            "SIG01",
            "--cost-cents",
            "4200",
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
            "lamp",
            "issue",
            "TAIL-01",
            "--to",
            "GRD01",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--json", "lamp", "fuel", "--station", "ALP", "--on", "2026-06-06") == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["balance_ml"] == 19_750
    assert payload["low_stock"] is False
    assert run(db, "--json", "lamp", "report", "--on", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["lamps"] == 1
    assert payload["issued_out"] == 1
    assert payload["fuel_issued_ml"] == 250
    assert (
        run(
            db,
            "--actor",
            "A",
            "lamp",
            "return",
            "TAIL-01",
            "--condition",
            "empty",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "lamp", "due", "--on", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert [entry["lamp"] for entry in payload["unfit_lamps"]] == ["TAIL-01"]
