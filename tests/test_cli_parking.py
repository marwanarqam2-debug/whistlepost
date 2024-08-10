import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_parking_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert run(db, *actor, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "parking",
            "park-add",
            "ALP-P",
            "--station",
            "ALP",
            "--name",
            "Alport station car park",
            "--capacity",
            "10",
            "--daily-rate",
            "6",
            "--accessible-bays",
            "2",
            "--ev-bays",
            "1",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "--json",
            "parking",
            "enter",
            "ALP-P",
            "AB12CDE",
            "--on",
            "2024-06-06",
            "--at",
            "09:00",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "STY0001"
    assert run(db, "--json", "parking", "occupancy", "ALP-P", "--on", "2024-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    standard = [b for b in payload["bays"] if b["bay_kind"] == "standard"][0]
    assert standard["taken"] == 1
    assert (
        run(db, *actor, "parking", "leave", "STY0001", "--at", "17:00", "--paid", "6")
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "parking",
            "report",
            "--from",
            "2024-06-01",
            "--to",
            "2024-06-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["stay_revenue_cents"] == 600
