"""Structured logging: opt-in JSON lines mirroring the audit trail."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from whistlepost import structured_logging
from whistlepost.cli import main


@pytest.fixture(autouse=True)
def _reset_logging() -> None:
    structured_logging._configured_for = None
    yield
    structured_logging._configured_for = None
    os.environ.pop("WHISTLEPOST_LOG", None)
    structured_logging.configure_logging()


def test_no_log_env_writes_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WHISTLEPOST_LOG", raising=False)
    db = tmp_path / "line.db"
    assert main(["--db", str(db), "init"]) == 0
    assert list(tmp_path.glob("*.log")) == []


def test_mutations_and_refusals_are_json_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "whistlepost.log"
    monkeypatch.setenv("WHISTLEPOST_LOG", str(log))
    db = tmp_path / "line.db"
    assert main(["--db", str(db), "init"]) == 0
    assert (
        main(
            [
                "--db",
                str(db),
                "--actor",
                "Ada Admin",
                "station",
                "add",
                "ALP",
                "Alport",
                "--milepost-km",
                "0",
            ]
        )
        == 0
    )
    # A refused command is logged with its stable error code.
    assert main(["--db", str(db), "station", "show", "ZZZ"]) == 2
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    mutations = [entry for entry in lines if entry["message"] == "mutation"]
    assert mutations
    assert mutations[-1]["actor"] == "Ada Admin"
    assert mutations[-1]["action"].startswith("station")
    assert mutations[-1]["level"] == "info"
    refusals = [entry for entry in lines if entry["level"] == "warning"]
    assert refusals and refusals[-1]["error_code"]
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
