import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_catering import stocked
from test_store_cli import run
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import line
from whistlepost.store import Store


def test_catering_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
        stocked(store)
        booking = book(store, party=2)
    ref = booking["reference"]
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "catering",
            "place",
            "--booking",
            ref,
            "--serve-at",
            "BEX",
            "--line",
            "TEA:2",
            "--line",
            "SCONE:1",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["order"]["code"] == "CAT0001"
    assert payload["order"]["total_cents"] == 1150
    assert (
        run(
            db,
            "--actor",
            "A",
            "catering",
            "pay",
            "CAT0001",
            "--amount",
            "11.50",
            "--method",
            "card",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "catering", "kitchen", "--on", ON.isoformat()) == 0
    assert "to_prepare" in capsys.readouterr().out
    assert run(db, "catering", "list", "--status", "paid") == 0
    capsys.readouterr()
    assert run(db, "catering", "show", "CAT0001") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "catering",
            "prepare",
            "CAT0001",
            "--on",
            ON.isoformat(),
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--actor", "A", "catering", "serve", "CAT0001", "--on", ON.isoformat())
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "catering", "report", "--from", "2026-06-01", "--to", "2026-06-30") == 0
    )
    assert "gross_margin_cents" in capsys.readouterr().out
