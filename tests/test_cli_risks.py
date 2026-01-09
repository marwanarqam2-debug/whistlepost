"""CLI surface for the risk register."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run

from whistlepost import crew, line
from whistlepost.store import Store

AUTH = ["--actor", "A. Signalman"]


def test_risks_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(
            store,
            ACTOR,
            code="BEX",
            name="Bexhill Road",
            milepost_m=6400,
            has_loop=True,
        )
        crew.add_person(
            store, ACTOR, code="OWN", name="Olive Owner", joined_on=date(2020, 1, 1)
        )
    code = run(
        db,
        "--json",
        *AUTH,
        "risks",
        "add",
        "Trespassers at the crossing",
        "--category",
        "trespass",
        "--likelihood",
        "4",
        "--severity",
        "5",
        "--owner",
        "OWN",
        "--review-due",
        "2026-12-01",
        "--station",
        "BEX",
    )
    assert code == 0
    hazard = json.loads(capsys.readouterr().out)
    assert hazard["code"] == "RSK0001"
    assert hazard["residual_band"] == "extreme"

    code = run(
        db,
        "--json",
        *AUTH,
        "risks",
        "control",
        "RSK0001",
        "--kind",
        "engineering",
        "--description",
        "Fencing and gates",
        "--on",
        "2026-06-01",
    )
    assert code == 0
    capsys.readouterr()

    code = run(db, "--json", "risks", "report", "--on", "2026-06-01")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["bands"] == {"extreme": 1}


def test_risks_cli_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "--json", "risks", "show", "RSK9999") == 2
    capsys.readouterr()
