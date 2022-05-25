import json
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import ACTOR
from test_compensation import paid_booking, run_late
from test_store_cli import run
from test_tickets import setup_train
from test_trains import ON

from whistlepost import line
from whistlepost.store import Store


def test_compensation_cli_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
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
        booking = paid_booking(store)
        run_late(store, 45)
    ref = booking["reference"]
    claimed_on = (ON + timedelta(days=1)).isoformat()
    assert run(db, "--json", "compensation", "check", ref, "--on", claimed_on) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["assessment"]["eligible"] is True
    assert payload["assessment"]["amount_cents"] == 900
    # Writing without an actor is unusable input.
    assert run(db, "compensation", "claim", ref, "--on", claimed_on) == 2
    capsys.readouterr()
    assert (
        run(db, "--actor", "A", "compensation", "claim", ref, "--on", claimed_on) == 0
    )
    capsys.readouterr()
    assert run(db, "compensation", "list", "--status", "submitted") == 0
    assert "CLM0001" in capsys.readouterr().out
    assert run(db, "compensation", "show", "CLM0001") == 0
    capsys.readouterr()
    decided = (ON + timedelta(days=2)).isoformat()
    assert (
        run(db, "--actor", "A", "compensation", "approve", "CLM0001", "--on", decided)
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "compensation",
            "pay",
            "CLM0001",
            "--method",
            "voucher",
            "--on",
            decided,
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "compensation", "due", "--on", decided) == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "compensation",
            "report",
            "--from",
            ON.isoformat(),
            "--to",
            (ON + timedelta(days=30)).isoformat(),
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["paid_cents"] == 900
    # Rejecting a paid claim is a negative answer, not a crash.
    assert (
        run(
            db,
            "--actor",
            "A",
            "compensation",
            "reject",
            "CLM0001",
            "--reason",
            "too late",
            "--on",
            decided,
        )
        == 1
    )
