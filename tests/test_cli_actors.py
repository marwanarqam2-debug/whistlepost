"""CLI surface for the actor registry."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_store_cli import run

ADMIN = ["--actor", "Ada Admin"]


def test_actor_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()

    # Bootstrap: the first actor registers herself as admin.
    code = run(
        db,
        "--json",
        *ADMIN,
        "actor",
        "add",
        "Ada Admin",
        "--role",
        "admin",
        "--on",
        "2026-01-05",
    )
    assert code == 0
    admin = json.loads(capsys.readouterr().out)
    assert admin["code"] == "ACT0001"

    code = run(
        db,
        "--json",
        *ADMIN,
        "actor",
        "add",
        "Ollie Operator",
        "--role",
        "operator",
    )
    assert code == 0
    capsys.readouterr()

    # A stranger's write is now refused with the authorisation code.
    code = run(
        db,
        "--json",
        "--actor",
        "Mallory",
        "station",
        "add",
        "ALP",
        "Alport",
        "--milepost-km",
        "0",
    )
    assert code == 1
    error = json.loads(capsys.readouterr().out)
    assert error["error"] == "not_authorized"

    # The operator writes fine; the admin suspends and reinstates.
    code = run(
        db,
        "--actor",
        "Ollie Operator",
        "station",
        "add",
        "ALP",
        "Alport",
        "--milepost-km",
        "0",
    )
    assert code == 0
    capsys.readouterr()
    code = run(
        db,
        *ADMIN,
        "actor",
        "suspend",
        "ACT0002",
        "--reason",
        "on leave",
    )
    assert code == 0
    capsys.readouterr()
    code = run(
        db,
        "--actor",
        "Ollie Operator",
        "station",
        "add",
        "BEX",
        "Bexhill Road",
        "--milepost-km",
        "6.4",
    )
    assert code == 1
    capsys.readouterr()
    assert run(db, *ADMIN, "actor", "reinstate", "ACT0002") == 0
    capsys.readouterr()

    code = run(db, "--json", "actor", "list")
    assert code == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["count"] == 2

    code = run(db, "--json", "actor", "show", "ACT0002")
    assert code == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["name"] == "Ollie Operator"
    assert shown["audit_entries"] >= 1

    code = run(db, "--json", "actor", "report", "--on", "2026-01-06")
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["enforced"] is True
    assert report["active_admins"] == 1
