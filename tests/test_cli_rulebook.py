"""CLI surface for rule book amendments."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_rulebook import world
from test_store_cli import run

from whistlepost.store import Store

AUTH = ["--actor", "A. Signalman"]


def test_rulebook_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        world(store)
    code = run(
        db,
        "--json",
        *AUTH,
        "rulebook",
        "amendment",
        "add",
        "Token exchange at Bexhill Road",
        "--section",
        "3.4",
        "--summary",
        "Stop at the instrument.",
        "--role",
        "driver",
        "--role",
        "guard",
        "--on",
        "2026-06-01",
    )
    assert code == 0
    amendment = json.loads(capsys.readouterr().out)
    assert amendment["code"] == "RULE0001"
    assert amendment["status"] == "draft"

    code = run(
        db,
        "--json",
        *AUTH,
        "rulebook",
        "amendment",
        "issue",
        "RULE0001",
        "--effective",
        "2026-06-15",
        "--on",
        "2026-06-01",
    )
    assert code == 0
    issued = json.loads(capsys.readouterr().out)
    assert issued["outstanding"] == ["DRV1", "DRV2", "GRD1"]

    code = run(
        db,
        "--json",
        *AUTH,
        "rulebook",
        "ack",
        "RULE0001",
        "--person",
        "DRV1",
        "--on",
        "2026-06-02",
    )
    assert code == 0
    acked = json.loads(capsys.readouterr().out)
    assert acked["outstanding"] == ["DRV2", "GRD1"]

    code = run(db, "--json", "rulebook", "report", "--on", "2026-06-16")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["in_force_with_outstanding"][0]["code"] == "RULE0001"


def test_rulebook_cli_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        world(store)
    code = run(db, "--json", "rulebook", "amendment", "show", "RULE9999")
    assert code == 2
    capsys.readouterr()
