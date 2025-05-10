import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_patrol_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    setup = (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4"),
        ("section", "add", "S1", "ALP", "BEX", "--length-km", "6.4"),
        ("person", "add", "EX01", "Eve Examiner"),
        (
            "person",
            "competency",
            "EX01",
            "structures_examiner",
            "--assessed",
            "2026-01-01",
            "--expires",
            "2027-01-01",
        ),
        ("person", "add", "SH01", "Sid Shunter"),
        (
            "person",
            "competency",
            "SH01",
            "shunter",
            "--assessed",
            "2026-01-01",
            "--expires",
            "2027-01-01",
        ),
    )
    for args in setup:
        assert run(db, *actor, *args) == 0, args
    capsys.readouterr()

    # Mutations need an actor.
    assert (
        run(
            db,
            "patrol",
            "route-add",
            "--name",
            "Alport boundary",
            "--section",
            "S1",
            "--from-m",
            "0",
            "--to-m",
            "6400",
            "--frequency",
            "weekly",
            "--anchor",
            "2026-06-06",
            "--on",
            "2026-06-01",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "patrol",
            "route-add",
            "--name",
            "Alport boundary",
            "--section",
            "S1",
            "--from-m",
            "0",
            "--to-m",
            "6400",
            "--frequency",
            "weekly",
            "--anchor",
            "2026-06-06",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "PRTE0001"
    assert payload["expected_minutes"] == 128
    assert payload["next_due_on"] == "2026-06-06"

    assert (
        run(
            db,
            "--json",
            "patrol",
            "due-dates",
            "PRTE0001",
            "--from",
            "2026-06-01",
            "--to",
            "2026-06-27",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 4
    assert payload["due_dates"][0] == "2026-06-06"

    assert (
        run(
            db,
            "--json",
            *actor,
            "patrol",
            "plan",
            "PRTE0001",
            "--person",
            "EX01",
            "--from",
            "2026-06-06",
            "--to",
            "2026-06-13",
            "--start",
            "09:00",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["scheduled"] == ["PTRL0001", "PTRL0002"]

    # The second patrol is lost to a storm; rain would not excuse it.
    assert (
        run(
            db,
            *actor,
            "patrol",
            "cancel",
            "PTRL0002",
            "--reason",
            "wet",
            "--weather",
            "rain",
            "--on",
            "2026-06-13",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "patrol",
            "cancel",
            "PTRL0002",
            "--reason",
            "storm brought a tree down",
            "--weather",
            "storm",
            "--on",
            "2026-06-13",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["status"] == "cancelled"

    assert (
        run(
            db,
            "--json",
            *actor,
            "patrol",
            "complete",
            "PTRL0001",
            "--actual-start",
            "09:05",
            "--actual-end",
            "11:20",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    assert payload["coverage_pct"] == 100.0
    assert payload["route_next_due_on"] == "2026-06-13"

    # A fence breach understated as minor is unusable input.
    assert (
        run(
            db,
            *actor,
            "patrol",
            "finding-add",
            "PTRL0001",
            "--kind",
            "fence_breach",
            "--chainage",
            "1200",
            "--severity",
            "minor",
            "--description",
            "gap",
            "--on",
            "2026-06-06",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "patrol",
            "finding-add",
            "PTRL0001",
            "--kind",
            "fence_breach",
            "--chainage",
            "1200",
            "--severity",
            "major",
            "--description",
            "two posts down",
            "--station",
            "ALP",
            "--owner",
            "SH01",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "PFND0001"
    assert payload["action"]["code"] == "PACT0001"
    assert payload["action"]["due_on"] == "2026-06-20"

    assert (
        run(db, "--json", "patrol", "actions", "--status", "open", "--on", "2026-06-06")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(
            db,
            "--json",
            *actor,
            "patrol",
            "action-close",
            "PACT0001",
            "--evidence",
            "posts replaced",
            "--on",
            "2026-06-18",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "closed"
    assert payload["closed_late_days"] == 0

    assert run(db, "--json", "patrol", "list", "--on", "2026-06-18") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 2
    assert run(db, "--json", "patrol", "show", "PTRL0001", "--on", "2026-06-18") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["finding_rows"][0]["code"] == "PFND0001"
    assert run(db, "--json", "patrol", "routes", "--on", "2026-06-18") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["routes"][0]["overdue"] is True
    assert run(db, "--json", "patrol", "due", "--on", "2026-06-18") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["routes_overdue"] == ["PRTE0001"]
    assert run(db, "--json", "patrol", "report", "--on", "2026-06-18") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["metres_walked"] == 6400
    assert payload["actions_closed"] == 1
    route = payload["compliance_by_route"][0]
    assert route["due_count"] == 2 and route["compliance_pct"] == 50.0
