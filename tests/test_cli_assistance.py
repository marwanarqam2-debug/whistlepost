import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import line
from whistlepost.store import Store


def test_assist_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
    for station in ("ALP", "CIN"):
        assert (
            run(
                db,
                "--actor",
                "A",
                "assist",
                "profile",
                station,
                "--step-free",
                "--ramp",
                "--staffed-from",
                "09:00",
                "--staffed-to",
                "17:00",
            )
            == 0
        )
        capsys.readouterr()
    assert run(db, "assist", "profiles") == 0
    assert "ALP" in capsys.readouterr().out
    assert (
        run(
            db,
            "--json",
            "assist",
            "check",
            "--booking",
            ref,
            "--board",
            "ALP",
            "--alight",
            "CIN",
            "--need",
            "wheelchair_space",
            "--spaces",
            "1",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["confirmable"] is True
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "assist",
            "request",
            "--booking",
            ref,
            "--passenger",
            "Jo",
            "--board",
            "ALP",
            "--alight",
            "CIN",
            "--need",
            "wheelchair_space",
            "--spaces",
            "1",
            "--companions",
            "1",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["request"]["code"] == "AST0001"
    assert run(db, "--actor", "A", "assist", "confirm", "AST0001") == 0
    capsys.readouterr()
    assert run(db, "assist", "list", "--status", "confirmed") == 0
    capsys.readouterr()
    assert run(db, "assist", "show", "AST0001") == 0
    capsys.readouterr()
    assert run(db, "assist", "due", "--on", ON.isoformat()) == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "assist",
            "complete",
            "AST0001",
            "--on",
            ON.isoformat(),
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "assist", "report", "--from", "2026-06-01", "--to", "2026-06-30") == 0
    )
    assert "fulfilled" in capsys.readouterr().out
