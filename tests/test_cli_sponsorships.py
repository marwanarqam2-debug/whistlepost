import json
from pathlib import Path

import pytest
from test_store_cli import run


def _setup(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        (
            "locomotive",
            "add",
            "7802",
            "--kind",
            "steam",
            "--wheel-arrangement",
            "4-6-0",
            "--weight-t",
            "70",
            "--max-trailing-t",
            "400",
            "--max-speed",
            "60",
            "--tractive-effort-kn",
            "200",
            "--exam-due",
            "2025-01-01",
            "--boiler-cert",
            "2030-01-01",
            "--name",
            "Bradley Manor",
            "--home",
            "ALP",
        ),
        (
            "sponsorship",
            "asset-add",
            "LOCO7802",
            "--kind",
            "locomotive",
            "--tier",
            "exclusive",
            "--ref",
            "7802",
            "--on",
            "2024-06-01",
        ),
        (
            "sponsorship",
            "asset-add",
            "ALPSTN",
            "--kind",
            "station",
            "--tier",
            "shared",
            "--ref",
            "ALP",
            "--on",
            "2024-06-01",
        ),
        (
            "sponsorship",
            "sponsor-add",
            "Acme Rail Ltd",
            "--kind",
            "company",
            "--contact-email",
            "sponsors@acme.example",
            "--on",
            "2024-06-01",
        ),
        (
            "sponsorship",
            "sponsor-add",
            "Beta Ltd",
            "--on",
            "2024-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()


def test_sponsorship_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    assert run(db, "--json", "sponsorship", "rates") == 0
    payload = json.loads(capsys.readouterr().out)
    loco = next(r for r in payload["rates"] if r["kind"] == "locomotive")
    assert loco["exclusive_annual_cents"] == 500_000

    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "agreement-add",
            "--sponsor",
            "SPNS0001",
            "--asset",
            "LOCO7802",
            "--starts-on",
            "2024-07-01",
            "--years",
            "3",
            "--naming",
            "--display-name",
            "Acme Manor",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    # Exclusive asset is reserved from drafting: Beta cannot overlap.
    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "agreement-add",
            "--sponsor",
            "SPNS0002",
            "--asset",
            "LOCO7802",
            "--starts-on",
            "2025-07-01",
            "--years",
            "3",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()
    # Activation is gated on the first instalment.
    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "agreement-activate",
            "SPAG0001",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "sponsorship",
            "instalment-list",
            "--agreement",
            "SPAG0001",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 3
    assert payload["instalments"][0]["code"] == "SPIN0001"
    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "payment-add",
            "SPIN0001",
            "--amount",
            "5000.00",
            "--method",
            "bank_transfer",
            "--reference",
            "TXN-1",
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
            "sponsorship",
            "agreement-activate",
            "SPAG0001",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "sponsorship",
            "agreement-show",
            "SPAG0001",
            "--on",
            "2024-07-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["derived_status"] == "active"
    assert payload["annual_fee_cents"] == 500_000
    assert payload["benefit_years"][0]["allowance"]["gala_ticket"] == 16

    # Plaque: proposer cannot approve; a second actor can.
    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "plaque-propose",
            "SPAG0001",
            "--text",
            "Acme Manor — sponsored by Acme Rail Ltd",
            "--on",
            "2024-07-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "plaque-approve",
            "SPPL0001",
            "--on",
            "2024-07-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "B",
            "sponsorship",
            "plaque-approve",
            "SPPL0001",
            "--on",
            "2024-07-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "plaque-install",
            "SPPL0001",
            "--on",
            "2024-07-03",
        )
        == 0
    )
    capsys.readouterr()

    # Benefits consume the annual allowance.
    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "benefit-use",
            "SPAG0001",
            "--kind",
            "footplate_ride",
            "--quantity",
            "2",
            "--guest",
            "Guest",
            "--on",
            "2024-09-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "sponsorship",
            "benefit-list",
            "--agreement",
            "SPAG0001",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["benefit_uses"][0]["quantity"] == 2

    assert (
        run(
            db,
            "--json",
            "sponsorship",
            "asset-list",
            "--availability",
            "sponsored",
            "--on",
            "2024-09-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert [a["code"] for a in payload["assets"]] == ["LOCO7802"]
    assert run(db, "--json", "sponsorship", "report", "--on", "2024-09-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["annualised_income_cents"] == 500_000
    assert payload["available_assets"] == ["ALPSTN"]
    assert run(db, "--json", "sponsorship", "due", "--on", "2025-08-15") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["overdue_instalments"][0]["days_overdue"] == 45
    assert payload["overdue_instalments"][0]["termination_eligible"] is True


def test_sponsorship_cli_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    # Unknown references and bad input are exit 2; conflicts exit 1.
    assert run(db, "sponsorship", "asset-show", "NOPE") == 2
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "agreement-add",
            "--sponsor",
            "SPNS0001",
            "--asset",
            "ALPSTN",
            "--starts-on",
            "2024-07-01",
            "--years",
            "9",
            "--on",
            "2024-06-01",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "sponsorship",
            "sponsor-add",
            "No Actor Ltd",
            "--on",
            "2024-06-01",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "sponsorship",
            "asset-add",
            "LOCO7802",
            "--kind",
            "other",
            "--tier",
            "shared",
            "--name",
            "Dupe",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()
    assert run(db, "--json", "sponsorship", "sponsor-list", "--kind", "company") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 2
    assert run(db, "--json", "sponsorship", "sponsor-show", "SPNS0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["name"] == "Acme Rail Ltd"
