import json
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_store_cli import run
from test_tickets import setup_train
from test_trains import ON

from whistlepost import line
from whistlepost.store import Store


def test_penalty_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        line.add_station(store, ACTOR, code="BEX", name="Bexhill Road", milepost_m=6400)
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
        qualified(store, "TI1", "ticket_inspector")
    on = ON.isoformat()
    assert (
        run(
            db,
            "--actor",
            "A",
            "penalty",
            "inspect",
            "--service",
            "2A01",
            "--on",
            on,
            "--inspector",
            "TI1",
            "--checked",
            "40",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "penalty", "inspections") == 0
    assert "INSP0001" in capsys.readouterr().out
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "penalty",
            "issue",
            "INSP0001",
            "--passenger",
            "No Ticket Ned",
            "--reason",
            "no_ticket",
            "--fare",
            "AD-RTN",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["notice"]["code"] == "PFN0001"
    assert payload["notice"]["amount_due_cents"] == 2500
    assert run(db, "penalty", "list", "--status", "issued", "--on", on) == 0
    capsys.readouterr()
    assert run(db, "penalty", "show", "PFN0001", "--on", on) == 0
    capsys.readouterr()
    appealed = (ON + timedelta(days=5)).isoformat()
    assert (
        run(
            db,
            "--actor",
            "A",
            "penalty",
            "appeal",
            "PFN0001",
            "--reason",
            "machine broken",
            "--on",
            appealed,
        )
        == 0
    )
    capsys.readouterr()
    decided = (ON + timedelta(days=10)).isoformat()
    assert (
        run(
            db,
            "--actor",
            "A",
            "penalty",
            "decide",
            "PFN0001",
            "--upheld",
            "--reason",
            "machine was working",
            "--on",
            decided,
        )
        == 0
    )
    capsys.readouterr()
    # Early amount still applies thanks to the appeal extension.
    assert (
        run(
            db,
            "--actor",
            "A",
            "penalty",
            "pay",
            "PFN0001",
            "--amount",
            "25.00",
            "--method",
            "card",
            "--on",
            (ON + timedelta(days=26)).isoformat(),
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "penalty", "overdue", "--on", decided) == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "penalty",
            "report",
            "--from",
            on,
            "--to",
            (ON + timedelta(days=30)).isoformat(),
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["collected_cents"] == 2500
    assert report["passengers_checked"] == 40
    # Escalating a paid notice is a negative answer.
    assert (
        run(
            db,
            "--actor",
            "A",
            "penalty",
            "escalate",
            "PFN0001",
            "--on",
            (ON + timedelta(days=60)).isoformat(),
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "penalty",
            "write-off",
            "PFN0001",
            "--reason",
            "n/a",
            "--on",
            (ON + timedelta(days=60)).isoformat(),
        )
        == 1
    )
