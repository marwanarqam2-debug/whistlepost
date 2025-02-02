import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_telegraph_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    setup = (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4"),
        ("person", "add", "ST01", "Sue Tech"),
        (
            "person",
            "competency",
            "ST01",
            "signalling_technician",
            "--assessed",
            "2026-01-01",
            "--expires",
            "2027-01-01",
        ),
        ("person", "add", "SM01", "Sam Signalman"),
    )
    for args in setup:
        assert run(db, *actor, *args) == 0, args
    capsys.readouterr()

    # Mutations need an actor.
    assert (
        run(
            db,
            "telegraph",
            "add",
            "ALP-BEX-BELL",
            "Alport-Bexhill block bell",
            "--kind",
            "block_bell",
            "--station-a",
            "ALP",
            "--station-b",
            "BEX",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "telegraph",
            "add",
            "ALP-BEX-BELL",
            "Alport-Bexhill block bell",
            "--kind",
            "block_bell",
            "--station-a",
            "ALP",
            "--station-b",
            "BEX",
            "--pairs",
            "2",
            "--spare-pairs",
            "1",
            "--on",
            "2026-01-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["length_m"] == 6400
    assert payload["reliable"] is False

    # No working bell yet: reliance answers no, still exit 0.
    assert (
        run(
            db,
            "--json",
            "telegraph",
            "reliance",
            "ALP",
            "BEX",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["reliable"] is False

    assert (
        run(
            db,
            "--json",
            *actor,
            "telegraph",
            "test",
            "ALP-BEX-BELL",
            "--by",
            "ST01",
            "--insulation",
            "50",
            "--loop-ohms",
            "400",
            "--battery-tenths",
            "120",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["test"]["verdict"] == "pass"
    assert payload["reliable"] is True
    assert (
        run(
            db,
            "--json",
            "telegraph",
            "reliance",
            "BEX",
            "ALP",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["reliable"] is True

    assert (
        run(
            db,
            "--json",
            *actor,
            "telegraph",
            "fault",
            "ALP-BEX-BELL",
            "--kind",
            "storm_damage",
            "--severity",
            "major",
            "--description",
            "pole down at milepost 3",
            "--by",
            "SM01",
            "--on",
            "2026-06-07",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["fault"]["code"] == "WFT0001"
    assert payload["reliable"] is False

    # An open fault blocks decommissioning: negative answer, exit 1.
    assert (
        run(
            db,
            *actor,
            "telegraph",
            "status",
            "ALP-BEX-BELL",
            "decommissioned",
            "--reason",
            "renewed",
            "--on",
            "2026-06-07",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "telegraph",
            "restore",
            "WFT0001",
            "--by",
            "ST01",
            "--note",
            "re-erected pole and re-tensioned pair",
            "--cost-cents",
            "12000",
            "--on",
            "2026-06-08",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["fault"]["status"] == "restored"
    assert payload["reliable"] is True

    assert run(db, "--json", "telegraph", "list", "--on", "2026-06-08") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    assert run(db, "--json", "telegraph", "due", "--on", "2026-06-08") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["open_faults"] == []
    assert run(db, "--json", "telegraph", "report", "--on", "2026-06-08") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["circuits"] == 1
    assert payload["restoration_cost_cents"] == 12000
