import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_tickets import book, setup_train

from whistlepost import line
from whistlepost.store import Store


def test_seat_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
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
        booking = book(store, party=3)
    ref = booking["reference"]
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "seat",
            "reserve",
            "--booking",
            ref,
            "--auto",
            "--on",
            "2026-05-30",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "seat",
            "pay",
            "--booking",
            ref,
            "--amount",
            "6.00",
            "--on",
            "2026-05-30",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "seat", "map", "2A01", "--on", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["reserved"] == 3
    assert payload["carriages"][0]["reserved"] == [1, 2, 3]
    assert run(db, "seat", "booking", ref) == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "seat",
            "report",
            "--from",
            "2026-06-01",
            "--to",
            "2026-06-30",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "seat",
            "release",
            "--booking",
            ref,
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
