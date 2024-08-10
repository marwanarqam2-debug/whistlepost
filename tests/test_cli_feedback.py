import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_tickets import book, setup_train

from whistlepost import line
from whistlepost.store import Store


def test_feedback_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
        run(
            db,
            "--json",
            "--actor",
            "A",
            "feedback",
            "add",
            "--kind",
            "complaint",
            "--category",
            "cleanliness",
            "--reporter",
            "Sam",
            "--contact",
            "sam@example.test",
            "--subject",
            "Dirty carriage",
            "--details",
            "Crumbs everywhere.",
            "--booking",
            ref,
            "--on",
            "2024-06-07",
        )
        == 0
    )
    case = json.loads(capsys.readouterr().out)["case"]
    assert case["code"] == "FB0001" and case["resolve_due"] == "2024-07-05"
    assert (
        run(
            db,
            "--actor",
            "A",
            "feedback",
            "acknowledge",
            "FB0001",
            "--on",
            "2024-06-08",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "feedback",
            "resolve",
            "FB0001",
            "--resolution",
            "Deep cleaned.",
            "--goodwill",
            "10.00",
            "--method",
            "voucher",
            "--on",
            "2024-06-10",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "feedback",
            "report",
            "--from",
            "2024-06-01",
            "--to",
            "2024-06-30",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["cases"] == 1 and report["goodwill_cents"] == 1000
    assert run(db, "--json", "feedback", "overdue", "--on", "2024-06-20") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0
