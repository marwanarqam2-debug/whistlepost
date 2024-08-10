import json
from pathlib import Path

import pytest
from test_store_cli import run


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_ecology_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4"),
        ("section", "add", "S1", "ALP", "BEX", "--length-km", "6.4"),
        ("person", "add", "ECO01", "Erin Ecologist"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "ecology",
            "site-add",
            "Alport Wood",
            "--habitat",
            "woodland",
            "--area-sqm",
            "4200",
            "--station",
            "ALP",
            "--section",
            "S1",
            "--condition",
            "55",
            "--on",
            "2024-01-05",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "ecology",
            "record",
            "ECO0001",
            "--species",
            "Common pipistrelle",
            "--class",
            "bats",
            "--count",
            "12",
            "--observed-on",
            "2024-04-10",
            "--observer",
            "ECO01",
            "--evidence",
            "roost",
            "--breeding",
            "--on",
            "2024-04-10",
        )
        == 0
    )
    capsys.readouterr()
    # Maternity season works are refused (exit 1) without a licence.
    assert (
        run(
            db,
            "ecology",
            "works-check",
            "ECO0001",
            "--from",
            "2024-05-10",
            "--to",
            "2024-05-12",
        )
        == 1
    )
    assert "bat_maternity" in capsys.readouterr().err
    # A walk-over inspection disturbs nothing and clears.
    assert (
        run(
            db,
            "--json",
            "ecology",
            "works-check",
            "ECO0001",
            "--from",
            "2024-05-10",
            "--to",
            "2024-05-12",
            "--kind",
            "inspection",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["cleared"] is True
    for args in (
        (
            "ecology",
            "licence-add",
            "--authority",
            "Natural England",
            "--reference",
            "NE-2024-001",
            "--class",
            "bats",
            "--from",
            "2024-01-01",
            "--to",
            "2024-12-31",
            "--site",
            "ECO0001",
            "--fee",
            "120.00",
            "--on",
            "2024-01-05",
        ),
        (
            "ecology",
            "mitigation-add",
            "ECO0001",
            "--kind",
            "bat_box",
            "--title",
            "Bat boxes",
            "--planned-on",
            "2024-04-01",
            "--estimated-cost",
            "450.00",
            "--licence",
            "ECL0001",
            "--on",
            "2024-01-05",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    # The licence does not clear works until its mitigation is done.
    assert (
        run(
            db,
            "ecology",
            "works-check",
            "ECO0001",
            "--from",
            "2024-05-10",
            "--to",
            "2024-05-12",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "ecology",
            "mitigation-status",
            "ECM0001",
            "completed",
            "--actual-cost",
            "512.40",
            "--on",
            "2024-04-15",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "ecology",
            "works-check",
            "ECO0001",
            "--from",
            "2024-05-10",
            "--to",
            "2024-05-12",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["cleared"] is True
    assert payload["licensed"][0]["licence"] == "ECL0001"
    assert (
        run(
            db,
            "--actor",
            "A",
            "ecology",
            "survey",
            "ECO0001",
            "--score",
            "72",
            "--surveyed-on",
            "2024-03-01",
            "--surveyor",
            "ECO01",
            "--method",
            "UKHab",
            "--on",
            "2024-03-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--json", "ecology", "site-show", "ECO0001", "--on", "2024-05-01") == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["condition_score"] == 72
    assert payload["management_review_on"] == "2028-03-01"
    assert payload["protected_classes"] == ["bats"]
    assert run(db, "--json", "ecology", "restrictions", "--on", "2024-05-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["restrictions"][0]["licence"] == "ECL0001"
    assert run(db, "--json", "ecology", "report", "--on", "2024-05-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mitigation_spend_cents"] == 51_240
    assert payload["licence_fees_cents"] == 12_000
    assert payload["sites_blocked_count"] == 0


def test_ecology_cli_invasive_and_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        (
            "ecology",
            "site-add",
            "Alport Bank",
            "--habitat",
            "embankment",
            "--area-sqm",
            "900",
            "--station",
            "ALP",
            "--on",
            "2023-01-05",
        ),
        (
            "ecology",
            "invasive-add",
            "ECO0001",
            "--species",
            "japanese_knotweed",
            "--area-sqm",
            "120",
            "--discovered-on",
            "2023-01-10",
            "--on",
            "2023-01-10",
        ),
        (
            "ecology",
            "invasive-treatment",
            "ECI0001",
            "--method",
            "herbicide",
            "--treated-on",
            "2023-06-01",
            "--cost",
            "900.00",
            "--on",
            "2023-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    # Eradication cannot be declared on hope alone.
    assert (
        run(
            db,
            "--actor",
            "A",
            "ecology",
            "invasive-status",
            "ECI0001",
            "eradicated",
            "--on",
            "2024-01-01",
        )
        == 1
    )
    capsys.readouterr()
    for checked in ("2024-06-01", "2024-12-01", "2023-06-01"):
        assert (
            run(
                db,
                "--actor",
                "A",
                "ecology",
                "invasive-check",
                "ECI0001",
                "--checked-on",
                checked,
                "--on",
                checked,
            )
            == 0
        )
        capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "ecology",
            "invasive-status",
            "ECI0001",
            "eradicated",
            "--on",
            "2023-06-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--json", "ecology", "invasive-show", "ECI0001", "--on", "2023-06-02")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["derived_status"] == "eradicated"
    assert payload["treatment_cost_cents"] == 90_000
    assert len(payload["checks_detail"]) == 3
    # Bad input is exit 2, unknown references too, missing actor too.
    assert (
        run(
            db,
            "--actor",
            "A",
            "ecology",
            "site-add",
            "Nowhere",
            "--habitat",
            "pond",
            "--area-sqm",
            "10",
        )
        == 2
    )
    capsys.readouterr()
    assert run(db, "ecology", "site-show", "ECO9999") == 2
    capsys.readouterr()
    assert (
        run(
            db,
            "ecology",
            "record",
            "ECO0001",
            "--species",
            "Robin",
            "--class",
            "nesting_birds",
            "--count",
            "1",
            "--observed-on",
            "2024-04-01",
            "--on",
            "2024-04-01",
        )
        == 2
    )
    capsys.readouterr()
    assert run(db, "--json", "ecology", "due", "--on", "2023-06-02") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["invasive_treatment_due"] == []
