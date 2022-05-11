import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_crew import plan_train
from test_store_cli import run
from test_trains import ready_passenger

from whistlepost import line
from whistlepost.store import Store


def test_pass_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        line.add_station(store, ACTOR, code="ALP", name="Alport", milepost_m=0)
        line.add_station(store, ACTOR, code="BEX", name="Bexhill Road", milepost_m=6400)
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
        ready_passenger(store)
        plan_train(store)
    capsys.readouterr()
    base = ["--json", "--actor", ACTOR, "pass"]
    assert (
        run(
            db,
            *base,
            "type-add",
            "AD-ZONE",
            "Adult zone 30",
            "--category",
            "adult",
            "--days",
            "30",
            "--price",
            "90.00",
            "--replacement-fee",
            "10.00",
            "--admin-fee",
            "5.00",
            "--zone-from",
            "ALP",
            "--zone-to",
            "BEX",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["pass_type"]["zone_to"] == "BEX"
    assert (
        run(
            db,
            *base,
            "issue",
            "--type",
            "AD-ZONE",
            "--holder",
            "Sam Season",
            "--from",
            "2026-06-06",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["pass"]["code"] == "PAS0001"
    assert payload["pass"]["valid_to"] == "2026-07-05"
    # Whole service leaves the zone: negative answer, exit 1.
    assert run(db, *base, "use", "PAS0001", "2A01", "--on", "2026-06-06") == 1
    capsys.readouterr()
    assert (
        run(
            db,
            *base,
            "use",
            "PAS0001",
            "2A01",
            "--on",
            "2026-06-06",
            "--board",
            "ALP",
            "--alight",
            "BEX",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "pass", "uses", "PAS0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["uses"][0]["service"] == "2A01"
    assert (
        run(db, *base, "block", "PAS0001", "--reason", "lost", "--on", "2026-06-07")
        == 0
    )
    capsys.readouterr()
    assert run(db, *base, "replace", "PAS0001", "--on", "2026-06-07") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pass"]["code"] == "PAS0002"
    assert payload["pass"]["replacement_fee_charged_cents"] == 1000
    assert run(db, "--json", "pass", "expiring", "--on", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["expiring_count"] == 1
    assert run(db, *base, "surrender", "PAS0002", "--on", "2026-06-21") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pass"]["unused_days"] == 14
    assert payload["pass"]["refund_cents"] == 9000 * 14 // 30 - 500
    assert (
        run(
            db,
            "--json",
            "pass",
            "report",
            "--from",
            "2026-06-01",
            "--to",
            "2026-06-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["revenue_cents"] == 9000 + 1000 - (9000 * 14 // 30 - 500)
    # Human rendering and a missing actor (exit 2).
    assert run(db, "pass", "list") == 0
    assert "PAS0001" in capsys.readouterr().out
    assert run(db, "--json", "pass", "sweep", "--on", "2026-08-01") == 2
    capsys.readouterr()
