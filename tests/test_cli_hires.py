import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_hire_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert run(db, *actor, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    assert (
        run(
            db,
            *actor,
            "locomotive",
            "add",
            "7802",
            "--kind",
            "steam",
            "--wheel-arrangement",
            "2-6-0",
            "--weight-t",
            "52",
            "--max-trailing-t",
            "240",
            "--max-speed",
            "60",
            "--tractive-effort-kn",
            "85",
            "--boiler-cert",
            "2025-03-31",
            "--exam-due",
            "2024-12-01",
            "--home",
            "ALP",
        )
        == 0
    )
    assert (
        run(
            db,
            *actor,
            "customer",
            "add",
            "Neighbour Railway",
            "--kind",
            "organisation",
            "--code",
            "NBRLY",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "--json",
            "hire",
            "book",
            "7802",
            "--customer",
            "NBRLY",
            "--direction",
            "out",
            "--from",
            "2024-07-01",
            "--to",
            "2024-07-10",
            "--daily-rate",
            "850.00",
            "--transport",
            "1200.00",
        )
        == 0
    )
    view = json.loads(capsys.readouterr().out)
    assert view["code"] == "HIR0001"
    assert view["booked_total_cents"] == 970_000
    assert run(db, *actor, "hire", "arrive", "HIR0001", "--on", "2024-07-01") == 0
    capsys.readouterr()
    assert (
        run(db, *actor, "--json", "hire", "return", "HIR0001", "--on", "2024-07-10")
        == 0
    )
    view = json.loads(capsys.readouterr().out)
    assert view["billed_cents"] == 970_000
    assert view["invoice"] is not None
    assert run(db, "--json", "hire", "list", "--status", "returned") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    assert run(db, "--json", "hire", "show", "HIR0001") == 0
    assert json.loads(capsys.readouterr().out)["steaming_days"] == 0
    assert (
        run(
            db, "--json", "hire", "report", "--from", "2024-07-01", "--to", "2024-07-31"
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["billed_cents"] == 970_000
