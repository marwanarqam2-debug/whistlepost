"""CLI surface for boiler water treatment."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_waterchem import world

from whistlepost import line
from whistlepost.store import Store

AUTH = ["--actor", "A. Signalman"]


def seed(db: Path) -> None:
    with Store(db, create=True) as store:
        line.add_station(
            store, ACTOR, code="ALP", name="Alport", milepost_m=0, has_loop=True
        )
        world(store)


def test_waterchem_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    seed(db)
    code = run(
        db,
        "--json",
        *AUTH,
        "waterchem",
        "sample",
        "7802",
        "--by",
        "FIT",
        "--ph",
        "9.5",
        "--alkalinity",
        "2200",
        "--hardness",
        "4",
        "--tds",
        "1800",
        "--on",
        "2024-06-01",
    )
    assert code == 0
    view = json.loads(capsys.readouterr().out)
    assert view["in_spec"] is False
    assert view["open_action"] == "WQA0001"

    code = run(
        db,
        "--json",
        *AUTH,
        "waterchem",
        "treat",
        "WQA0001",
        "--kind",
        "dose",
        "--by",
        "FIT",
        "--quantity-ml",
        "500",
        "--on",
        "2024-06-01",
    )
    assert code == 0
    action = json.loads(capsys.readouterr().out)
    assert action["status"] == "open"

    code = run(db, "--json", "waterchem", "report", "--on", "2024-06-01")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert len(report["open_actions"]) == 1


def test_waterchem_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    seed(db)
    code = run(
        db,
        "--json",
        *AUTH,
        "waterchem",
        "sample",
        "7802",
        "--by",
        "FIT",
        "--ph",
        "10.85",
        "--alkalinity",
        "2200",
        "--hardness",
        "4",
        "--tds",
        "1800",
    )
    assert code == 2
    capsys.readouterr()
