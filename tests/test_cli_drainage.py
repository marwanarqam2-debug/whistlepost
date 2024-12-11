import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_drainage_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert run(db, *actor, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    assert (
        run(db, *actor, "station", "add", "BEX", "Bexhill", "--milepost-km", "6.4") == 0
    )
    assert (
        run(
            db,
            *actor,
            "section",
            "add",
            "S1",
            "ALP",
            "BEX",
            "--length-km",
            "6.4",
            "--speed-limit",
            "40",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "drainage",
            "asset-add",
            "CUL-1",
            "--kind",
            "culvert",
            "--milepost",
            "3.2",
            "--section",
            "S1",
            "--diameter-mm",
            "900",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "CUL-1"
    assert payload["milepost_m"] == 3200
    assert (
        run(
            db,
            "--json",
            *actor,
            "drainage",
            "inspect",
            "CUL-1",
            "--inspector",
            "J. Pway",
            "--silt-percent",
            "65",
            "--condition",
            "4",
            "--on",
            "2026-04-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["risk_band"] == "urgent"
    assert payload["clearance_recommended"] is True
    assert (
        run(
            db,
            "--json",
            *actor,
            "drainage",
            "job-plan",
            "CUL-1",
            "--kind",
            "jetting",
            "--planned-on",
            "2026-04-20",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "DRJ0001"
    assert (
        run(
            db,
            "--json",
            *actor,
            "drainage",
            "job-done",
            "DRJ0001",
            "--cost",
            "450",
            "--silt-removed-percent",
            "60",
            "--on",
            "2026-04-20",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "done"
    assert (
        run(
            db,
            "--json",
            *actor,
            "drainage",
            "flood-report",
            "--severity",
            "major",
            "--water-depth-mm",
            "300",
            "--line-closed-minutes",
            "240",
            "--asset",
            "CUL-1",
            "--on",
            "2026-11-02",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "FLD0001"
    assert run(db, "--json", "drainage", "assets") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert run(db, "--json", "drainage", "due", "--on", "2026-11-03") == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["open_floods"]) == 1
    assert (
        run(
            db,
            "--json",
            "drainage",
            "report",
            "--from",
            "2026-04-01",
            "--to",
            "2026-11-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["line_closed_minutes"] == 240
    # A major flood with no closure is unusable input.
    assert (
        run(
            db,
            *actor,
            "drainage",
            "flood-report",
            "--severity",
            "major",
            "--water-depth-mm",
            "300",
            "--asset",
            "CUL-1",
        )
        == 2
    )
    capsys.readouterr()
