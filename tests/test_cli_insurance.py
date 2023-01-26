import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_insurance_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
            "Heritage Mutual",
            "--kind",
            "organisation",
            "--code",
            "HMUT",
        )
        == 0
    )
    assert (
        run(
            db,
            *actor,
            "insurance",
            "quote",
            "--insurer",
            "HMUT",
            "--kind",
            "public_liability",
            "--from",
            "2026-01-01",
            "--to",
            "2026-12-31",
            "--sum-insured",
            "5000000",
            "--premium",
            "12000",
            "--excess",
            "2500",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "insurance",
            "check",
            "--kind",
            "public_liability",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["covered"] is False
    assert (
        run(
            db,
            *actor,
            "insurance",
            "activate",
            "POL0001",
            "--paid",
            "12000",
            "--on",
            "2026-01-02",
        )
        == 0
    )
    assert (
        run(
            db,
            *actor,
            "insurance",
            "claim",
            "POL0001",
            "--occurred",
            "2026-06-06",
            "--reported",
            "2026-06-09",
            "--description",
            "Visitor tripped on the platform",
            "--amount",
            "40000",
        )
        == 0
    )
    assert run(db, *actor, "insurance", "approve", "CLM0001", "--amount", "40000") == 0
    capsys.readouterr()
    assert run(db, "--json", "insurance", "claims", "--status", "approved") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["claims"][0]["payable_cents"] == 3_750_000
    assert run(db, *actor, "insurance", "pay", "CLM0001") == 0
    assert run(db, "insurance", "list", "--status", "active") == 0
    assert run(db, "insurance", "show", "POL0001") == 0
    assert run(db, "insurance", "due", "--on", "2026-12-01") == 0
    assert (
        run(
            db,
            "insurance",
            "report",
            "--from",
            "2026-01-01",
            "--to",
            "2026-12-31",
        )
        == 0
    )
