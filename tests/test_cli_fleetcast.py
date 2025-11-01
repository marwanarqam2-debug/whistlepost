"""CLI surface for the fleet availability forecast."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_fleetcast import seed_fleet
from test_store_cli import run

from whistlepost.store import Store

ACTOR = ["--actor", "A. Signalman"]


def test_fleetcast_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        seed_fleet(store)
    code = run(
        db,
        "--json",
        *ACTOR,
        "fleetcast",
        "create",
        "--from",
        "2026-06-01",
        "--weeks",
        "4",
        "--required-locomotives",
        "1",
        "--required-carriages",
        "2",
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "FC0001"
    assert payload["short_weeks"] == ["2026-06-15", "2026-06-22"]

    assert run(db, "--json", *ACTOR, "fleetcast", "publish", "FC0001") == 0
    capsys.readouterr()
    assert run(db, "--json", "fleetcast", "report", "--on", "2026-06-16") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["current_week"]["locomotive_shortfall"] == 1

    assert run(db, "--json", "fleetcast", "list", "--status", "published") == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["count"] == 1
    assert "lines" not in listing["forecasts"][0]


def test_fleetcast_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    code = run(
        db,
        "--json",
        *ACTOR,
        "fleetcast",
        "create",
        "--from",
        "2026-06-01",
        "--weeks",
        "4",
        "--required-locomotives",
        "0",
        "--required-carriages",
        "0",
    )
    assert code == 2
    capsys.readouterr()
    assert run(db, "--json", "fleetcast", "show", "FC9999") == 2
    capsys.readouterr()
