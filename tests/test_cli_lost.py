import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run

from whistlepost import line
from whistlepost.store import Store


def test_lost_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        line.add_station(store, ACTOR, code="CIN", name="Cinderford", milepost_m=11800)
    capsys.readouterr()
    base = ["--json", "--actor", ACTOR, "lost"]
    assert (
        run(
            db,
            *base,
            "add",
            "--category",
            "bag",
            "--description",
            "canvas satchel with brass buckles",
            "--found-by",
            "Guard Price",
            "--stored-at",
            "CIN",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["item"]["code"] == "LOST0001"
    assert payload["item"]["retention_days"] == 120
    assert (
        run(
            db,
            *base,
            "enquire",
            "--name",
            "Pat Passenger",
            "--category",
            "bag",
            "--description",
            "canvas satchel brass buckles",
            "--lost-on",
            "2024-06-06",
            "--station",
            "CIN",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "lost", "matches", "ENQ0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["suggestions"][0]["code"] == "LOST0001"
    assert payload["suggestions"][0]["score"] >= 80
    # Disposal before retention: negative answer, exit 1.
    assert (
        run(
            db,
            *base,
            "dispose",
            "LOST0001",
            "--method",
            "charity",
            "--on",
            "2024-06-07",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *base,
            "claim",
            "LOST0001",
            "--claimant",
            "Pat Passenger",
            "--id-type",
            "driving_licence",
            "--on",
            "2024-06-09",
            "--enquiry",
            "ENQ0001",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["item"]["status"] == "claimed"
    assert payload["item"]["days_to_claim"] == 3
    assert (
        run(
            db,
            *base,
            "add",
            "--category",
            "perishable",
            "--description",
            "cheese sandwich",
            "--found-by",
            "Guard Price",
            "--stored-at",
            "ALP",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "lost", "due", "--on", "2024-06-09") == 0
    payload = json.loads(capsys.readouterr().out)
    assert [d["code"] for d in payload["due"]] == ["LOST0002"]
    assert (
        run(
            db,
            *base,
            "dispose",
            "LOST0002",
            "--method",
            "destroyed",
            "--on",
            "2024-06-09",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "lost",
            "report",
            "--from",
            "2024-06-01",
            "--to",
            "2024-06-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["found"] == 2 and payload["claimed"] == 1
    assert payload["claimed_rate_percent"] == 50.0
    # Human rendering and a missing actor (exit 2).
    assert run(db, "lost", "list") == 0
    assert "LOST0001" in capsys.readouterr().out
    assert (
        run(
            db,
            "--json",
            "lost",
            "transfer",
            "LOST0001",
            "ALP",
        )
        == 2
    )
    capsys.readouterr()
