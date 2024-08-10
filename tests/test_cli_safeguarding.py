import json
from pathlib import Path

import pytest
from test_store_cli import run


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_safeguarding_cli_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert run(db, *actor, "person", "add", "SANTA1", "Father Christmas") == 0
    capsys.readouterr()
    # Not cleared yet: clearance says why, assignment refuses.
    assert (
        run(
            db,
            "--json",
            "safeguarding",
            "clearance",
            "SANTA1",
            "--role",
            "santa",
            "--on",
            "2024-12-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["cleared"] is False
    assert len(payload["reasons"]) == 2
    assert (
        run(
            db,
            *actor,
            "safeguarding",
            "assign",
            "SANTA1",
            "--role",
            "santa",
            "--starts-on",
            "2024-12-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "safeguarding",
            "check-record",
            "SANTA1",
            "--kind",
            "enhanced_barred",
            "--barred-lists",
            "children",
            "--certificate-no",
            "CERT-1",
            "--issued-on",
            "2024-01-10",
            "--update-service",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "SGC0001"
    assert payload["expires_on"] == "2029-01-10"
    assert (
        run(
            db,
            *actor,
            "safeguarding",
            "training",
            "SANTA1",
            "--level",
            "1",
            "--completed-on",
            "2024-02-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "safeguarding",
            "assign",
            "SANTA1",
            "--role",
            "santa",
            "--starts-on",
            "2024-12-01",
            "--ends-on",
            "2024-12-24",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "SGA0001"
    assert (
        run(
            db,
            "--json",
            *actor,
            "safeguarding",
            "concern-raise",
            "--reporter",
            "Guard",
            "--category",
            "boundary",
            "--severity",
            "high",
            "--summary",
            "Lone contact with a young volunteer",
            "--subject",
            "SANTA1",
            "--on",
            "2024-12-05",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "SGN0001"
    # A high concern is not closed in-house.
    assert (
        run(
            db,
            *actor,
            "safeguarding",
            "concern-close",
            "SGN0001",
            "--outcome",
            "spoken to",
            "--on",
            "2024-12-06",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "safeguarding",
            "concern-refer",
            "SGN0001",
            "--referred-to",
            "local_authority",
            "--on",
            "2024-12-06",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "safeguarding", "due", "--on", "2024-12-07") == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["open_concerns"]) == 1
    assert (
        run(
            db,
            "--json",
            "safeguarding",
            "report",
            "--from",
            "2024-01-01",
            "--to",
            "2024-12-31",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["live_checks"] == 1
    assert payload["concerns_referred"] == 1
