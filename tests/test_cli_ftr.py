import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_ftr_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    actor = ["--actor", "A. Signalman"]
    assert (
        run(
            db,
            *actor,
            "station",
            "add",
            "ALP",
            "Alport",
            "--milepost-km",
            "0",
            "--loop",
        )
        == 0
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
    assert (
        run(db, *actor, "person", "add", "FT01", "Fay Fitter", "--kind", "staff") == 0
    )
    assert (
        run(
            db,
            *actor,
            "person",
            "competency",
            "FT01",
            "fitter",
            "--assessed",
            "2025-01-01",
            "--expires",
            "2027-01-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "ftr", "checklist", "steam") == 0
    checklist = json.loads(capsys.readouterr().out)
    assert "safety_valves" in checklist["safety_items"]
    assert run(db, "ftr", "checklist", "hovercraft") == 2
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "--json",
            "ftr",
            "exam",
            "--locomotive",
            "7802",
            "--by",
            "FT01",
            "--on",
            "2026-06-06",
            "--item",
            "lamps=attention",
            "--note",
            "lamps=one lamp glass cracked",
        )
        == 0
    )
    view = json.loads(capsys.readouterr().out)
    assert view["result"] == "conditional"
    assert (
        run(db, "--json", "ftr", "check", "--locomotive", "7802", "--on", "2026-06-06")
        == 0
    )
    assert json.loads(capsys.readouterr().out)["covered"] is True
    assert run(db, "--json", "ftr", "due", "--on", "2026-06-07") == 0
    due = json.loads(capsys.readouterr().out)
    assert due["count"] == 0  # stored, not operational
    assert run(db, "--json", "ftr", "list", "--result", "conditional") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    assert (
        run(db, "--json", "ftr", "report", "--from", "2026-06-01", "--to", "2026-06-30")
        == 0
    )
    assert json.loads(capsys.readouterr().out)["exams"] == 1
    assert (
        run(
            db,
            *actor,
            "ftr",
            "exam",
            "--locomotive",
            "7802",
            "--by",
            "FT01",
            "--item",
            "brakes",
        )
        == 2
    )
