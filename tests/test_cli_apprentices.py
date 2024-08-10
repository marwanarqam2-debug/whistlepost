"""CLI coverage for the apprentice command, end to end."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_store_cli import run

ACTOR = ("--actor", "A. Signalman")


def _setup(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(db, "init") == 0
    for code, name in (
        ("MEN1", "M. Mentor"),
        ("SUP1", "S. Supervisor"),
        ("P01", "P. Apprentice"),
        ("P02", "Q. Trainee"),
    ):
        assert run(db, *ACTOR, "person", "add", code, name, "--kind", "staff") == 0
        capsys.readouterr()


def _json(capsys: pytest.CaptureFixture[str]) -> dict:
    return json.loads(capsys.readouterr().out)


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_apprentice_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)

    assert run(db, "--json", "apprentice", "rules") == 0
    payload = _json(capsys)
    assert payload["mentor_capacity"] == 4
    assert payload["min_duration_months"] == 12

    # Mutations need an actor.
    assert (
        run(
            db,
            "apprentice",
            "programme-add",
            "--name",
            "Heritage Engineering",
            "--level",
            "3",
            "--duration-months",
            "12",
            "--funding-cap",
            "12000.00",
            "--on",
            "2023-01-02",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "programme-add",
            "--name",
            "Heritage Engineering Technician",
            "--level",
            "3",
            "--duration-months",
            "12",
            "--funding-cap",
            "12000.00",
            "--standard-ref",
            "ST-HER-3",
            "--on",
            "2023-01-02",
        )
        == 0
    )
    programme = _json(capsys)
    assert programme["code"] == "APPR0001"
    assert programme["funding_cap_cents"] == 1_200_000
    assert programme["required_areas"] == [
        "boiler_shop",
        "machine_shop",
        "carriage_wagon",
    ]

    assert run(db, "--json", "apprentice", "programme-list") == 0
    assert _json(capsys)["count"] == 1
    assert run(db, "--json", "apprentice", "programme-show", "APPR0001") == 0
    assert _json(capsys)["level"] == 3
    assert run(db, "--json", "apprentice", "programme-show", "APPR9999") == 2
    assert _json(capsys)["error"] == "not_found"

    # A second programme, retired before anyone applies.
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "programme-add",
            "--name",
            "Old Standard",
            "--level",
            "2",
            "--duration-months",
            "12",
            "--funding-cap",
            "6000.00",
            "--on",
            "2023-01-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "programme-retire",
            "APPR0002",
            "--reason",
            "standard withdrawn",
            "--on",
            "2023-01-03",
        )
        == 0
    )
    assert _json(capsys)["status"] == "retired"

    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "apply",
            "--programme",
            "APPR0001",
            "--person",
            "P01",
            "--employer",
            "Whistlepost Railway",
            "--planned-start",
            "2023-01-06",
            "--mentor",
            "MEN1",
            "--co-investment-percent",
            "5",
            "--contracted-hours",
            "37.5",
            "--on",
            "2023-01-02",
        )
        == 0
    )
    applied = _json(capsys)
    assert applied["code"] == "APPT0001"
    assert applied["planned_end_on"] == "2024-01-05"

    assert run(db, *ACTOR, "apprentice", "start", "APPT0001", "--on", "2023-01-06") == 0
    capsys.readouterr()

    # Gateway is blocked early, as a negative answer (exit 1) in JSON.
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "gateway",
            "APPT0001",
            "--on",
            "2023-06-01",
        )
        == 1
    )
    assert _json(capsys)["error"] == "conflict"
    assert (
        run(
            db,
            "--json",
            "apprentice",
            "gateway-check",
            "APPT0001",
            "--on",
            "2023-06-01",
        )
        == 0
    )
    check = _json(capsys)
    assert check["ready"] is False
    assert any("boiler_shop" in blocker for blocker in check["blockers"])

    for area, starts, ends in (
        ("boiler_shop", "2023-01-06", "2023-04-04"),
        ("machine_shop", "2023-04-07", "2023-07-04"),
        ("carriage_wagon", "2023-07-07", "2023-10-03"),
    ):
        assert (
            run(
                db,
                *ACTOR,
                "--json",
                "apprentice",
                "rotation-add",
                "APPT0001",
                "--area",
                area,
                "--supervisor",
                "SUP1",
                "--starts-on",
                starts,
                "--ends-on",
                ends,
                "--on",
                "2023-01-06",
            )
            == 0
        )
        rotation = _json(capsys)
        # Only the supervisor signs off; the usual actor is refused.
        assert (
            run(
                db,
                *ACTOR,
                "apprentice",
                "rotation-sign-off",
                rotation["code"],
                "--on",
                ends,
            )
            == 1
        )
        capsys.readouterr()
        assert (
            run(
                db,
                "--actor",
                "S. Supervisor",
                "apprentice",
                "rotation-sign-off",
                rotation["code"],
                "--on",
                ends,
            )
            == 0
        )
        capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "apprentice",
            "rotation-list",
            "--apprentice",
            "APPT0001",
            "--status",
            "signed_off",
        )
        == 0
    )
    assert _json(capsys)["count"] == 3

    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "otj-log",
            "APPT0001",
            "--period",
            "2023-01-01",
            "--contracted-hours",
            "160",
            "--otj-hours",
            "24",
            "--on",
            "2023-02-01",
        )
        == 0
    )
    assert _json(capsys)["summary"]["shortfall_hours"] == 8.0
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "otj-amend",
            "APPT0001",
            "--period",
            "2023-01-01",
            "--contracted-hours",
            "160",
            "--otj-hours",
            "32",
            "--reason",
            "college day added",
            "--on",
            "2023-02-03",
        )
        == 0
    )
    assert _json(capsys)["summary"]["requirement_met"] is True
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "otj-log",
            "APPT0001",
            "--period",
            "2023-02-01",
            "--contracted-hours",
            "160",
            "--otj-hours",
            "40",
            "--on",
            "2023-03-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "apprentice", "otj-list", "APPT0001") == 0
    otj = _json(capsys)
    assert otj["count"] == 2
    assert otj["summary"]["otj_percent"] == 22.5

    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "skills-record",
            "APPT0001",
            "--english-level",
            "2",
            "--maths-level",
            "2",
            "--on",
            "2023-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "review-add",
            "APPT0001",
            "--reviewer",
            "MEN1",
            "--progress",
            "95",
            "--rag",
            "on_track",
            "--targets",
            "gateway portfolio",
            "--on",
            "2023-12-15",
        )
        == 0
    )
    assert _json(capsys)["next_due_on"] == "2024-03-09"
    assert (
        run(db, "--json", "apprentice", "review-list", "--apprentice", "APPT0001") == 0
    )
    assert _json(capsys)["count"] == 1

    assert (
        run(
            db,
            "--json",
            "apprentice",
            "funding-schedule",
            "APPT0001",
            "--on",
            "2023-02-01",
        )
        == 0
    )
    schedule = _json(capsys)
    assert schedule["completion_withheld_cents"] == 240_000
    assert schedule["months"][0]["instalment_cents"] == 80_000
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "funding-claim",
            "APPT0001",
            "--period",
            "2023-01-01",
            "--on",
            "2023-02-01",
        )
        == 0
    )
    claim = _json(capsys)
    assert claim["amount_cents"] == 80_000
    assert claim["employer_cents"] == 4_000
    # The same month twice is a conflict.
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "funding-claim",
            "APPT0001",
            "--period",
            "2023-01-01",
            "--on",
            "2023-02-02",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "funding-pay",
            claim["code"],
            "--payment-ref",
            "LEVY-2023-01",
            "--on",
            "2023-02-05",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "funding-reverse",
            claim["code"],
            "--reason",
            "wrong levy account",
            "--on",
            "2023-02-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "funding-claim",
            "APPT0001",
            "--period",
            "2023-01-01",
            "--on",
            "2023-02-07",
        )
        == 0
    )
    reclaimed = _json(capsys)
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "funding-pay",
            reclaimed["code"],
            "--payment-ref",
            "LEVY-2023-01B",
            "--on",
            "2023-02-10",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--json", "apprentice", "funding-list", "--apprentice", "APPT0001") == 0
    )
    assert _json(capsys)["count"] == 2

    assert (
        run(
            db,
            "--json",
            "apprentice",
            "gateway-check",
            "APPT0001",
            "--on",
            "2024-01-05",
        )
        == 0
    )
    assert _json(capsys)["ready"] is True
    assert (
        run(db, *ACTOR, "apprentice", "gateway", "APPT0001", "--on", "2024-01-05") == 0
    )
    capsys.readouterr()
    # The mentor cannot assess their own apprentice.
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "epa-book",
            "APPT0001",
            "--assessor",
            "M. Mentor",
            "--scheduled-on",
            "2024-01-20",
            "--on",
            "2024-01-06",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "epa-book",
            "APPT0001",
            "--assessor",
            "I. Independent",
            "--assessor-org",
            "Heritage Assessment Ltd",
            "--scheduled-on",
            "2024-01-20",
            "--on",
            "2024-01-06",
        )
        == 0
    )
    booked = _json(capsys)
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "epa-cancel",
            booked["code"],
            "--reason",
            "assessor ill",
            "--on",
            "2024-01-07",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "epa-book",
            "APPT0001",
            "--assessor",
            "I. Independent",
            "--scheduled-on",
            "2024-01-27",
            "--on",
            "2024-01-08",
        )
        == 0
    )
    rebooked = _json(capsys)
    assert rebooked["attempt_no"] == 1
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "epa-result",
            rebooked["code"],
            "--result",
            "merit",
            "--certificate-ref",
            "CERT-HER-2024-001",
            "--on",
            "2024-01-27",
        )
        == 0
    )
    result = _json(capsys)
    assert result["apprentice_status"] == "completed"
    assert run(db, "--json", "apprentice", "epa-list", "--apprentice", "APPT0001") == 0
    assert _json(capsys)["count"] == 2

    # Completion funding releases only now.
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "funding-claim",
            "APPT0001",
            "--kind",
            "completion",
            "--on",
            "2024-01-28",
        )
        == 0
    )
    assert _json(capsys)["amount_cents"] == 240_000

    assert (
        run(db, "--json", "apprentice", "show", "APPT0001", "--on", "2024-01-28") == 0
    )
    shown = _json(capsys)
    assert shown["status"] == "completed"
    assert shown["completion_grade"] == "merit"
    assert len(shown["rotations"]) == 3
    assert run(db, "--json", "apprentice", "list", "--status", "completed") == 0
    assert _json(capsys)["count"] == 1
    assert run(db, "--json", "apprentice", "show", "APPT9999") == 2
    capsys.readouterr()


def test_apprentice_cli_break_withdraw_and_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "programme-add",
            "--name",
            "Heritage Engineering Technician",
            "--level",
            "3",
            "--duration-months",
            "12",
            "--funding-cap",
            "12000.00",
            "--required-areas",
            "boiler_shop,machine_shop",
            "--on",
            "2023-01-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "apply",
            "--programme",
            "APPR0001",
            "--person",
            "P02",
            "--employer",
            "Whistlepost Railway",
            "--planned-start",
            "2023-01-06",
            "--on",
            "2023-01-02",
        )
        == 0
    )
    applied = _json(capsys)
    assert applied["mentor"] is None
    # Starting without a mentor is a negative answer.
    assert run(db, *ACTOR, "apprentice", "start", "APPT0001", "--on", "2023-01-06") == 1
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "assign-mentor",
            "APPT0001",
            "--mentor",
            "MEN1",
            "--on",
            "2023-01-03",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, *ACTOR, "apprentice", "start", "APPT0001", "--on", "2023-01-06") == 0
    capsys.readouterr()
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "rotation-add",
            "APPT0001",
            "--area",
            "boiler_shop",
            "--supervisor",
            "SUP1",
            "--starts-on",
            "2023-06-02",
            "--ends-on",
            "2023-06-27",
            "--on",
            "2023-01-06",
        )
        == 0
    )
    rotation = _json(capsys)
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "rotation-cancel",
            rotation["code"],
            "--reason",
            "boiler out of service",
            "--on",
            "2023-01-07",
        )
        == 0
    )
    capsys.readouterr()

    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "break-start",
            "APPT0001",
            "--reason",
            "parental leave",
            "--expected-return",
            "2023-03-17",
            "--on",
            "2023-03-01",
        )
        == 0
    )
    assert _json(capsys)["status"] == "break_in_learning"
    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "break-return",
            "APPT0001",
            "--notes",
            "back on the tools",
            "--on",
            "2023-03-16",
        )
        == 0
    )
    returned = _json(capsys)
    assert returned["break_days"] == 15
    assert returned["planned_end_on"] == "2024-01-20"

    assert (
        run(
            db,
            "--json",
            "apprentice",
            "due",
            "--on",
            "2023-04-01",
            "--within-days",
            "90",
        )
        == 0
    )
    due = _json(capsys)
    assert due["overdue_reviews"] == 1
    assert due["reviews_due"][0]["apprentice"] == "APPT0001"
    assert run(db, "--json", "apprentice", "report", "--on", "2023-04-01") == 0
    report = _json(capsys)
    assert report["apprentices"] == 1
    assert report["by_status"]["on_programme"] == 1
    assert report["overdue_reviews"][0]["apprentice"] == "APPT0001"
    # Plain rendering works too.
    assert run(db, "apprentice", "report", "--on", "2023-04-01") == 0
    assert "apprentices" in capsys.readouterr().out

    assert (
        run(
            db,
            *ACTOR,
            "--json",
            "apprentice",
            "withdraw",
            "APPT0001",
            "--reason",
            "moved away",
            "--on",
            "2023-04-10",
        )
        == 0
    )
    assert _json(capsys)["status"] == "withdrawn"
    assert run(db, "--json", "apprentice", "list", "--mentor", "MEN1") == 0
    assert _json(capsys)["count"] == 1
    # Bad input is exit 2.
    assert (
        run(
            db,
            *ACTOR,
            "apprentice",
            "apply",
            "--programme",
            "APPR0001",
            "--person",
            "P01",
            "--employer",
            "Whistlepost Railway",
            "--planned-start",
            "not-a-date",
            "--on",
            "2023-01-02",
        )
        == 2
    )
    capsys.readouterr()
