"""CLI surface for load factor reporting."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_tickets import book, setup_train

from whistlepost import line, tickets
from whistlepost.store import Store


def seed(db: Path) -> None:
    with Store(db, create=True) as store:
        line.add_station(
            store,
            ACTOR,
            code="ALP",
            name="Alport",
            milepost_m=0,
            platforms=2,
            has_loop=True,
            has_water=True,
            has_coal=True,
            opened_year=1874,
        )
        line.add_station(
            store,
            ACTOR,
            code="BEX",
            name="Bexhill Road",
            milepost_m=6400,
            has_loop=True,
            has_water=True,
        )
        line.add_station(store, ACTOR, code="CIN", name="Cinderford", milepost_m=11800)
        line.add_section(
            store,
            ACTOR,
            code="S1",
            from_station="ALP",
            to_station="BEX",
            length_m=6400,
            gradient_denominator=75,
            speed_limit_kmh=40,
        )
        line.add_section(
            store,
            ACTOR,
            code="S2",
            from_station="BEX",
            to_station="CIN",
            length_m=5500,
            gradient_denominator=50,
            speed_limit_kmh=25,
        )
        setup_train(store)
        booking = book(store, party=64)
        tickets.set_booking_status(store, ACTOR, booking["reference"], "paid")


def test_loadfactor_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    seed(db)
    code = run(
        db,
        "--json",
        "loadfactor",
        "report",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-30",
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["load_percent"] == 50.0
    assert report["passengers"] == 64

    code = run(
        db,
        "--json",
        "loadfactor",
        "fullest",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-30",
    )
    assert code == 0
    fullest = json.loads(capsys.readouterr().out)
    assert fullest["fullest"][0]["service"] == "2A01"
