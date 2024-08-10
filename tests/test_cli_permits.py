import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_permits import setup_people
from test_store_cli import run

from whistlepost import line
from whistlepost.store import Store


def test_permit_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        line.add_station(store, ACTOR, code="BEX", name="Bexhill", milepost_m=6400)
        line.add_section(
            store,
            ACTOR,
            code="S1",
            from_station="ALP",
            to_station="BEX",
            length_m=6400,
        )
        setup_people(store)
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "permit",
            "briefing",
            "record",
            "--holder",
            "Pat Photographer",
            "--instructor",
            "INS",
            "--date",
            "2024-05-01",
            "--on",
            "2024-05-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "permit",
            "issue",
            "--briefing",
            "BRF0001",
            "--kind",
            "day",
            "--from",
            "2024-06-13",
            "--section",
            "S1",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "permit",
            "pay",
            "PHO0001",
            "--amount",
            "15.00",
            "--on",
            "2024-05-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "permit",
            "check",
            "PHO0001",
            "--section",
            "S1",
            "--on",
            "2024-06-13",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["allowed"] is True
    assert run(db, "permit", "list", "--status", "active") == 0
    capsys.readouterr()
    assert run(db, "permit", "expiring", "--on", "2024-06-01") == 0
    capsys.readouterr()
    assert (
        run(db, "permit", "report", "--from", "2024-06-01", "--to", "2024-06-30") == 0
    )
    capsys.readouterr()
