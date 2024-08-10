"""CLI surface for crew fatigue."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_fatigue import _driver_week
from test_store_cli import run

from whistlepost.store import Store


def test_fatigue_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        from whistlepost import line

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
            length_m=5400,
            gradient_denominator=90,
            speed_limit_kmh=40,
        )
        _driver_week(store)

    code = run(
        db,
        "--json",
        "fatigue",
        "report",
        "--from",
        "2024-06-01",
        "--to",
        "2024-06-30",
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["flagged"] == ["DR01"]
    assert report["people"][0]["longest_consecutive_days"] == 7

    code = run(
        db,
        "--json",
        "fatigue",
        "person",
        "DR01",
        "--from",
        "2024-06-01",
        "--to",
        "2024-06-30",
    )
    assert code == 0
    detail = json.loads(capsys.readouterr().out)
    assert len(detail["turns"]) == 7
    assert detail["turns"][1]["rest_before_minutes"] == 23 * 60
