import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_store_cli import run
from test_tickets import setup_train

from whistlepost import crew, line
from whistlepost.store import Store


def test_notice_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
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
        setup_train(store)
        qualified(store, "DR01", "driver")
        qualified(store, "FM01", "fireman")
        qualified(store, "GD01", "guard")
        for code, role in (("DR01", "driver"), ("FM01", "fireman"), ("GD01", "guard")):
            crew.assign_crew(
                store,
                ACTOR,
                service_ref="2A01",
                person_ref=code,
                role=role,
            )
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "notice",
            "create",
            "--title",
            "Speed restriction over Bexhill viaduct",
            "--body",
            "15 km/h until timbers renewed",
            "--from",
            "2026-05-30",
            "--to",
            "2026-06-27",
            "--category",
            "speed",
            "--severity",
            "safety_critical",
            "--section",
            "S1",
            "--roles",
            "driver,guard",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--actor", ACTOR, "notice", "issue", "WON0001", "--on", "2026-05-30")
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "notice", "readiness", "2A01", "--on", "2026-06-06") == 0
    readiness = json.loads(capsys.readouterr().out)
    assert readiness["ready"] is False
    assert len(readiness["problems"]) == 2
    for person in ("DR01", "GD01"):
        assert (
            run(
                db,
                "--actor",
                ACTOR,
                "notice",
                "ack",
                "WON0001",
                "--person",
                person,
                "--on",
                "2026-06-05",
            )
            == 0
        )
        capsys.readouterr()
    assert run(db, "--json", "notice", "readiness", "2A01", "--on", "2026-06-06") == 0
    assert json.loads(capsys.readouterr().out)["ready"] is True
    assert run(db, "--json", "notice", "outstanding", "DR01", "--on", "2026-06-06") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0
    assert run(db, "--json", "notice", "list", "--live-on", "2026-06-06") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    assert run(db, "--actor", ACTOR, "notice", "expire", "--on", "2026-06-28") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "notice",
            "report",
            "--from",
            "2026-01-01",
            "--to",
            "2026-12-31",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["by_status"] == {"expired": 1}
    assert report["acknowledgements"] == 2
