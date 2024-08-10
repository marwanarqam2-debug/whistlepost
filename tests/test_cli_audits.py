import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_audits import ON, people
from test_cli_readiness import seed as seed_line
from test_store_cli import run

from whistlepost.store import Store


def test_audit_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    seed_line(db)
    with Store(db) as store:
        people(store)
    actor = ["--actor", ACTOR]
    assert (
        run(
            db,
            *actor,
            "--json",
            "safety-audit",
            "schedule",
            "Shed safety",
            "--area",
            "rolling_stock",
            "--on",
            ON.isoformat(),
            "--auditor",
            "AU01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "AUD0001"
    assert run(db, *actor, "safety-audit", "start", "AUD0001") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "--json",
            "safety-audit",
            "finding",
            "AUD0001",
            "Pit boards missing",
            "--severity",
            "major",
            "--evidence",
            "No boards over the pit",
            "--owner",
            "OW01",
            "--action",
            "Fit boards",
            "--due",
            "2024-07-06",
            "--on",
            ON.isoformat(),
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["findings"][0]["status"] == "action_agreed"
    assert (
        run(
            db,
            *actor,
            "--json",
            "safety-audit",
            "complete",
            "AUD0001",
            "--summary",
            "One major finding",
            "--on",
            ON.isoformat(),
            "--repeat-months",
            "12",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["outcome"] == "improvements_required"
    assert payload["successor"] == "AUD0002"
    assert run(db, "--json", "safety-audit", "due", "--on", "2024-08-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["overdue_count"] == 1
    assert (
        run(
            db,
            "--json",
            "safety-audit",
            "report",
            "--from",
            ON.isoformat(),
            "--to",
            "2025-06-06",
            "--on",
            ON.isoformat(),
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["audits"] == 2
    assert run(db, "--json", "safety-audit", "list", "--area", "crew") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 0
    assert run(db, "--json", "safety-audit", "show", "AUD0001") == 0
    capsys.readouterr()
