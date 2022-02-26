"""End-to-end CLI: hire the station, invoice it, get paid."""

import json
from pathlib import Path

import pytest
from test_store_cli import run


def actor(db: Path, *args: str) -> int:
    return run(db, "--actor", "A. Signalman", *args)


def test_charter_and_invoice_via_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    assert actor(db, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    assert actor(db, "customer", "add", "Village Fete", "--kind", "organisation") == 0
    assert (
        actor(
            db,
            "charter",
            "create",
            "C0001",
            "--kind",
            "station_event",
            "--date",
            "2099-07-11",
            "--starts",
            "10:00",
            "--ends",
            "15:00",
            "--party",
            "120",
            "--station",
            "ALP",
        )
        == 0
    )
    assert (
        actor(
            db, "charter", "quote", "CH0001", "--price", "400.00", "--deposit", "100.00"
        )
        == 0
    )
    assert actor(db, "charter", "confirm", "CH0001", "--on", "2099-06-01") == 0
    capsys.readouterr()
    assert run(db, "--json", "charter", "show", "CH0001") == 0
    payload = json.loads(capsys.readouterr().out)
    deposit = payload["charter"]["invoices"][0]
    assert deposit["total_cents"] == 10000
    assert (
        actor(
            db,
            "invoice",
            "pay",
            deposit["code"],
            "100.00",
            "--method",
            "bank",
            "--on",
            "2099-06-02",
        )
        == 0
    )
    assert actor(db, "charter", "complete", "CH0001", "--on", "2099-07-11") == 0
    capsys.readouterr()
    assert run(db, "--json", "invoice", "list", "--status", "issued") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["invoices"][0]["total_cents"] == 30000
    assert (
        run(db, "invoice", "report", "--from", "2099-06-01", "--to", "2099-07-31") == 0
    )
    assert (
        run(db, "charter", "report", "--from", "2099-07-01", "--to", "2099-07-31") == 0
    )
    assert run(db, "customer", "list") == 0
    assert run(db, "customer", "show", "C0001") == 0
    # Manual invoice flow.
    assert actor(db, "invoice", "create", "C0001") == 0
    assert (
        actor(
            db,
            "invoice",
            "line",
            "INV0003",
            "Extra chairs",
            "--unit-price",
            "2.50",
            "--quantity",
            "20",
        )
        == 0
    )
    assert actor(db, "invoice", "issue", "INV0003", "--on", "2099-07-12") == 0
    assert actor(db, "invoice", "void", "INV0003", "--reason", "included") == 0
    assert run(db, "invoice", "show", "INV0003") == 0
    assert actor(db, "customer", "status", "C0001", "blocked") == 0
    assert run(db, "charter", "list", "--status", "completed") == 0
    # Cancel path via CLI.
    assert actor(db, "customer", "status", "C0001", "active") == 0
    assert (
        actor(
            db,
            "charter",
            "create",
            "C0001",
            "--kind",
            "station_event",
            "--date",
            "2099-08-01",
            "--starts",
            "10:00",
            "--ends",
            "12:00",
            "--station",
            "ALP",
            "--on",
            "2099-06-01",
        )
        == 0
    )
    assert actor(db, "charter", "cancel", "CH0002", "--on", "2099-06-02") == 0
