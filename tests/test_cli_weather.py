import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_weather_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill", "--milepost-km", "6.4"),
        (
            "section",
            "add",
            "S1",
            "ALP",
            "BEX",
            "--length-km",
            "6.4",
            "--speed-limit",
            "40",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0
    # Fog without a visibility figure is unusable input.
    assert (
        run(
            db,
            "--actor",
            "A",
            "weather",
            "observe",
            "--condition",
            "fog",
            "--date",
            "2026-06-06",
            "--time",
            "07:00",
            "--section",
            "S1",
        )
        == 2
    )
    assert (
        run(
            db,
            "--actor",
            "A",
            "weather",
            "observe",
            "--condition",
            "fog",
            "--date",
            "2026-06-06",
            "--time",
            "07:00",
            "--section",
            "S1",
            "--visibility",
            "120",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "--actor",
            "A",
            "weather",
            "impose",
            "--observation",
            "WX0001",
            "--from",
            "2026-06-06",
            "--from-time",
            "07:00",
            "--to",
            "2026-06-06",
            "--to-time",
            "12:00",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["restriction"]["code"] == "WR0001"
    assert payload["restriction"]["max_speed_kmh"] == 15
    assert run(db, "weather", "restrictions", "--status", "imposed") == 0
    assert run(db, "weather", "show", "WR0001") == 0
    assert run(db, "weather", "observations", "--condition", "fog") == 0
    assert (
        run(
            db,
            "--actor",
            "A",
            "weather",
            "lift",
            "WR0001",
            "--date",
            "2026-06-06",
            "--time",
            "11:00",
            "--reason",
            "fog burned off",
        )
        == 0
    )
    assert (
        run(db, "weather", "report", "--from", "2026-06-06", "--to", "2026-06-06") == 0
    )
