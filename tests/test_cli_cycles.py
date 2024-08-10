import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import line
from whistlepost.store import Store


def test_cycle_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        line.add_station(store, ACTOR, code="BEX", name="Bexhill", milepost_m=6400)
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
        booking = book(store, party=2)
    ref = booking["reference"]
    assert (
        run(db, "cycle", "availability", "--service", "2A01", "--on", ON.isoformat())
        == 0
    )
    assert "capacity_spaces" in capsys.readouterr().out
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "cycle",
            "reserve",
            "--booking",
            ref,
            "--board",
            "ALP",
            "--alight",
            "CIN",
            "--kind",
            "cycle",
            "--quantity",
            "2",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["reservation"]["code"] == "CYC0001"
    assert payload["reservation"]["fee_cents"] == 1000
    assert (
        run(
            db,
            "--actor",
            "A",
            "cycle",
            "pay",
            "CYC0001",
            "--amount",
            "10.00",
            "--method",
            "card",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "cycle", "list", "--status", "paid") == 0
    capsys.readouterr()
    assert run(db, "cycle", "show", "CYC0001") == 0
    capsys.readouterr()
    assert (
        run(db, "--actor", "A", "cycle", "load", "CYC0001", "--on", ON.isoformat()) == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--actor", "A", "cycle", "collect", "CYC0001", "--on", ON.isoformat())
        == 0
    )
    capsys.readouterr()
    assert run(db, "cycle", "report", "--from", "2024-06-01", "--to", "2024-06-30") == 0
    assert "net_cents" in capsys.readouterr().out
