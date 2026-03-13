"""CLI surface for station adoption."""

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


def test_adoption_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
            store, ACTOR, code="LEAD", name="Lena Lead", joined_on=date(2020, 1, 1)
        )
    code = run(
        db,
        "--json",
        *AUTH,
        "adoption",
        "group",
        "add",
        "Friends of Bexhill Road",
        "--station",
        "BEX",
        "--lead",
        "LEAD",
        "--on",
        "2026-01-01",
    )
    assert code == 0
    group = json.loads(capsys.readouterr().out)
    assert group["code"] == "ADOPT0001"

    code = run(
        db,
        "--json",
        *AUTH,
        "adoption",
        "task",
        "add",
        "ADOPT0001",
        "Spring planters",
        "--kind",
        "planters",
        "--due",
        "2026-05-01",
    )
    assert code == 0
    task = json.loads(capsys.readouterr().out)
    assert task["code"] == "ADOT0001"

    code = run(db, "--json", "adoption", "report", "--on", "2026-06-01")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["unadopted_stations"] == []
    assert len(report["overdue_tasks"]) == 1


def test_adoption_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    code = run(
        db,
        "--json",
        *AUTH,
        "adoption",
        "inspect",
        "ADOPT9999",
        "--inspector",
        "LEAD",
        "--score",
        "4",
    )
    assert code == 2
    capsys.readouterr()
