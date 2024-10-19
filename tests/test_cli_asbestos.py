import json
from pathlib import Path

import pytest
from test_store_cli import run


def _setup(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        (
            "locomotive",
            "add",
            "7802",
            "--kind",
            "steam",
            "--wheel-arrangement",
            "4-6-0",
            "--weight-t",
            "70",
            "--max-trailing-t",
            "400",
            "--max-speed",
            "60",
            "--tractive-effort-kn",
            "200",
            "--exam-due",
            "2027-01-01",
            "--boiler-cert",
            "2030-01-01",
            "--name",
            "Bradley Manor",
            "--home",
            "ALP",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()


def test_asbestos_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    assert run(db, "--json", "asbestos", "scoring") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["product_scores"]["lagging"] == 3
    assert payload["notification_lead_days"] == 14

    # Permit check before any survey: intrusive work is refused in
    # the payload (a negative answer is still an answered query).
    assert (
        run(
            db,
            "--json",
            "asbestos",
            "permit-check",
            "--location-kind",
            "station",
            "--ref",
            "ALP",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["allowed"] is False

    # Mutations need an actor.
    assert (
        run(
            db,
            "asbestos",
            "survey-add",
            "--kind",
            "management",
            "--location-kind",
            "station",
            "--ref",
            "ALP",
            "--surveyor",
            "S. Surveyor",
            "--on",
            "2026-06-01",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "survey-add",
            "--kind",
            "management",
            "--location-kind",
            "locomotive",
            "--ref",
            "7802",
            "--surveyor",
            "S. Surveyor",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "survey-start",
            "ASBS0001",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    # High-risk licensable lagging, fully assessed.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "material-add",
            "ASBS0001",
            "--product",
            "lagging",
            "--fibre",
            "crocidolite",
            "--identification",
            "confirmed",
            "--detail",
            "boiler barrel lagging",
            "--extent",
            "4",
            "--unit",
            "m2",
            "--condition",
            "badly_damaged",
            "--surface",
            "exposed_friable",
            "--occupancy",
            "3",
            "--activity",
            "3",
            "--exposure",
            "3",
            "--maintenance",
            "3",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    # Presumed unassessed gasket.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "material-add",
            "ASBS0001",
            "--product",
            "gasket",
            "--fibre",
            "unknown_presumed",
            "--detail",
            "pipe flange",
            "--extent",
            "0.5",
            "--unit",
            "item",
            "--condition",
            "damaged",
            "--surface",
            "unsealed",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "asbestos",
            "material-list",
            "--risk-band",
            "very_high",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["materials"][0]["code"] == "ASBM0001"
    assert payload["materials"][0]["combined_score"] == 24
    assert (
        run(db, "--json", "asbestos", "material-show", "ASBM0002", "--on", "2026-06-01")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["assessed"] is False
    assert payload["location_label"] == "Bradley Manor"

    # Sample the gasket: none detected, then a second person
    # downgrades it.  The recorder cannot.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "sample-add",
            "ASBM0002",
            "--sampler",
            "Lab Sam",
            "--lab-ref",
            "LAB-1",
            "--result",
            "none_detected",
            "--on",
            "2026-06-03",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "material-downgrade",
            "ASBM0002",
            "--sample-ref",
            "LAB-1",
            "--reason",
            "clear",
            "--on",
            "2026-06-04",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "B. Manager",
            "asbestos",
            "material-downgrade",
            "ASBM0002",
            "--sample-ref",
            "LAB-1",
            "--reason",
            "clear",
            "--on",
            "2026-06-04",
        )
        == 0
    )
    capsys.readouterr()

    # Assess is refused for a downgraded material (exit 1).
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "material-assess",
            "ASBM0002",
            "--occupancy",
            "0",
            "--activity",
            "0",
            "--exposure",
            "0",
            "--maintenance",
            "0",
            "--on",
            "2026-06-04",
        )
        == 1
    )
    capsys.readouterr()

    # Management actions on the lagging.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "action-add",
            "ASBM0001",
            "--kind",
            "remove",
            "--owner",
            "Estates",
            "--due-on",
            "2026-12-01",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "action-add",
            "ASBM0001",
            "--kind",
            "restrict_access",
            "--owner",
            "Estates",
            "--due-on",
            "2026-06-10",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "action-start",
            "ASBA0002",
            "--on",
            "2026-06-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "action-complete",
            "ASBA0002",
            "--on",
            "2026-06-03",
        )
        == 0
    )
    capsys.readouterr()
    # The remove action cannot be completed by hand.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "action-complete",
            "ASBA0001",
            "--on",
            "2026-06-03",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "asbestos",
            "action-list",
            "--material",
            "ASBM0001",
            "--on",
            "2026-06-03",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 2

    # Report and close: surveyor cannot close, manager can.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "survey-report",
            "ASBS0001",
            "--report-ref",
            "RPT-1",
            "--on",
            "2026-06-08",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "S. Surveyor",
            "asbestos",
            "survey-close",
            "ASBS0001",
            "--on",
            "2026-06-09",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "B. Manager",
            "asbestos",
            "survey-close",
            "ASBS0001",
            "--on",
            "2026-06-09",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "asbestos",
            "survey-list",
            "--status",
            "closed",
            "--on",
            "2026-06-09",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert (
        run(db, "--json", "asbestos", "survey-show", "ASBS0001", "--on", "2026-06-09")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["material_list"]) == 2

    # Restriction in force blocks intrusive work on the locomotive.
    assert (
        run(
            db,
            "--json",
            "asbestos",
            "permit-check",
            "--location-kind",
            "locomotive",
            "--ref",
            "7802",
            "--on",
            "2026-06-09",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["allowed"] is False
    assert any("restricted" in blocker for blocker in payload["blockers"])

    # Reinspection recomputes the score.
    assert (
        run(
            db,
            "--actor",
            "A",
            "--json",
            "asbestos",
            "reinspect",
            "ASBM0001",
            "--inspector",
            "I. Inspector",
            "--condition",
            "damaged",
            "--surface",
            "unsealed",
            "--on",
            "2026-09-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["previous_material_score"] == 12
    assert payload["material_score"] == 10

    # Licensed removal: unlicensed refused, short notice refused.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "removal-add",
            "ASBM0001",
            "--contractor",
            "Cheap & Co",
            "--planned-start",
            "2026-10-01",
            "--on",
            "2026-09-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "removal-add",
            "ASBM0001",
            "--contractor",
            "SafeStrip Ltd",
            "--licensed",
            "--licence-ref",
            "LIC-9",
            "--notified-on",
            "2026-09-20",
            "--planned-start",
            "2026-10-01",
            "--on",
            "2026-09-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "removal-add",
            "ASBM0001",
            "--contractor",
            "SafeStrip Ltd",
            "--licensed",
            "--licence-ref",
            "LIC-9",
            "--notified-on",
            "2026-09-01",
            "--planned-start",
            "2026-09-15",
            "--on",
            "2026-09-01",
        )
        == 0
    )
    capsys.readouterr()
    # No enclosure, no start.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "removal-start",
            "ASBX0001",
            "--on",
            "2026-09-15",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "removal-start",
            "ASBX0001",
            "--enclosure",
            "--on",
            "2026-09-15",
        )
        == 0
    )
    capsys.readouterr()
    # Failed air test keeps the enclosure up.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "removal-complete",
            "ASBX0001",
            "--clearance-ref",
            "CLR-1",
            "--air-test",
            "fail",
            "--waste-ref",
            "WCN-1",
            "--cost",
            "8500.00",
            "--on",
            "2026-09-20",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "removal-complete",
            "ASBX0001",
            "--clearance-ref",
            "CLR-2",
            "--air-test",
            "pass",
            "--waste-ref",
            "WCN-1",
            "--cost",
            "8500.00",
            "--on",
            "2026-09-21",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "asbestos",
            "removal-list",
            "--status",
            "completed",
            "--on",
            "2026-09-21",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["removals"][0]["cost_cents"] == 850_000
    assert (
        run(db, "--json", "asbestos", "removal-show", "ASBX0001", "--on", "2026-09-21")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    # With the lagging removed, intrusive work may proceed.
    assert (
        run(
            db,
            "--json",
            "asbestos",
            "permit-check",
            "--location-kind",
            "locomotive",
            "--ref",
            "7802",
            "--on",
            "2026-09-22",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["allowed"] is True

    assert (
        run(
            db, "--json", "asbestos", "due", "--within-days", "90", "--on", "2026-09-22"
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["overdue_actions"] == 0
    assert run(db, "--json", "asbestos", "report", "--on", "2026-09-22") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["materials_removed"] == 1
    assert payload["removal_spend_cents"] == 850_000


def test_asbestos_cli_errors_and_cancel(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    # Unknown references and bad values are exit 2.
    assert run(db, "asbestos", "survey-show", "ASBS9999") == 2
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "survey-add",
            "--kind",
            "management",
            "--location-kind",
            "building",
            "--label",
            "Goods Shed",
            "--surveyor",
            "S",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "survey-cancel",
            "ASBS0001",
            "--reason",
            "shed demolished already",
            "--on",
            "2026-06-02",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "survey-start",
            "ASBS0001",
            "--on",
            "2026-06-03",
        )
        == 1
    )
    capsys.readouterr()
    # A second building survey exercises material-assess, action-cancel
    # and removal-cancel through the CLI.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "survey-add",
            "--kind",
            "management",
            "--location-kind",
            "building",
            "--label",
            "Goods Shed",
            "--surveyor",
            "S",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "survey-start",
            "ASBS0002",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "material-add",
            "ASBS0002",
            "--product",
            "cement_sheet",
            "--fibre",
            "chrysotile",
            "--identification",
            "confirmed",
            "--detail",
            "roof sheets",
            "--extent",
            "40",
            "--unit",
            "m2",
            "--condition",
            "good",
            "--surface",
            "sealed",
            "--on",
            "2026-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "--json",
            "asbestos",
            "material-assess",
            "ASBM0001",
            "--occupancy",
            "1",
            "--activity",
            "0",
            "--exposure",
            "0",
            "--maintenance",
            "0",
            "--on",
            "2026-06-05",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["priority_score"] == 1
    assert payload["risk_band"] == "low"
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "action-add",
            "ASBM0001",
            "--kind",
            "monitor",
            "--owner",
            "Estates",
            "--due-on",
            "2027-06-01",
            "--on",
            "2026-06-05",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "action-cancel",
            "ASBA0001",
            "--reason",
            "replaced by removal",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "removal-add",
            "ASBM0001",
            "--contractor",
            "Estates gang",
            "--planned-start",
            "2026-07-01",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "removal-cancel",
            "ASBX0001",
            "--reason",
            "postponed",
            "--on",
            "2026-06-07",
        )
        == 0
    )
    capsys.readouterr()
    # Bad extent and bad enum are unusable input.
    assert (
        run(
            db,
            "--actor",
            "A",
            "asbestos",
            "material-add",
            "ASBS0002",
            "--product",
            "cement_sheet",
            "--fibre",
            "chrysotile",
            "--detail",
            "roof",
            "--extent",
            "1.234",
            "--unit",
            "m2",
            "--condition",
            "good",
            "--surface",
            "sealed",
            "--on",
            "2026-06-01",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            "asbestos",
            "material-list",
            "--risk-band",
            "scary",
            "--on",
            "2026-06-01",
        )
        == 2
    )
    capsys.readouterr()
    # Non-intrusive permit check on the building.
    assert (
        run(
            db,
            "--json",
            "asbestos",
            "permit-check",
            "--location-kind",
            "building",
            "--label",
            "goods shed",
            "--non-intrusive",
            "--on",
            "2026-06-07",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["allowed"] is True
    assert payload["present_materials"] == 1
