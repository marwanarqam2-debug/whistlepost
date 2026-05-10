"""CLI surface for timetable robustness."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_store_cli import run
from test_trains import plan, ready_passenger

from whistlepost import line
from whistlepost.store import Store


def test_robustness_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(
            store,
            "A. Signalman",
            code="ALP",
            name="Alport",
            milepost_m=0,
            has_loop=True,
            has_water=True,
            has_coal=True,
        )
        line.add_station(
            store,
            "A. Signalman",
            code="BEX",
            name="Bexhill Road",
            milepost_m=6400,
            has_loop=True,
            has_water=True,
        )
        line.add_station(
            store,
            "A. Signalman",
            code="CIN",
            name="Cinderford",
            milepost_m=11800,
        )
        line.add_section(
            store,
            "A. Signalman",
            code="S1",
            from_station="ALP",
            to_station="BEX",
            length_m=6400,
            gradient_denominator=75,
            speed_limit_kmh=40,
        )
        line.add_section(
            store,
            "A. Signalman",
            code="S2",
            from_station="BEX",
            to_station="CIN",
            length_m=5500,
            gradient_denominator=50,
            speed_limit_kmh=25,
        )
        ready_passenger(store)
        plan(store, "2A01")  # ALP->CIN 09:00-09:35
        plan(
            store,
            "2A02",
            from_station="CIN",
            to_station="ALP",
            depart_min=600,
            arrive_min=635,
        )

    code = run(
        db,
        "--json",
        "robustness",
        "report",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-30",
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["services"] == 2
    assert report["average_slack_minutes"] == 12.2
    assert report["minimum_slack_minutes"] == 12.2
    assert report["tight_slack"] == []
    assert report["rows"][0]["turnaround_minutes"] == 25

    code = run(
        db,
        "--json",
        "robustness",
        "report",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-30",
        "--min-slack-minutes",
        "13",
        "--min-turnaround-minutes",
        "30",
    )
    assert code == 0
    stricter = json.loads(capsys.readouterr().out)
    assert len(stricter["tight_slack"]) == 2
    assert len(stricter["tight_turnarounds"]) == 1

    code = run(
        db,
        "--json",
        "robustness",
        "service",
        "2A01",
        "--on",
        "2026-06-06",
    )
    assert code == 0
    detail = json.loads(capsys.readouterr().out)
    assert detail["slack_minutes"] == 12.2
    assert detail["slack_percent"] == 34.9
    assert detail["section_detail"][0]["section"] == "S1"
    assert detail["section_detail"][0]["minimum_minutes"] == 9.6
    assert detail["section_detail"][1]["minimum_minutes"] == 13.2

    # A backwards window is unusable input.
    code = run(
        db,
        "--json",
        "robustness",
        "report",
        "--from",
        "2026-06-30",
        "--to",
        "2026-06-01",
    )
    assert code == 2
    capsys.readouterr()
