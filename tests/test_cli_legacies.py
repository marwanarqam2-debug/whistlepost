import json
from pathlib import Path

import pytest
from test_store_cli import run


def _setup(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(db, "init") == 0
    for args in (
        (
            "legacy",
            "pledge-add",
            "Edith Hart",
            "--kind",
            "pecuniary",
            "--estimate",
            "20000.00",
            "--restriction",
            "locomotive",
            "--restriction-text",
            "for locomotive No. 7",
            "--email",
            "edith@example.org",
            "--pledged-on",
            "2023-01-10",
            "--on",
            "2024-06-01",
        ),
        ("legacy", "pledge-confirm", "LPL0001", "--on", "2024-06-01"),
        (
            "legacy",
            "estate-open",
            "--pledge",
            "LPL0001",
            "--died-on",
            "2024-01-05",
            "--notified-on",
            "2024-01-20",
            "--executor",
            "Tom Hart",
            "--executor-firm",
            "Hart & Co",
            "--on",
            "2024-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()


def test_legacy_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    # The pledge matured and the estate inherited its terms.
    assert run(db, "--json", "legacy", "pledge-show", "LPL0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "matured"
    assert payload["estate"] == "LES0001"
    assert run(db, "--json", "legacy", "estate-show", "LES0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["restriction_category"] == "locomotive"
    assert payload["expected_cents"] == 2_000_000
    # Interim money before the grant, capped at half the expected.
    assert (
        run(
            db,
            "--actor",
            "A",
            "legacy",
            "receipt-add",
            "LES0001",
            "--amount",
            "15000.00",
            "--interim",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()
    for args in (
        (
            "legacy",
            "receipt-add",
            "LES0001",
            "--amount",
            "5000.00",
            "--interim",
            "--received-on",
            "2024-02-01",
            "--on",
            "2024-06-01",
        ),
        ("legacy", "estate-acknowledge", "LES0001", "--on", "2024-06-01"),
        (
            "legacy",
            "estate-probate",
            "LES0001",
            "--applied-on",
            "2024-02-10",
            "--on",
            "2024-06-01",
        ),
        (
            "legacy",
            "estate-grant",
            "LES0001",
            "--granted-on",
            "2024-03-01",
            "--on",
            "2024-06-01",
        ),
        (
            "legacy",
            "receipt-add",
            "LES0001",
            "--amount",
            "14000.00",
            "--received-on",
            "2024-03-15",
            "--on",
            "2024-06-01",
        ),
        (
            "legacy",
            "cost-add",
            "LES0001",
            "--kind",
            "legal",
            "--amount",
            "1000.00",
            "--payee",
            "Law & Co",
            "--on",
            "2024-06-01",
        ),
        ("legacy", "estate-distribute", "LES0001", "--on", "2024-06-01"),
        (
            "legacy",
            "estate-final",
            "LES0001",
            "--amount",
            "19000.00",
            "--on",
            "2024-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    # Restricted money refuses the wrong category (exit 1).
    assert (
        run(
            db,
            "--actor",
            "A",
            "legacy",
            "allocation-add",
            "LES0001",
            "--purpose",
            "Station roof",
            "--category",
            "stations",
            "--amount",
            "100.00",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()
    # Net received is $18,000; allocate it all, spend some, close.
    assert (
        run(
            db,
            "--actor",
            "A",
            "legacy",
            "allocation-add",
            "LES0001",
            "--purpose",
            "Boiler retube",
            "--category",
            "locomotive",
            "--amount",
            "18000.00",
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
            "legacy",
            "spend-add",
            "LAL0001",
            "--amount",
            "6000.00",
            "--description",
            "tubes",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "legacy", "allocation-show", "LAL0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "partially_spent"
    assert payload["remaining_cents"] == 1_200_000
    # Recognition is earned: $19,000 received clears the plaque gate.
    assert (
        run(
            db,
            "--actor",
            "A",
            "legacy",
            "recognition-add",
            "LES0001",
            "--kind",
            "plaque",
            "--inscription",
            "In memory of Edith Hart",
            "--location",
            "Alport booking hall",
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
            "legacy",
            "estate-close",
            "LES0001",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "legacy", "report", "--on", "2024-06-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["estates_by_status"] == {"closed": 1}
    assert payload["received_cents"] == 1_900_000
    assert payload["restricted_balances"]["locomotive"]["spent_cents"] == 600_000


def test_legacy_cli_writeoff_and_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    # Missing actor is unusable input (exit 2).
    assert (
        run(
            db,
            "legacy",
            "pledge-add",
            "No Actor",
            "--kind",
            "pecuniary",
            "--estimate",
            "100.00",
        )
        == 2
    )
    capsys.readouterr()
    # A residuary pledge without a share is exit 2.
    assert (
        run(
            db,
            "--actor",
            "A",
            "legacy",
            "pledge-add",
            "Reg Share",
            "--kind",
            "residuary_share",
        )
        == 2
    )
    capsys.readouterr()
    for args in (
        (
            "legacy",
            "estate-open",
            "--deceased",
            "Short Fall",
            "--died-on",
            "2024-01-05",
            "--notified-on",
            "2024-01-20",
            "--executor",
            "Tom Hart",
            "--kind",
            "pecuniary",
            "--expected",
            "10000.00",
            "--on",
            "2024-06-01",
        ),
        ("legacy", "estate-probate", "LES0001", "--on", "2024-06-01"),
        ("legacy", "estate-grant", "LES0001", "--on", "2024-06-01"),
        (
            "legacy",
            "receipt-add",
            "LES0001",
            "--amount",
            "8000.00",
            "--on",
            "2024-06-01",
        ),
        ("legacy", "estate-distribute", "LES0001", "--on", "2024-06-01"),
        (
            "legacy",
            "allocation-add",
            "LES0001",
            "--purpose",
            "General fund",
            "--category",
            "general",
            "--amount",
            "8000.00",
            "--on",
            "2024-06-01",
        ),
        (
            "legacy",
            "writeoff-propose",
            "LES0001",
            "--reason",
            "estate exhausted",
            "--on",
            "2024-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    # The proposer cannot approve their own write-off (exit 1);
    # a second person can, and the estate closes.
    assert run(db, "--actor", "A", "legacy", "writeoff-approve", "LWO0001") == 1
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "B",
            "legacy",
            "writeoff-approve",
            "LWO0001",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "legacy", "estate-list", "--status", "closed") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["estates"][0]["written_off_cents"] == 200_000
    assert run(db, "--json", "legacy", "due", "--on", "2024-06-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pending_writeoffs"] == []
    # Human rendering works too.
    assert run(db, "legacy", "pledge-list") == 0
    assert "count" in capsys.readouterr().out
