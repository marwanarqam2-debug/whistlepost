"""CLI surface for fare reviews."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_tickets import book, setup_train

from whistlepost import tickets
from whistlepost.store import Store

AUTH = ["--actor", "A. Signalman"]


def test_farereview_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        # setup_train needs the conftest line; build it by hand here.
        from whistlepost import line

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
        booking = book(store, party=10)
        tickets.set_booking_status(store, ACTOR, booking["reference"], "paid")

    code = run(
        db,
        "--json",
        *AUTH,
        "farereview",
        "create",
        "2027 fares",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-30",
        "--propose",
        "AD-RTN=19.80",
        "--elasticity",
        "-0.40",
    )
    assert code == 0
    review = json.loads(capsys.readouterr().out)
    assert review["code"] == "FRV0001"
    assert review["baseline_passengers"] == 10

    assert run(db, "--json", *AUTH, "farereview", "approve", "FRV0001") == 0
    capsys.readouterr()
    code = run(
        db,
        "--json",
        *AUTH,
        "farereview",
        "apply",
        "FRV0001",
        "--on",
        "2026-07-01",
    )
    assert code == 0
    applied = json.loads(capsys.readouterr().out)
    assert applied["status"] == "applied"

    code = run(db, "--json", "farereview", "show", "FRV0001")
    assert code == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["lines"][0]["proposed_cents"] == 1980


def test_farereview_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "--json", "farereview", "show", "FRV9999") == 2
    capsys.readouterr()
    code = run(
        db,
        "--json",
        *AUTH,
        "farereview",
        "create",
        "Bad",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-30",
        "--propose",
        "AD-RTN",
    )
    assert code == 2
    capsys.readouterr()
