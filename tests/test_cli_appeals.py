import json
from pathlib import Path

import pytest
from conftest import ACTOR
from test_store_cli import run

from whistlepost.store import Store


def test_appeal_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True):
        pass
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "--json",
            "appeal",
            "create",
            "BOILER",
            "No. 3 boiler overhaul",
            "--purpose",
            "locomotive",
            "--target",
            "1000",
            "--opens",
            "2026-01-01",
            "--closes",
            "2026-06-30",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--actor", ACTOR, "appeal", "open", "BOILER", "--on", "2026-01-01") == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "--json",
            "appeal",
            "pledge",
            "BOILER",
            "--donor",
            "A. Donor",
            "--amount",
            "800",
            "--gift-aid",
            "--on",
            "2026-01-02",
        )
        == 0
    )
    pledge = json.loads(capsys.readouterr().out)
    assert pledge["code"] == "PLG0001"
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "appeal",
            "pay",
            "PLG0001",
            "--amount",
            "800",
            "--method",
            "card",
            "--on",
            "2026-01-03",
        )
        == 0
    )
    capsys.readouterr()
    # 800 paid + 200 Gift Aid reclaim = 1000 target.
    assert (
        run(
            db,
            "--actor",
            ACTOR,
            "--json",
            "appeal",
            "close",
            "BOILER",
            "--on",
            "2026-02-01",
        )
        == 0
    )
    closed = json.loads(capsys.readouterr().out)
    assert closed["status"] == "succeeded"
    assert run(db, "--json", "appeal", "show", "BOILER") == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["raised_cents"] == 100_000
    assert run(db, "--json", "appeal", "list") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "appeal",
            "report",
            "--from",
            "2026-01-01",
            "--to",
            "2026-12-31",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["succeeded"] == 1
