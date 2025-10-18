"""CLI surface for the board pack."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_boardpack import seed
from test_store_cli import run

from whistlepost.store import Store

ACTOR = ["--actor", "A. Signalman"]


def test_board_pack_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        seed(store)
    code = run(
        db,
        "--json",
        *ACTOR,
        "board",
        "pack",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-30",
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["headline"]["income_cents"] == 108300
    assert payload["sections"]["operations"]["services_ran"] == 2


def test_board_pack_bad_period(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    code = run(
        db,
        "--json",
        *ACTOR,
        "board",
        "pack",
        "--from",
        "2026-06-30",
        "--to",
        "2026-06-01",
    )
    assert code == 2
    capsys.readouterr()
