"""CLI surface for lineside trespass."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_trespass import world

from whistlepost import line
from whistlepost.store import Store

AUTH = ["--actor", "A. Signalman"]


def seed(db: Path) -> None:
    with Store(db, create=True) as store:
        line.add_station(
            store, ACTOR, code="ALP", name="Alport", milepost_m=0, has_loop=True
        )
        line.add_station(store, ACTOR, code="BEX", name="Bexhill Road", milepost_m=6400)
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
        world(store)
    assert date(2026, 6, 1).day == 1


def test_trespass_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    seed(db)
    code = run(
        db,
        "--json",
        *AUTH,
        "trespass",
        "record",
        "--kind",
        "trespass",
        "--section",
        "S1",
        "--by",
        "DRV",
        "--description",
        "Walkers on the embankment",
        "--trains-affected",
        "1",
        "--delay-minutes",
        "12",
        "--on",
        "2026-06-01",
    )
    assert code == 0
    view = json.loads(capsys.readouterr().out)
    assert view["code"] == "TRS0001"
    assert view["place"] == "section S1"

    code = run(
        db,
        "--json",
        *AUTH,
        "trespass",
        "action",
        "add",
        "TRS0001",
        "Repair the fence gap",
        "--kind",
        "fence_repair",
        "--owner",
        "PW",
        "--due",
        "2026-06-10",
        "--on",
        "2026-06-01",
    )
    assert code == 0
    action = json.loads(capsys.readouterr().out)
    assert action["code"] == "TRA0001"

    code = run(db, "--json", "trespass", "report", "--on", "2026-06-01")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["open_incidents"] == 1
    assert report["delay_minutes_in_window"] == 12


def test_trespass_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    seed(db)
    code = run(db, "--json", "trespass", "show", "TRS9999")
    assert code == 2
    capsys.readouterr()
