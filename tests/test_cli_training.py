import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_training import people

from whistlepost import line
from whistlepost.store import Store


def test_training_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        people(store)
    assert (
        run(
            db,
            "--actor",
            "A",
            "training",
            "course",
            "add",
            "GRD1",
            "--title",
            "Guard competency",
            "--kind",
            "competency",
            "--role",
            "guard",
            "--capacity",
            "2",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "training",
            "session",
            "schedule",
            "--course",
            "GRD1",
            "--date",
            "2024-06-13",
            "--start",
            "09:00",
            "--station",
            "ALP",
            "--instructor",
            "INS",
        )
        == 0
    )
    session = json.loads(capsys.readouterr().out)["session"]
    assert session["code"] == "TRN0001"
    assert (
        run(
            db,
            "--actor",
            "A",
            "training",
            "enrol",
            "TRN0001",
            "--person",
            "ANN",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "training",
            "assess",
            "TRN0001",
            "--person",
            "ANN",
            "--result",
            "passed",
            "--score",
            "88",
            "--on",
            "2024-06-13",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "training",
            "session",
            "complete",
            "TRN0001",
            "--on",
            "2024-06-13",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "training",
            "report",
            "--from",
            "2024-06-01",
            "--to",
            "2024-06-30",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["passed"] == 1 and report["competencies_granted"] == 1
    assert run(db, "--json", "training", "due", "--on", "2024-06-14") == 0
    capsys.readouterr()
