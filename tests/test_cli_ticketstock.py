"""CLI surface for Edmondson ticket stock."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_ticketstock import world

from whistlepost import line
from whistlepost.store import Store

AUTH = ["--actor", "A. Signalman"]


def seed(db: Path) -> None:
    with Store(db, create=True) as store:
        line.add_station(
            store, ACTOR, code="ALP", name="Alport", milepost_m=0, has_loop=True
        )
        world(store)


def test_ticketstock_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    seed(db)
    code = run(
        db,
        "--json",
        *AUTH,
        "ticketstock",
        "book",
        "add",
        "--station",
        "ALP",
        "--kind",
        "adult",
        "--serial-from",
        "1001",
        "--serial-to",
        "2000",
        "--face",
        "12.50",
        "--on",
        "2024-06-01",
    )
    assert code == 0
    book = json.loads(capsys.readouterr().out)
    assert book["code"] == "TSB0001"
    assert book["face_cents"] == 1250
    assert book["remaining"] == 1000

    code = run(
        db,
        "--json",
        *AUTH,
        "ticketstock",
        "issue",
        "TSB0001",
        "--quantity",
        "100",
        "--by",
        "BOOK",
        "--on",
        "2024-06-01",
    )
    assert code == 0
    issued = json.loads(capsys.readouterr().out)
    assert issued["next_serial"] == 1101

    code = run(
        db,
        "--json",
        *AUTH,
        "ticketstock",
        "count",
        "TSB0001",
        "--counted",
        "898",
        "--by",
        "MGR",
        "--on",
        "2024-06-01",
    )
    assert code == 0
    count = json.loads(capsys.readouterr().out)
    assert count["status"] == "discrepancy"
    assert count["variance"] == -2

    code = run(db, "--json", "ticketstock", "report")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["unresolved_discrepancies"] == [
        {"book": "TSB0001", "count": count["code"]}
    ]


def test_ticketstock_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    seed(db)
    code = run(db, "--json", "ticketstock", "book", "show", "TSB9999")
    assert code == 2
    capsys.readouterr()
