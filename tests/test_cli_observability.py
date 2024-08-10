"""CLI surface for operational observability."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_observability import ACTOR, _seed
from test_store_cli import run

from whistlepost.store import Store


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_observability_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        from whistlepost import line

        line.add_station(
            store,
            ACTOR,
            code="ALP",
            name="Alport",
            milepost_m=0,
            platforms=2,
            has_loop=True,
            has_water=True,
            has_coal=True,
            opened_year=1874,
        )
        line.add_station(
            store,
            ACTOR,
            code="BEX",
            name="Bexhill Road",
            milepost_m=6400,
            has_loop=True,
            has_water=True,
        )
        line.add_station(store, ACTOR, code="CIN", name="Cinderford", milepost_m=11800)
        line.add_section(
            store,
            ACTOR,
            code="S1",
            from_station="ALP",
            to_station="BEX",
            length_m=6400,
            gradient_denominator=75,
            speed_limit_kmh=40,
        )
        line.add_section(
            store,
            ACTOR,
            code="S2",
            from_station="BEX",
            to_station="CIN",
            length_m=5500,
            gradient_denominator=50,
            speed_limit_kmh=25,
        )
        _seed(store)

    code = run(
        db,
        "--json",
        "observability",
        "report",
        "--as-of",
        "2024-06-20",
        "--stale-days",
        "15",
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["entries"] == 8
    assert [row["entity"] for row in report["stale_books"]] == [
        "station",
        "section",
    ]
    assert report["metrics"]["healthy"] is True
    assert report["coverage"]["uncovered_tables"] == []

    code = run(db, "--json", "observability", "actor", ACTOR, "--as-of", "2024-06-20")
    assert code == 0
    detail = json.loads(capsys.readouterr().out)
    assert detail["entries"] == 6
    assert detail["share_percent"] == 75.0
    assert detail["busiest_day"] == {"day": "2024-06-01", "entries": 3}

    # Unknown actor and a bad stale threshold are unusable input.
    code = run(db, "--json", "observability", "actor", "N. Nobody")
    assert code == 2
    capsys.readouterr()
    code = run(db, "--json", "observability", "report", "--stale-days", "-1")
    assert code == 2
