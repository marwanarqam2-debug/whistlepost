import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_collection_cli_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    assert (
        run(
            db,
            *actor,
            "station",
            "add",
            "ALP",
            "Alport",
            "--milepost-km",
            "0",
            "--platforms",
            "2",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *actor,
            "--json",
            "collection",
            "accession",
            "2026.001",
            "--name",
            "Brass signal lamp",
            "--kind",
            "signalling",
            "--acquired",
            "2026-01-15",
            "--station",
            "ALP",
            "--insured-value",
            "2500",
            "--on-display",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "ART0001"
    assert payload["insured_value_cents"] == 250_000
    assert (
        run(
            db,
            *actor,
            "collection",
            "loan",
            "ART0001",
            "--borrower",
            "County Museum",
            "--purpose",
            "Signals exhibition",
            "--from",
            "2026-07-01",
            "--due-back",
            "2026-09-30",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, *actor, "collection", "dispatch", "ARL0001", "--on", "2026-07-01") == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--json", "collection", "loans", "--on", "2026-10-05", "--overdue") == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(
            db,
            *actor,
            "collection",
            "return",
            "ARL0001",
            "--on",
            "2026-10-06",
            "--condition",
            "good",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "collection",
            "report",
            "--from",
            "2026-01-01",
            "--to",
            "2026-12-31",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["artefacts"] == 1
