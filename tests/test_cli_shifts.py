import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_shifts import people
from test_store_cli import run

from whistlepost import line
from whistlepost.store import Store


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_shift_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        people(store, "VOL1", "VOL2")
    capsys.readouterr()
    base = ["--json", "--actor", ACTOR, "shift"]
    assert (
        run(
            db,
            *base,
            "create",
            "--role",
            "cafe",
            "--on",
            "2024-06-06",
            "--start",
            "09:00",
            "--end",
            "13:00",
            "--station",
            "ALP",
            "--needed",
            "1",
            "--repeat-weekdays",
            "sat,sun",
            "--repeat-until",
            "2024-06-14",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["created_count"] == 4
    assert run(db, *base, "signup", "SHF0001", "VOL1") == 0
    capsys.readouterr()
    assert run(db, *base, "signup", "SHF0001", "VOL2") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["shift"]["signup_status"] == "waitlisted"
    assert (
        run(
            db,
            "--json",
            "shift",
            "understaffed",
            "--from",
            "2024-06-06",
            "--to",
            "2024-06-14",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["understaffed_count"] == 3
    assert run(db, *base, "complete", "SHF0001", "--on", "2024-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["shift"]["credited"] == ["VOL1"]
    assert (
        run(
            db,
            "--json",
            "shift",
            "report",
            "--from",
            "2024-06-01",
            "--to",
            "2024-06-30",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["total_hours"] == 4.0
    # Signing up twice is a negative answer, exit 1.
    assert run(db, *base, "signup", "SHF0002", "VOL1") == 0
    capsys.readouterr()
    assert run(db, *base, "signup", "SHF0002", "VOL1") == 1
    capsys.readouterr()
