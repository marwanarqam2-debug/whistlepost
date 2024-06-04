import json
from pathlib import Path

import pytest
from test_store_cli import run


def film(db: Path, *args: str) -> int:
    return run(db, "--actor", "A", "film", *args)


def test_film_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4"),
        ("person", "add", "LOC01", "Lou Locations"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
    capsys.readouterr()
    assert (
        film(
            db,
            "add",
            "The Last Signal",
            "--company",
            "Northlight Pictures",
            "--kind",
            "feature",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # No recce yet: quoting is a negative answer, not a crash.
    assert film(db, "quote", "FILM0001", "--amount", "12000.00") == 1
    capsys.readouterr()
    assert (
        film(
            db,
            "recce",
            "FILM0001",
            "--station",
            "ALP",
            "--by",
            "LOC01",
            "--outcome",
            "suitable",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        film(
            db,
            "location",
            "FILM0001",
            "--station",
            "ALP",
            "--date",
            "2026-08-15",
            "--start",
            "06:00",
            "--end",
            "18:00",
            "--exclusive",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        film(
            db,
            "quote",
            "FILM0001",
            "--amount",
            "12000.00",
            "--deposit-percent",
            "25",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    # Paperwork and deposit still missing: confirmation is refused.
    assert film(db, "confirm", "FILM0001", "--on", "2026-06-06") == 1
    capsys.readouterr()
    assert (
        film(
            db,
            "requirement",
            "FILM0001",
            "--kind",
            "locomotive",
            "--detail",
            "steam, in steam",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "film", "show", "FILM0001", "--on", "2026-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "quoted"
    assert payload["deposit_due_cents"] == 300_000
    assert payload["ready_to_confirm"] is False
    requirement = payload["requirements"][0]["code"]
    assert film(db, "requirement-decide", requirement, "agreed") == 0
    capsys.readouterr()
    assert (
        film(
            db,
            "compliance",
            "FILM0001",
            "--insurance-ref",
            "PL-2026-441",
            "--risk-approved",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        film(
            db,
            "pay",
            "FILM0001",
            "--kind",
            "deposit",
            "--amount",
            "3000.00",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert film(db, "confirm", "FILM0001", "--on", "2026-06-06") == 0
    capsys.readouterr()
    # Cameras do not roll before the first location day.
    assert film(db, "start", "FILM0001", "--on", "2026-08-14") == 1
    capsys.readouterr()
    assert film(db, "start", "FILM0001", "--on", "2026-08-15") == 0
    capsys.readouterr()
    assert run(db, "--json", "film", "show", "FILM0001", "--on", "2026-08-15") == 0
    payload = json.loads(capsys.readouterr().out)
    location = payload["locations"][0]["code"]
    assert payload["next_location"]["station"] == "ALP"
    assert (
        film(
            db,
            "wrap-day",
            location,
            "--start",
            "06:30",
            "--end",
            "17:30",
            "--note",
            "rain cover used",
            "--on",
            "2026-08-15",
        )
        == 0
    )
    capsys.readouterr()
    assert film(db, "wrap", "FILM0001", "--on", "2026-08-15") == 0
    capsys.readouterr()
    assert film(db, "invoice", "FILM0001", "--on", "2026-08-16") == 0
    capsys.readouterr()
    # The balance settles before the file closes.
    assert film(db, "close", "FILM0001", "--on", "2026-08-16") == 1
    capsys.readouterr()
    assert (
        film(
            db,
            "pay",
            "FILM0001",
            "--kind",
            "balance",
            "--amount",
            "9000.00",
            "--on",
            "2026-08-20",
        )
        == 0
    )
    capsys.readouterr()
    assert film(db, "close", "FILM0001", "--on", "2026-08-20") == 0
    capsys.readouterr()
    assert run(db, "--json", "film", "report", "--on", "2026-08-20") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pipeline"] == {"closed": 1}
    assert payload["station_utilisation"] == [
        {"station": "ALP", "days": 1, "exclusive_days": 1, "minutes": 720}
    ]
    assert run(db, "--json", "film", "list", "--status", "closed") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    # Unknown shoot is unusable input.
    assert run(db, "film", "show", "FILM9999") == 2
    capsys.readouterr()
