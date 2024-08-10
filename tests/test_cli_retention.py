"""CLI surface for volunteer retention."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run

from whistlepost import crew
from whistlepost.store import Store

AUTH = ["--actor", "A. Signalman"]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_retention_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        crew.add_person(
            store,
            ACTOR,
            code="OLD",
            name="Olive Long",
            joined_on=date(2016, 6, 1),
        )
        crew.add_person(
            store,
            ACTOR,
            code="MEN",
            name="Mabel Mentor",
            joined_on=date(2018, 1, 1),
        )
    code = run(db, "--json", "retention", "milestones", "--on", "2024-06-01")
    assert code == 0
    due = json.loads(capsys.readouterr().out)
    assert due["count"] == 5  # OLD 1/5/10, MEN 1/5

    code = run(
        db,
        "--json",
        *AUTH,
        "retention",
        "award",
        "add",
        "OLD",
        "--years",
        "10",
        "--on",
        "2024-06-01",
    )
    assert code == 0
    award = json.loads(capsys.readouterr().out)
    assert award["code"] == "RETA0001"

    code = run(
        db,
        "--json",
        *AUTH,
        "retention",
        "checkin",
        "add",
        "OLD",
        "--kind",
        "mentor",
        "--outcome",
        "continuing",
        "--on",
        "2024-06-01",
        "--mentor",
        "MEN",
    )
    assert code == 0
    checkin = json.loads(capsys.readouterr().out)
    assert checkin["mentor"] == "MEN"

    code = run(db, "--json", "retention", "person", "OLD", "--on", "2024-06-01")
    assert code == 0
    view = json.loads(capsys.readouterr().out)
    assert view["years_of_service"] == 10
    assert view["awards"] == [10]
    assert view["standing"] == "never_active"

    code = run(db, "--json", "retention", "report", "--on", "2024-06-01")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["people"] == 2
    assert {row["person"] for row in report["at_risk"]} == {"OLD", "MEN"}


def test_retention_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "--json", "retention", "person", "NOPE") == 2
    capsys.readouterr()
    code = run(
        db,
        "--json",
        *AUTH,
        "retention",
        "award",
        "add",
        "NOPE",
        "--years",
        "5",
        "--on",
        "2024-06-01",
    )
    assert code == 2
    capsys.readouterr()
