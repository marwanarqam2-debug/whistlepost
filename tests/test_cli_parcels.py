import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_tickets import setup_train

from whistlepost import line
from whistlepost.store import Store


def test_parcel_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
    assert (
        run(
            db,
            "--json",
            "parcel",
            "quote",
            "--from",
            "ALP",
            "--to",
            "CIN",
            "--weight-kg",
            "8",
        )
        == 0
    )
    quote = json.loads(capsys.readouterr().out)
    assert quote["charge_cents"] == 940
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "parcel",
            "accept",
            "--sender",
            "Mrs Hartley",
            "--recipient",
            "Cinderford Cafe",
            "--from",
            "ALP",
            "--to",
            "CIN",
            "--description",
            "box of jam jars",
            "--weight-kg",
            "8",
            "--amount",
            "9.40",
            "--on",
            "2026-06-03",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "parcel",
            "load",
            "PAR0001",
            "--service",
            "2A01",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    assert (
        run(db, "--actor", ACTOR, "parcel", "arrive", "PAR0001", "--on", "2026-06-06")
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "parcel", "overdue", "--on", "2026-06-12") == 0
    overdue = json.loads(capsys.readouterr().out)
    assert overdue["count"] == 1
    assert overdue["overdue"][0]["storage_due_cents"] == 600
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "parcel",
            "collect",
            "PAR0001",
            "--by",
            "Cinderford Cafe",
            "--amount",
            "6.00",
            "--on",
            "2026-06-12",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "parcel", "show", "PAR0001") == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["status"] == "collected"
    assert [e["event"] for e in shown["events"]] == [
        "accepted",
        "loaded",
        "arrived",
        "collected",
    ]
    assert (
        run(
            db,
            "--json",
            "parcel",
            "report",
            "--from",
            "2026-06-01",
            "--to",
            "2026-06-30",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["net_cents"] == 940 + 600
    assert run(db, "parcel", "list", "--station", "CIN") == 0
    capsys.readouterr()
    # No actor, no write.
    assert (
        run(
            db,
            "parcel",
            "accept",
            "--sender",
            "X",
            "--recipient",
            "Y",
            "--from",
            "ALP",
            "--to",
            "CIN",
            "--description",
            "box",
            "--weight-kg",
            "1",
            "--amount",
            "6.40",
        )
        == 2
    )
    capsys.readouterr()
