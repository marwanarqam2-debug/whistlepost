import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_turntable_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("person", "add", "FIT01", "Fred Fitter"),
        ("person", "add", "SHU01", "Shona Shunter"),
        (
            "person",
            "competency",
            "SHU01",
            "shunter",
            "--assessed",
            "2024-01-01",
            "--expires",
            "2025-01-01",
        ),
        (
            "locomotive",
            "add",
            "7802",
            "--kind",
            "steam",
            "--wheel-arrangement",
            "4-6-0",
            "--weight-t",
            "72",
            "--max-trailing-t",
            "300",
            "--max-speed",
            "60",
            "--tractive-effort-kn",
            "120",
            "--boiler-cert",
            "2025-01-01",
            "--exam-due",
            "2025-01-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "turntable",
            "add",
            "TT-ALP",
            "--station",
            "ALP",
            "--drive",
            "manual",
            "--deck-length-mm",
            "19000",
            "--capacity-t",
            "80",
            "--built-year",
            "1911",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # An uninspected table turns nothing.
    assert (
        run(
            db,
            "--actor",
            "A",
            "turntable",
            "turn",
            "TT-ALP",
            "--loco",
            "7802",
            "--operator",
            "SHU01",
            "--length-mm",
            "18200",
            "--wind-kmh",
            "10",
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
            "turntable",
            "inspect",
            "TT-ALP",
            "--by",
            "FIT01",
            "--verdict",
            "pass",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # Too long as presented, then a gale on a hand-pushed deck.
    for length, wind in (("19400", "10"), ("18200", "55")):
        assert (
            run(
                db,
                "--actor",
                "A",
                "turntable",
                "turn",
                "TT-ALP",
                "--loco",
                "7802",
                "--operator",
                "SHU01",
                "--length-mm",
                length,
                "--wind-kmh",
                wind,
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
            "--json",
            "turntable",
            "turn",
            "TT-ALP",
            "--loco",
            "7802",
            "--operator",
            "SHU01",
            "--length-mm",
            "18200",
            "--wind-kmh",
            "10",
            "--from-road",
            "arrival",
            "--to-road",
            "shed road 2",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["movement"]["clearance_mm"] == 800
    assert payload["fit"] is True
    # Lockout blocks turning until released.
    assert (
        run(
            db,
            "--actor",
            "A",
            "--json",
            "turntable",
            "lockout",
            "TT-ALP",
            "--by",
            "FIT01",
            "--reason",
            "pit drained for centre bearing renewal",
            "--on",
            "2024-06-07",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    lockout_code = payload["lockout"]["code"]
    assert payload["fit"] is False
    assert run(db, "--json", "turntable", "due", "--on", "2024-06-07") == 0
    payload = json.loads(capsys.readouterr().out)
    assert [entry["table"] for entry in payload["active_lockouts"]] == ["TT-ALP"]
    assert (
        run(
            db,
            "--actor",
            "A",
            "turntable",
            "release",
            lockout_code,
            "--by",
            "FIT01",
            "--on",
            "2024-06-08",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "turntable", "report", "--on", "2024-06-08") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tables"] == 1
    assert payload["movements"] == 1
    assert payload["busiest_table"] == "TT-ALP"
    assert payload["locked_out"] == 0
