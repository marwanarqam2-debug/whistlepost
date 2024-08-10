"""End-to-end CLI: report a SPAD, investigate, notify, close."""

import json
from pathlib import Path

import pytest
from test_store_cli import run


def actor(db: Path, *args: str) -> int:
    return run(db, "--actor", "A. Signalman", *args)


def test_incident_via_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    assert actor(db, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    assert (
        actor(
            db,
            "incident",
            "report",
            "--kind",
            "spad",
            "--severity",
            "major",
            "--date",
            "2024-06-06",
            "--time",
            "10:05",
            "--title",
            "Passed home signal at danger",
            "--station",
            "ALP",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    assert run(db, "incident", "list", "--awaiting-notification") == 0
    assert actor(db, "incident", "notify", "INC0001", "--on", "2024-06-06") == 0
    assert actor(db, "incident", "status", "INC0001", "investigating") == 0
    capsys.readouterr()
    assert (
        actor(
            db,
            "--json",
            "incident",
            "action",
            "INC0001",
            "Refresher training",
            "--due",
            "2024-07-01",
        )
        == 0
    )
    action = json.loads(capsys.readouterr().out)["action"]
    assert run(db, "incident", "actions", "--overdue", "--on", "2024-07-02") == 0
    assert (
        actor(
            db,
            "incident",
            "action-done",
            str(action["id"]),
            "--completion",
            "Done",
            "--on",
            "2024-06-20",
        )
        == 0
    )
    assert (
        actor(
            db,
            "incident",
            "close",
            "INC0001",
            "--root-cause",
            "Distraction",
            "--on",
            "2024-06-21",
        )
        == 0
    )
    assert run(db, "incident", "show", "INC0001") == 0
    assert (
        run(
            db,
            "incident",
            "summary",
            "--from",
            "2024-06-01",
            "--to",
            "2024-06-30",
            "--on",
            "2024-06-30",
        )
        == 0
    )
    # Person + defect paths need people/stock; exercise the error exit.
    assert actor(db, "incident", "defect", "INC0001") == 1  # closed
