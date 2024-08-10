"""CLI surface for brake tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_braketests import world
from test_store_cli import run

from whistlepost import line
from whistlepost.store import Store

AUTH = ["--actor", "A. Signalman"]


def seed(db: Path) -> None:
    with Store(db, create=True) as store:
        line.add_station(
            store, ACTOR, code="ALP", name="Alport", milepost_m=0, has_loop=True
        )
        world(store)


def test_braketest_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    seed(db)
    code = run(
        db,
        "--json",
        *AUTH,
        "braketest",
        "record",
        "7802",
        "--tester",
        "GUARD",
        "--kind",
        "full",
        "--vehicles",
        "2",
        "--created",
        "22.5",
        "--held",
        "22.0",
        "--held-minutes",
        "5",
        "--vehicle",
        "C101:120:ok:ok",
        "--vehicle",
        "C102:140:ok:ok",
        "--on",
        "2024-06-01",
    )
    assert code == 0
    view = json.loads(capsys.readouterr().out)
    assert view["code"] == "BRT0001"
    assert view["result"] == "pass"
    assert view["created_inhg"] == 22.5

    code = run(db, "--json", "braketest", "show", "BRT0001")
    assert code == 0
    shown = json.loads(capsys.readouterr().out)
    assert [v["vehicle"] for v in shown["vehicles"]] == ["C101", "C102"]

    code = run(db, "--json", "braketest", "report", "--on", "2024-06-01")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["stale_passes"] == ["D101"]
    assert report["pass_rate_percent"] == 100.0


def test_braketest_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    seed(db)
    # Vacuum is given to one decimal place, exactly.
    code = run(
        db,
        "--json",
        *AUTH,
        "braketest",
        "record",
        "7802",
        "--tester",
        "GUARD",
        "--kind",
        "continuity",
        "--vehicles",
        "2",
        "--created",
        "22.55",
        "--held",
        "22.0",
        "--held-minutes",
        "5",
    )
    assert code == 2
    capsys.readouterr()
    code = run(db, "--json", "braketest", "show", "BRT9999")
    assert code == 2
    capsys.readouterr()
