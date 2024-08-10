import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_medical_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert run(db, *actor, "person", "add", "DR01", "Jo Driver") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "medical",
            "status",
            "DR01",
            "--role",
            "driver",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["fit"] is False
    assert (
        run(
            db,
            *actor,
            "medical",
            "record",
            "DR01",
            "--kind",
            "initial",
            "--examiner",
            "Dr E. Sight",
            "--examined",
            "2024-01-10",
            "--result",
            "fit_with_restrictions",
            "--restriction",
            "glasses",
            "--valid-months",
            "12",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "medical",
            "status",
            "DR01",
            "--role",
            "driver",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["fit"] is True
    assert payload["restrictions"] == ["glasses"]
    assert run(db, "medical", "list", "--person", "DR01") == 0
    assert run(db, "medical", "due", "--on", "2024-06-06") == 0
    assert (
        run(
            db,
            "medical",
            "report",
            "--from",
            "2024-01-01",
            "--to",
            "2024-12-31",
        )
        == 0
    )
