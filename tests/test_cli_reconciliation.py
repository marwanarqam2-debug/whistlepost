import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_cli_readiness import seed as seed_line
from test_reconciliation import ON, money_day
from test_store_cli import run

from whistlepost.store import Store


def test_close_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    seed_line(db)
    with Store(db) as store:
        money_day(store)
    actor = ["--actor", ACTOR]
    assert (
        run(
            db,
            *actor,
            "--json",
            "close",
            "open",
            "--on",
            ON.isoformat(),
            "--tolerance",
            "5",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "CLS0001"
    assert run(db, *actor, "--json", "close", "build", "CLS0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["expected_cents"] == 44095
    for source, method, amount in (
        ("retail", "cash", "7"),
        ("retail", "card", "8.95"),
        ("donations", "other", "25"),
        ("invoices", "bank", "400"),
    ):
        assert run(db, *actor, "close", "count", "CLS0001", source, method, amount) == 0
        capsys.readouterr()
    assert run(db, *actor, "--json", "close", "sign", "CLS0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "closed"
    assert payload["variance_cents"] == 0
    assert run(db, "--json", "close", "list", "--status", "closed") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(
            db,
            "--json",
            "close",
            "report",
            "--from",
            ON.isoformat(),
            "--to",
            ON.isoformat(),
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["closed"] == 1
    assert (
        run(
            db,
            *actor,
            "--json",
            "close",
            "reopen",
            "CLS0001",
            "--note",
            " recount requested",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "counting"
    assert run(db, "--json", "close", "show", "CLS0001") == 0
    capsys.readouterr()
