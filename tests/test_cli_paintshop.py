import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_paintshop_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert (
        run(
            db,
            *actor,
            "vehicle",
            "add",
            "1001",
            "--kind",
            "carriage",
            "--weight-t",
            "30",
            "--length-m",
            "17",
            "--brake",
            "vacuum",
            "--exam-due",
            "2027-01-01",
            "--seats",
            "64",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "paintshop",
            "livery-add",
            "CRIM",
            "--name",
            "Crimson lake",
            "--era",
            "BR 1956",
            "--body-colour",
            "crimson",
            "--lining-colour",
            "cream",
            "--roof-colour",
            "grey",
            "--underframe-colour",
            "black",
            "--signwriting",
            "ALPORT RAILWAY",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "active"
    assert (
        run(
            db,
            "--json",
            *actor,
            "paintshop",
            "batch-add",
            "TOP1",
            "--colour",
            "crimson",
            "--paint-type",
            "topcoat",
            "--supplier",
            "Heritage Paints",
            "--received-on",
            "2026-03-01",
            "--shelf-life-months",
            "12",
            "--volume-ml",
            "5000",
            "--cost",
            "120.00",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["expires_on"] == "2027-03-01"
    assert payload["cost_cents"] == 12000
    assert (
        run(
            db,
            *actor,
            "paintshop",
            "booth-add",
            "BAY1",
            "--name",
            "Paint bay",
            "--length-m",
            "20",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "paintshop",
            "job-add",
            "JOB1",
            "--livery",
            "CRIM",
            "--job-type",
            "touch_up",
            "--vehicle",
            "1001",
            "--planned-start",
            "2026-04-01",
            "--planned-finish",
            "2026-04-30",
            "--estimated-cost",
            "2500.00",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "planned"
    assert payload["stages_total"] == 4
    # A second live job for the same carriage is a conflict (exit 1).
    assert (
        run(
            db,
            *actor,
            "paintshop",
            "job-add",
            "JOB2",
            "--livery",
            "CRIM",
            "--job-type",
            "touch_up",
            "--vehicle",
            "1001",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "paintshop",
            "booth-book",
            "BAY1",
            "JOB1",
            "--from",
            "2026-04-06",
            "--to",
            "2026-04-17",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "booked"
    for stage, day in (("prep", "2026-04-06"), ("undercoat", "2026-04-07")):
        assert (
            run(db, *actor, "paintshop", "stage-start", "JOB1", stage, "--on", day) == 0
        )
        assert (
            run(
                db,
                *actor,
                "paintshop",
                "stage-done",
                "JOB1",
                stage,
                "--done-by",
                "Painter",
                "--on",
                day,
            )
            == 0
        )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "paintshop",
            "stage-start",
            "JOB1",
            "topcoat",
            "--on",
            "2026-04-08",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["current_stage"] == "topcoat"
    assert (
        run(
            db,
            "--json",
            *actor,
            "paintshop",
            "use-batch",
            "JOB1",
            "TOP1",
            "--stage",
            "topcoat",
            "--volume-ml",
            "2500",
            "--used-by",
            "Painter",
            "--on",
            "2026-04-08",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["remaining_ml"] == 2500
    assert (
        run(
            db,
            *actor,
            "paintshop",
            "stage-done",
            "JOB1",
            "topcoat",
            "--on",
            "2026-04-09",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", *actor, "paintshop", "hold", "JOB1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "on_hold"
    # Stage work waits while the job is held (exit 1).
    assert (
        run(db, *actor, "paintshop", "stage-start", "JOB1", "qc", "--on", "2026-04-10")
        == 1
    )
    capsys.readouterr()
    assert run(db, "--json", *actor, "paintshop", "resume", "JOB1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "in_progress"
    assert (
        run(db, *actor, "paintshop", "stage-start", "JOB1", "qc", "--on", "2026-04-10")
        == 0
    )
    assert (
        run(
            db,
            *actor,
            "paintshop",
            "stage-done",
            "JOB1",
            "qc",
            "--done-by",
            "Inspector",
            "--on",
            "2026-04-10",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "paintshop",
            "complete",
            "JOB1",
            "--signed-off-by",
            "C&W Foreman",
            "--on",
            "2026-04-10",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    assert payload["bookings"][0]["status"] == "completed"
    assert run(db, "--json", "paintshop", "show", "JOB1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert [s["stage"] for s in payload["stages"]] == [
        "prep",
        "undercoat",
        "topcoat",
        "qc",
    ]
    assert payload["batch_uses"][0]["volume_ml"] == 2500
    assert run(db, "--json", "paintshop", "liveries") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    assert run(db, "--json", "paintshop", "batches", "--paint-type", "topcoat") == 0
    assert json.loads(capsys.readouterr().out)["batches"][0]["remaining_ml"] == 2500
    assert run(db, "--json", "paintshop", "booths") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    assert run(db, "--json", "paintshop", "jobs", "--status", "completed") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(
            db,
            "--json",
            "paintshop",
            "report",
            "--from",
            "2026-04-01",
            "--to",
            "2026-04-30",
            "--within-days",
            "30",
            "--on",
            "2026-04-10",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["jobs_by_status"] == {"completed": 1}
    assert payload["paint_used_ml"] == 2500
    assert payload["paint_cost_cents"] == 6000
