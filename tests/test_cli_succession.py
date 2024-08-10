"""CLI surface for competency succession."""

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


def test_succession_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        crew.add_person(
            store, ACTOR, code="SIG", name="Sue Signal", joined_on=date(2020, 1, 1)
        )
        crew.add_person(
            store, ACTOR, code="NEW", name="Ned New", joined_on=date(2023, 1, 1)
        )
        crew.grant_competency(
            store,
            ACTOR,
            "SIG",
            role="signalman",
            assessed_on=date(2023, 1, 1),
            expires_on=date(2025, 1, 1),
        )
    code = run(db, "--json", "succession", "depth", "--on", "2024-06-01")
    assert code == 0
    depth = json.loads(capsys.readouterr().out)
    assert "signalman" in depth["critical"]

    code = run(
        db,
        "--json",
        *AUTH,
        "succession",
        "plan",
        "add",
        "--role",
        "signalman",
        "--candidate",
        "NEW",
        "--mentor",
        "SIG",
        "--target",
        "2024-12-01",
        "--on",
        "2024-06-01",
    )
    assert code == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["code"] == "SUC0001"

    code = run(db, "--json", "succession", "report", "--on", "2024-06-01")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["key_people"] == [{"person": "SIG", "sole_holder_of": ["signalman"]}]


def test_succession_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    code = run(db, "--json", *AUTH, "succession", "plan", "start", "SUC9999")
    assert code == 2
    capsys.readouterr()
