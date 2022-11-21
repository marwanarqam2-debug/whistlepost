import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_store_cli import run

from whistlepost import line
from whistlepost.store import Store


def test_crossing_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        line.add_station(store, ACTOR, code="BEX", name="Bexhill Road", milepost_m=6400)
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
        qualified(store, "SG01", "signalman", sections=("S1",))
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "--json",
            "crossing",
            "add",
            "LC1",
            "Mill Lane",
            "--section",
            "S1",
            "--milepost-km",
            "3.2",
            "--road",
            "Mill Lane",
            "--on",
            "2026-01-01",
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["code"] == "LC1"
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "--json",
            "crossing",
            "fault",
            "LC1",
            "--category",
            "barriers",
            "--severity",
            "stop",
            "--description",
            "machine dead",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    fault = json.loads(capsys.readouterr().out)
    assert fault["code"] == "XFL0001"
    assert run(db, "--json", "crossing", "check", "S1", "--on", "2026-06-06") == 0
    check = json.loads(capsys.readouterr().out)
    assert check["clear_to_run"] is False
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "crossing",
            "clear",
            "XFL0001",
            "--by",
            "SG01",
            "--remedy",
            "new motor",
            "--on",
            "2026-06-07",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "crossing",
            "inspect",
            "LC1",
            "--inspector",
            "SG01",
            "--result",
            "pass",
            "--on",
            "2026-06-07",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "crossing", "list", "--section", "S1") == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["count"] == 1
    assert (
        run(
            db,
            "--json",
            "crossing",
            "report",
            "--from",
            "2026-01-01",
            "--to",
            "2026-12-31",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["stop_faults"] == 1
    assert run(db, "--json", "crossing", "due", "--on", "2026-06-08") == 0
    capsys.readouterr()
