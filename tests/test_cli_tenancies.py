import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_tenancy_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert run(db, *actor, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    assert (
        run(
            db,
            *actor,
            "customer",
            "add",
            "Tea Room Ltd",
            "--kind",
            "organisation",
            "--code",
            "TEA",
        )
        == 0
    )
    assert (
        run(
            db,
            *actor,
            "tenancy",
            "unit-add",
            "ALP-CAFE",
            "--station",
            "ALP",
            "--name",
            "Station cafe",
            "--kind",
            "cafe",
            "--area-sqm",
            "64",
        )
        == 0
    )
    assert (
        run(
            db,
            *actor,
            "tenancy",
            "reserve",
            "ALP-CAFE",
            "--tenant",
            "TEA",
            "--from",
            "2024-04-01",
            "--to",
            "2025-03-31",
            "--monthly-rent",
            "800",
            "--deposit",
            "1600",
        )
        == 0
    )
    assert (
        run(
            db,
            *actor,
            "tenancy",
            "activate",
            "TEN0001",
            "--deposit-paid",
            "1600",
            "--on",
            "2024-03-25",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--json", *actor, "tenancy", "charge", "TEN0001", "--on", "2024-05-15")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["invoiced_now"]) == 2
    assert payload["rent_invoiced_cents"] == 160_000
    assert run(db, "tenancy", "units", "--on", "2024-05-15") == 0
    assert run(db, "tenancy", "list", "--status", "active") == 0
    assert run(db, "tenancy", "show", "TEN0001") == 0
    assert run(db, "tenancy", "due", "--on", "2024-06-15") == 0
    assert (
        run(
            db,
            "tenancy",
            "report",
            "--from",
            "2024-01-01",
            "--to",
            "2024-12-31",
        )
        == 0
    )
