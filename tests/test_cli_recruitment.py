"""CLI surface for volunteer recruitment."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_store_cli import run

from whistlepost.store import Store

ACTOR = ["--actor", "A. Signalman"]


def test_recruit_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True):
        pass
    code = run(
        db,
        "--json",
        *ACTOR,
        "recruit",
        "campaign",
        "add",
        "Spring signalmen",
        "--role",
        "signalman",
        "--target",
        "2",
        "--opens",
        "2024-03-01",
        "--closes",
        "2024-04-30",
    )
    assert code == 0
    campaign = json.loads(capsys.readouterr().out)
    assert campaign["code"] == "RC0001"

    assert run(db, "--json", *ACTOR, "recruit", "campaign", "open", "RC0001") == 0
    capsys.readouterr()
    code = run(
        db,
        "--json",
        *ACTOR,
        "recruit",
        "applicant",
        "add",
        "RC0001",
        "Ann Able",
        "--contact",
        "ann@example.org",
        "--source",
        "open_day",
        "--applied",
        "2024-03-05",
    )
    assert code == 0
    applicant = json.loads(capsys.readouterr().out)
    assert applicant["code"] == "APP0001"

    for stage, on in (
        ("screened", "2024-03-10"),
        ("induction", "2024-03-17"),
        ("trial", "2024-03-24"),
    ):
        assert (
            run(
                db,
                "--json",
                *ACTOR,
                "recruit",
                "applicant",
                "advance",
                "APP0001",
                stage,
                "--on",
                on,
            )
            == 0
        )
        capsys.readouterr()
    code = run(
        db,
        "--json",
        *ACTOR,
        "recruit",
        "applicant",
        "advance",
        "APP0001",
        "accepted",
        "--on",
        "2024-04-01",
        "--person-code",
        "SG10",
    )
    assert code == 0
    accepted = json.loads(capsys.readouterr().out)
    assert accepted["person"] == "SG10"

    assert run(db, "--json", "recruit", "report", "--on", "2024-04-20") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["accepted"] == 1
    assert report["median_days_to_accept"] == 27.0


def test_recruit_cli_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "--json", "recruit", "campaign", "show", "RC9999") == 2
    capsys.readouterr()
    code = run(
        db,
        "--json",
        *ACTOR,
        "recruit",
        "applicant",
        "add",
        "RC9999",
        "Ann Able",
        "--contact",
        "ann@example.org",
        "--source",
        "website",
    )
    assert code == 2
    capsys.readouterr()
