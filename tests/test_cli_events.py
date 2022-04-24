import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_events import setup_event
from test_store_cli import run

from whistlepost import line
from whistlepost.store import Store


def test_event_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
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
            speed_limit_kmh=40,
        )
        line.add_section(
            store,
            ACTOR,
            code="S2",
            from_station="BEX",
            to_station="CIN",
            length_m=5500,
            speed_limit_kmh=25,
        )
        setup_event(store)
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "--actor",
            ACTOR,
            "event",
            "publish",
            "EVT0001",
            "--on",
            "2026-05-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["event"]["status"] == "on_sale"
    assert payload["event"]["invoices"][0]["source_type"] == "event_fee"
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "event",
            "book",
            "EVT0001",
            "--customer",
            "The Patels",
            "--party",
            "4",
            "--on",
            "2026-05-02",
        )
        == 0
    )
    assert run(db, "event", "list", "--theme", "santa_special") == 0
    assert run(db, "event", "show", "EVT0001") == 0
    assert run(db, "event", "bookings", "EVT0001") == 0
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "event",
            "booking-status",
            "EVB-000001",
            "paid",
            "--on",
            "2026-05-02",
        )
        == 0
    )
    assert run(db, "event", "report", "--from", "2026-06-06", "--to", "2026-06-06") == 0
