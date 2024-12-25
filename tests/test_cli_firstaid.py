import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_firstaid_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert run(db, *actor, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    assert run(db, *actor, "person", "add", "FA1", "First Aider") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "firstaid",
            "unit-add",
            "AED-ALP",
            "--kind",
            "aed",
            "--location",
            "Booking hall wall",
            "--station",
            "ALP",
            "--serial-no",
            "SN-1001",
            "--pads-expires",
            "2027-06-01",
            "--battery-expires",
            "2028-01-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is False
    assert (
        run(
            db,
            "--json",
            *actor,
            "firstaid",
            "check",
            "AED-ALP",
            "--checker",
            "Guard",
            "--result",
            "ok",
            "--on",
            "2026-04-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is True
    assert (
        run(
            db,
            "--json",
            *actor,
            "firstaid",
            "use",
            "AED-ALP",
            "--summary",
            "visitor collapse",
            "--shocks",
            "2",
            "--on",
            "2026-04-07",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "awaiting_pads"
    assert (
        run(
            db,
            "--json",
            *actor,
            "firstaid",
            "pads-replace",
            "AED-ALP",
            "--pads-expires",
            "2028-04-01",
            "--on",
            "2026-04-08",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "in_service"
    assert (
        run(
            db,
            *actor,
            "firstaid",
            "qualification",
            "FA1",
            "--qualification",
            "first_aid_at_work",
            "--completed-on",
            "2026-01-15",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "firstaid", "aiders", "--on", "2026-06-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(
            db,
            "--json",
            "firstaid",
            "report",
            "--from",
            "2026-04-01",
            "--to",
            "2026-04-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["shocks_delivered"] == 2
    assert payload["stations_without_aed"] == []
