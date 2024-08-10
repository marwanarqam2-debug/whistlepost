import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_expenses import people
from test_store_cli import run

from whistlepost.store import Store


def test_expense_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        people(store)
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "expense",
            "submit",
            "--person",
            "ANN",
            "--category",
            "mileage",
            "--description",
            "drove to the shed",
            "--incurred",
            "2024-06-13",
            "--miles",
            "24.5",
            "--on",
            "2024-06-15",
        )
        == 0
    )
    capsys.readouterr()
    # The claimant cannot approve their own claim from the CLI either.
    assert run(db, "--actor", "Ann Volunteer", "expense", "approve", "EXP0001") != 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "T. Treasurer",
            "expense",
            "approve",
            "EXP0001",
            "--on",
            "2024-06-18",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "T. Treasurer",
            "expense",
            "pay",
            "EXP0001",
            "--method",
            "bank",
            "--on",
            "2024-06-22",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "expense", "show", "EXP0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["claim"]["status"] == "paid"
    assert payload["claim"]["amount_cents"] == 1103
    assert run(db, "expense", "due", "--on", "2024-07-01") == 0
    capsys.readouterr()
    assert (
        run(db, "expense", "report", "--from", "2024-06-01", "--to", "2024-06-30") == 0
    )
    capsys.readouterr()
    assert run(db, "expense", "list", "--status", "paid") == 0
    capsys.readouterr()
