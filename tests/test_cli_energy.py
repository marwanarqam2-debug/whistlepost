import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_energy_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    assert (
        run(
            db,
            "--actor",
            "A",
            "station",
            "add",
            "ALP",
            "Alport",
            "--milepost-km",
            "0",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "energy",
            "meter-add",
            "--station",
            "ALP",
            "--utility",
            "electricity",
            "--serial",
            "ELEC-1",
            "--tariff",
            "0.30",
            "--standing-charge",
            "0.50",
            "--dial-digits",
            "5",
            "--installed-on",
            "2024-01-01",
            "--on",
            "2024-01-01",
        )
        == 0
    )
    capsys.readouterr()
    for read_on, value in (("2024-01-01", "10000"), ("2024-01-31", "10300")):
        assert (
            run(
                db,
                "--actor",
                "A",
                "energy",
                "reading-add",
                "ENM0001",
                "--read-on",
                read_on,
                "--value",
                value,
                "--on",
                read_on,
            )
            == 0
        ), read_on
        capsys.readouterr()
    assert (
        run(db, "--json", "energy", "meter-show", "ENM0001", "--on", "2024-01-31") == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_units"] == 300
    assert payload["total_cost_cents"] == 10_500
    assert payload["readings_detail"][1]["cost"] == "$105.00"
    # Bill 10% over metered units, then pay it.
    assert (
        run(
            db,
            "--actor",
            "A",
            "energy",
            "bill-add",
            "ENM0001",
            "--from",
            "2024-01-01",
            "--to",
            "2024-01-31",
            "--due",
            "2024-02-14",
            "--units",
            "330",
            "--amount",
            "114.00",
            "--on",
            "2024-01-31",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--json", "energy", "bill-show", "ENB0001", "--on", "2024-02-20") == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["variance_percent"] == 10
    assert payload["coverage"] == "exact"
    assert payload["overdue"] is True
    assert (
        run(
            db,
            "--actor",
            "A",
            "energy",
            "bill-status",
            "ENB0001",
            "paid",
            "--on",
            "2024-02-20",
        )
        == 0
    )
    capsys.readouterr()
    # Solar array, generation, carbon factor and an efficiency project.
    for args in (
        (
            "energy",
            "array-add",
            "--station",
            "ALP",
            "--name",
            "Roof",
            "--capacity-watts",
            "10000",
            "--installed-on",
            "2024-01-01",
            "--export-percent",
            "40",
            "--export-rate",
            "0.15",
            "--on",
            "2024-01-01",
        ),
        (
            "energy",
            "generation-add",
            "ENA0001",
            "--read-on",
            "2024-01-01",
            "--cumulative",
            "0",
            "--on",
            "2024-01-01",
        ),
        (
            "energy",
            "generation-add",
            "ENA0001",
            "--read-on",
            "2024-01-31",
            "--cumulative",
            "300",
            "--on",
            "2024-01-31",
        ),
        (
            "energy",
            "carbon-factor-add",
            "--utility",
            "electricity",
            "--grams",
            "200",
            "--effective-from",
            "2024-01-01",
            "--source",
            "grid 2024",
        ),
        (
            "energy",
            "project-add",
            "--station",
            "ALP",
            "--utility",
            "electricity",
            "--kind",
            "led",
            "--title",
            "LEDs",
            "--cost",
            "876.00",
            "--saving-units",
            "730",
            "--saving",
            "219.00",
            "--meter",
            "ENM0001",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    assert run(db, "--json", "energy", "array-show", "ENA0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["generated_kwh"] == 300
    assert payload["income_cents"] == 1800
    assert (
        run(
            db,
            "--json",
            "energy",
            "carbon-report",
            "--from",
            "2024-01-01",
            "--to",
            "2024-01-31",
            "--operating-days",
            "20",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_kg_co2e"] == 60.0
    assert payload["kg_per_operating_day"] == 3.0
    assert run(db, "--json", "energy", "project-list") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["projects"][0]["payback_years"] == 4.0
    assert (
        run(
            db,
            "--json",
            "energy",
            "report",
            "--from",
            "2024-01-01",
            "--to",
            "2024-01-31",
            "--on",
            "2024-01-31",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_cost_cents"] == 10_500
    assert payload["generation"]["exported_kwh"] == 120
    assert run(db, "--json", "energy", "meter-list", "--utility", "electricity") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1


def test_energy_cli_errors_and_due(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    assert (
        run(
            db,
            "--actor",
            "A",
            "station",
            "add",
            "ALP",
            "Alport",
            "--milepost-km",
            "0",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "energy",
            "meter-add",
            "--station",
            "ALP",
            "--utility",
            "water",
            "--serial",
            "W-1",
            "--tariff",
            "2.00",
            "--installed-on",
            "2024-01-01",
            "--on",
            "2024-01-01",
        )
        == 0
    )
    capsys.readouterr()
    # A second main water meter conflicts; fractional cents are unusable.
    assert (
        run(
            db,
            "--actor",
            "A",
            "energy",
            "meter-add",
            "--station",
            "ALP",
            "--utility",
            "water",
            "--serial",
            "W-2",
            "--tariff",
            "2.00",
            "--on",
            "2024-01-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "energy",
            "meter-add",
            "--station",
            "ALP",
            "--utility",
            "gas",
            "--serial",
            "G-1",
            "--tariff",
            "0.105",
            "--on",
            "2024-01-01",
        )
        == 2
    )
    capsys.readouterr()
    assert run(db, "energy", "meter-show", "ENM9999") == 2
    capsys.readouterr()
    # No readings since installation: the meter is stale by April.
    assert run(db, "--json", "energy", "due", "--on", "2024-04-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert [m["meter"] for m in payload["stale_meters"]] == ["ENM0001"]
    assert run(db, "--json", "energy", "anomalies", "--on", "2024-04-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 0
    # Retiring then reading is a negative answer, not a crash.
    assert (
        run(
            db,
            "--actor",
            "A",
            "energy",
            "meter-status",
            "ENM0001",
            "retired",
            "--reason",
            "supply capped",
            "--on",
            "2024-04-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "energy",
            "reading-add",
            "ENM0001",
            "--read-on",
            "2024-04-01",
            "--value",
            "10",
            "--on",
            "2024-04-01",
        )
        == 1
    )
    capsys.readouterr()
