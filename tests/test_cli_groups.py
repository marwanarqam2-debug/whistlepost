import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_groups import setup_group_train
from test_store_cli import run

from whistlepost import line
from whistlepost.store import Store


def test_group_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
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
        setup_group_train(store)
    assert (
        run(
            db,
            "--json",
            "--actor",
            ACTOR,
            "group",
            "create",
            "C0001",
            "2A01",
            "--line",
            "CH-RTN:30",
            "--line",
            "AD-RTN:4",
            "--organiser",
            "Ms Patel",
            "--service-date",
            "2024-06-06",
            "--on",
            "2024-05-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["group"]["code"] == "GRP0001"
    assert payload["group"]["party_size"] == 35
    # A malformed line spec is unusable input.
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "group",
            "amend",
            "GRP0001",
            "--line",
            "CH-RTN",
        )
        == 2
    )
    assert run(db, "group", "list", "--status", "provisional") == 0
    assert run(db, "group", "show", "GRP0001") == 0
    assert (
        run(db, "--actor", ACTOR, "group", "deposit", "GRP0001", "--on", "2024-05-01")
        == 0
    )
    # Confirming before the deposit is paid is a negative answer.
    assert (
        run(db, "--actor", ACTOR, "group", "confirm", "GRP0001", "--on", "2024-05-01")
        == 1
    )
    assert run(db, "group", "report", "--from", "2024-06-06", "--to", "2024-06-06") == 0
    assert run(db, "--actor", ACTOR, "group", "sweep", "--on", "2024-05-20") == 0
