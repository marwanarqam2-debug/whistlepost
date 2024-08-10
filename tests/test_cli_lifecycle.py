"""CLI surface for lifecycle cost and overhaul funds."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_stock import add_steam
from test_store_cli import run

from whistlepost import line
from whistlepost.store import Store

AUTH = ["--actor", "A. Signalman"]


def test_lifecycle_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(
            store,
            ACTOR,
            code="ALP",
            name="Alport",
            milepost_m=0,
            has_coal=True,
            has_water=True,
        )
        add_steam(store)
    code = run(
        db,
        "--json",
        *AUTH,
        "lifecycle",
        "fund",
        "add",
        "7802",
        "--target",
        "12000.00",
        "--from",
        "2024-01-01",
        "--months",
        "12",
    )
    assert code == 0
    fund = json.loads(capsys.readouterr().out)
    assert fund["code"] == "FND0001"
    assert fund["target_cents"] == 1_200_000

    code = run(
        db,
        "--json",
        *AUTH,
        "lifecycle",
        "fund",
        "contribute",
        "FND0001",
        "--amount",
        "3000.00",
        "--on",
        "2024-04-01",
    )
    assert code == 0
    view = json.loads(capsys.readouterr().out)
    assert view["balance_cents"] == 300_000

    code = run(
        db,
        "--json",
        "lifecycle",
        "cost",
        "7802",
        "--from",
        "2024-06-01",
        "--to",
        "2024-06-30",
    )
    assert code == 0
    cost = json.loads(capsys.readouterr().out)
    assert cost["total_cents"] == 0
    assert cost["funds"][0]["code"] == "FND0001"

    code = run(
        db,
        "--json",
        "lifecycle",
        "report",
        "--from",
        "2024-06-01",
        "--to",
        "2024-06-30",
        "--on",
        "2024-10-01",
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert [f["code"] for f in report["funds_behind"]] == ["FND0001"]


def test_lifecycle_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "--json", "lifecycle", "fund", "show", "FND9999") == 2
    capsys.readouterr()
