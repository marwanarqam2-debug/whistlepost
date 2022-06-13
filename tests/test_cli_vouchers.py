import json
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run
from test_trains import ON

from whistlepost import billing
from whistlepost.store import Store


def test_voucher_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        billing.add_customer(store, ACTOR, name="Wedding Party")
        invoice = billing.create_invoice(store, ACTOR, customer="C0001")
        billing.add_line(
            store,
            ACTOR,
            invoice["code"],
            description="Station hire",
            unit_cents=8000,
        )
        billing.issue_invoice(store, ACTOR, invoice["code"], on=ON)
    issued = ON.isoformat()
    # Writing without an actor is unusable input.
    assert (
        run(
            db,
            "voucher",
            "issue",
            "--purchaser",
            "Gran",
            "--recipient",
            "Tom",
            "--amount",
            "50.00",
            "--on",
            issued,
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "voucher",
            "issue",
            "--purchaser",
            "Gran",
            "--recipient",
            "Tom",
            "--amount",
            "50.00",
            "--on",
            issued,
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["voucher"]["code"] == "GIFT0001"
    assert payload["voucher"]["balance_cents"] == 5000
    spent = (ON + timedelta(days=1)).isoformat()
    assert (
        run(
            db,
            "--actor",
            "A",
            "voucher",
            "redeem",
            "GIFT0001",
            "--amount",
            "20.00",
            "--invoice",
            invoice["code"],
            "--on",
            spent,
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "voucher", "show", "GIFT0001", "--on", spent) == 0
    assert "$30.00" in capsys.readouterr().out
    assert run(db, "voucher", "list", "--status", "active", "--on", spent) == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "voucher",
            "transfer",
            "GIFT0001",
            "--recipient",
            "Priya",
            "--on",
            spent,
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "voucher", "expiring", "--within", "365", "--on", spent) == 0
    capsys.readouterr()
    # Past cooling-off, cancellation is a negative answer.
    assert (
        run(
            db,
            "--actor",
            "A",
            "voucher",
            "cancel",
            "GIFT0001",
            "--on",
            (ON + timedelta(days=20)).isoformat(),
        )
        == 1
    )
    capsys.readouterr()
    assert run(db, "--actor", "A", "voucher", "sweep", "--on", "2027-06-07") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "voucher",
            "report",
            "--from",
            issued,
            "--to",
            "2027-12-31",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["issued_face_cents"] == 5000
    assert report["redeemed_cents"] == 2000
    assert report["breakage_cents"] == 3000
