import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_overhaul_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert (
        run(db, *actor, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    )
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
            "2027-03-31",
            "--exam-due",
            "2026-12-01",
            "--home",
            "ALP",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "--json",
            "overhaul",
            "create",
            "--locomotive",
            "7802",
            "--title",
            "Ten-year boiler overhaul",
            "--kind",
            "boiler",
            "--budget",
            "45000.00",
            "--target",
            "2027-03-31",
        )
        == 0
    )
    view = json.loads(capsys.readouterr().out)
    assert view["code"] == "OVP0001"
    assert view["budget_cents"] == 4_500_000
    assert (
        run(
            db,
            *actor,
            "overhaul",
            "milestone",
            "OVP0001",
            "--title",
            "Boiler out",
            "--weight",
            "100",
        )
        == 0
    )
    assert (
        run(db, *actor, "overhaul", "status", "OVP0001", "active", "--on", "2026-06-06")
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "--json",
            "overhaul",
            "cost",
            "OVP0001",
            "--category",
            "materials",
            "--description",
            "new tubes",
            "--amount",
            "1200.50",
            "--on",
            "2026-06-07",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["spent_cents"] == 120_050
    assert run(db, "--json", "overhaul", "show", "OVP0001") == 0
    shown = json.loads(capsys.readouterr().out)
    milestone_id = shown["milestone_list"][0]["id"]
    assert (
        run(
            db,
            *actor,
            "overhaul",
            "milestone-status",
            str(milestone_id),
            "done",
            "--on",
            "2026-07-01",
        )
        == 0
    )
    assert (
        run(
            db,
            *actor,
            "overhaul",
            "status",
            "OVP0001",
            "completed",
            "--on",
            "2026-08-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "overhaul", "list", "--status", "completed") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    assert run(db, "--json", "overhaul", "report", "--on", "2026-08-02") == 0
    assert json.loads(capsys.readouterr().out)["completed"] == 1
