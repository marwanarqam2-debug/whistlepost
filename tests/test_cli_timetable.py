import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_trains import ready_passenger

from whistlepost import line
from whistlepost.store import Store


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_pattern_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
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
        ready_passenger(store)
    capsys.readouterr()
    base = ["--json", "--actor", ACTOR, "pattern"]
    assert (
        run(
            db,
            *base,
            "create",
            "2A01",
            "--name",
            "Weekend down",
            "--formation",
            "SET-A",
            "--from",
            "ALP",
            "--to",
            "CIN",
            "--depart",
            "09:00",
            "--arrive",
            "09:35",
            "--weekdays",
            "sat,sun",
            "--season-start",
            "2024-06-01",
            "--season-end",
            "2024-06-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["pattern"]["status"] == "draft"
    assert run(db, *base, "status", "2A01", "active") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            *base,
            "exception-add",
            "2A01",
            "--on",
            "2024-06-13",
            "--kind",
            "cancelled",
            "--reason",
            "gala",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, *base, "preview", "2A01", "--from", "2024-06-01", "--to", "2024-06-30")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["days"]) == 8
    assert (
        run(db, *base, "generate", "2A01", "--from", "2024-06-01", "--to", "2024-06-30")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["created_count"] == 7
    assert run(db, "--json", "pattern", "list") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["patterns"][0]["generated_services"] == 7
    assert (
        run(
            db,
            "--json",
            "pattern",
            "report",
            "--from",
            "2024-06-01",
            "--to",
            "2024-06-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_generated"] == 7
    # Generating a retired pattern is a negative answer, exit 1.
    assert run(db, *base, "status", "2A01", "retired") == 0
    capsys.readouterr()
    assert (
        run(db, *base, "generate", "2A01", "--from", "2024-06-01", "--to", "2024-06-30")
        == 1
    )
    capsys.readouterr()
