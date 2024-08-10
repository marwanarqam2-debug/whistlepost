import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_lifting_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("person", "add", "AP01", "Ann Appointed"),
        ("person", "add", "OP01", "Ollie Operator"),
        ("person", "add", "EX01", "Eve Examiner"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "lifting",
            "add",
            "CRANE-1",
            "--kind",
            "mobile_crane",
            "--station",
            "ALP",
            "--swl-kg",
            "20000",
            "--rated-radius-m",
            "3",
            "--max-radius-m",
            "20",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # Unexamined kit cannot be planned for a lift.
    assert (
        run(
            db,
            "--actor",
            "A",
            "lifting",
            "plan",
            "CRANE-1",
            "--load",
            "boiler barrel",
            "--load-kg",
            "9000",
            "--radius-m",
            "6",
            "--appointed",
            "AP01",
            "--operator",
            "OP01",
            "--plan-ref",
            "LP-1",
            "--on",
            "2024-06-06",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "lifting",
            "exam",
            "CRANE-1",
            "--by",
            "EX01",
            "--result",
            "pass",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # Over five tonnes without a written plan is unusable input.
    assert (
        run(
            db,
            "--actor",
            "A",
            "lifting",
            "plan",
            "CRANE-1",
            "--load",
            "boiler barrel",
            "--load-kg",
            "9000",
            "--radius-m",
            "6",
            "--appointed",
            "AP01",
            "--operator",
            "OP01",
            "--on",
            "2024-06-06",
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
            "lifting",
            "plan",
            "CRANE-1",
            "--load",
            "boiler barrel",
            "--load-kg",
            "9000",
            "--radius-m",
            "6",
            "--appointed",
            "AP01",
            "--operator",
            "OP01",
            "--plan-ref",
            "LP-1",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["derated_swl_kg"] == 10000
    assert payload["status"] == "planned"
    lift_code = payload["code"]
    assert (
        run(
            db,
            "--actor",
            "A",
            "lifting",
            "complete",
            lift_code,
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "lifting", "report", "--on", "2024-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["equipment"] == 1
    assert payload["lifts_completed"] == 1
    assert payload["kg_lifted"] == 9000
    assert run(db, "--json", "lifting", "due", "--on", "2024-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 0
