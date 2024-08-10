import json
from pathlib import Path
from typing import Any

import pytest
from test_store_cli import run

ACTOR = ["--actor", "A. Signalman"]


def call(db: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    assert run(db, "--json", *ACTOR, *args) == 0, args
    return json.loads(capsys.readouterr().out)


def setup_line(db: Path) -> None:
    setup = (
        (
            "station",
            "add",
            "ALP",
            "Alport",
            "--milepost-km",
            "0",
            "--platforms",
            "2",
            "--loop",
        ),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4", "--loop"),
        (
            "section",
            "add",
            "S1",
            "ALP",
            "BEX",
            "--length-km",
            "6.4",
            "--gradient",
            "75",
            "--speed-limit",
            "40",
        ),
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args
    for code, name, role in (
        ("SM01", "Sue Master", "station_master"),
        ("SM02", "Second Master", "station_master"),
        ("SE01", "Eve Examiner", "structures_examiner"),
        ("FT01", "Fred Fitter", "fitter"),
        ("SH01", "Sam Shunter", "shunter"),
        ("GD01", "Gail Guard", "guard"),
    ):
        assert run(db, *ACTOR, "person", "add", code, name) == 0
        assert (
            run(
                db,
                *ACTOR,
                "person",
                "competency",
                code,
                role,
                "--assessed",
                "2024-01-01",
                "--expires",
                "2025-06-01",
            )
            == 0
        )


def setup_yard(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    payload = call(
        db,
        capsys,
        "ballast",
        "source",
        "add",
        "QRY1",
        "Grey Tor Quarry",
        "--supplier",
        "Grey Tor Stone Ltd",
        "--location",
        "North face",
        "--material",
        "granite",
        "--gradation-min",
        "31",
        "--gradation-max",
        "50",
        "--price-per-tonne",
        "20.00",
        "--at",
        "2024-09-01T09:00",
    )
    assert payload["status"] == "pending"
    payload = call(
        db,
        capsys,
        "ballast",
        "source",
        "approve",
        "QRY1",
        "--approved",
        "2024-01-01",
        "--expires",
        "2025-01-01",
        "--by",
        "SM01",
        "--at",
        "2024-09-01T10:00",
    )
    assert payload["approval_live"] is True
    payload = call(
        db,
        capsys,
        "ballast",
        "stockpile",
        "add",
        "ALP1",
        "Alport granite pile",
        "--station",
        "ALP",
        "--location",
        "Yard siding 2",
        "--material",
        "granite",
        "--keeper",
        "SH01",
        "--capacity-tonnes",
        "500",
        "--min-stock-tonnes",
        "50",
        "--at",
        "2024-09-01T09:00",
    )
    assert payload["low_stock"] is True
    for number in range(1, 5):
        payload = call(
            db,
            capsys,
            "ballast",
            "delivery",
            "book",
            "--source",
            "QRY1",
            "--stockpile",
            "ALP1",
            "--ticket",
            f"WB-{number}",
            "--vehicle",
            "AB12 CDE",
            "--gross-kg",
            "52000",
            "--tare-kg",
            "12000",
            "--by",
            "SH01",
            "--delivered",
            "2024-09-02T08:00",
            "--at",
            "2024-09-02T09:00",
        )
        assert payload["net_kg"] == 40_000
        payload = call(
            db,
            capsys,
            "ballast",
            "delivery",
            "decide",
            payload["code"],
            "accepted",
            "--by",
            "SH01",
            "--at",
            "2024-09-02T10:00",
        )
        assert payload["cost_cents"] == 80_000
    payload = call(
        db,
        capsys,
        "ballast",
        "sleepers",
        "receive",
        "--supplier",
        "Timberline",
        "--supplier-batch",
        "TL-2600-A",
        "--material",
        "timber",
        "--treatment",
        "creosote",
        "--length-mm",
        "2600",
        "--quantity",
        "200",
        "--station",
        "ALP",
        "--location",
        "Sleeper stack",
        "--unit-cost",
        "45.00",
        "--life-years",
        "30",
        "--received",
        "2024-08-15",
        "--by",
        "SH01",
        "--at",
        "2024-09-01T11:00",
    )
    assert payload["code"] == "SLPB0001"
    assert payload["in_store"] == 200


def plan_and_start_job(db: Path, capsys: pytest.CaptureFixture[str]) -> str:
    payload = call(
        db,
        capsys,
        "ballast",
        "job",
        "plan",
        "Renew Alport approach",
        "--section",
        "S1",
        "--kind",
        "full_renewal",
        "--from-m",
        "1000",
        "--to-m",
        "1100",
        "--depth-mm",
        "250",
        "--possession-start",
        "2024-10-03T06:00",
        "--possession-end",
        "2024-10-05T18:00",
        "--supervisor",
        "SE01",
        "--ballast-tonnes",
        "130",
        "--sleepers",
        "150",
        "--budget",
        "12000.00",
        "--at",
        "2024-09-03T09:00",
    )
    assert payload["estimated_ballast_kg"] == 136_000
    code = str(payload["code"])
    payload = call(
        db,
        capsys,
        "ballast",
        "job",
        "approve",
        code,
        "--by",
        "SM01",
        "--at",
        "2024-09-03T10:00",
    )
    assert payload["status"] == "approved"
    payload = call(
        db,
        capsys,
        "ballast",
        "profile",
        "record",
        code,
        "--phase",
        "before",
        "--reading",
        "0:150:4:350",
        "--reading",
        "50:160:-6:380",
        "--reading",
        "100:140:2:360",
        "--by",
        "SE01",
        "--measured",
        "2024-09-20T09:00",
        "--at",
        "2024-09-20T09:00",
    )
    assert payload["within_tolerance"] is False
    payload = call(
        db,
        capsys,
        "ballast",
        "job",
        "start",
        code,
        "--by",
        "SE01",
        "--at",
        "2024-10-03T06:30",
    )
    assert payload["status"] == "in_progress"
    return code


def test_cli_source_pile_delivery_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup_line(db)
    capsys.readouterr()
    setup_yard(db, capsys)
    payload = call(
        db,
        capsys,
        "ballast",
        "stockpile",
        "show",
        "ALP1",
        "--at",
        "2024-09-02T11:00",
    )
    assert payload["balance_kg"] == 160_000
    assert payload["balance"] == "160.0t"
    assert payload["low_stock"] is False
    assert payload["stock_value_cents"] == 320_000
    payload = call(db, capsys, "ballast", "source", "list")
    assert payload["count"] == 1
    payload = call(db, capsys, "ballast", "delivery", "list", "--status", "accepted")
    assert payload["count"] == 4
    payload = call(db, capsys, "ballast", "sleepers", "list")
    assert payload["count"] == 1
    assert payload["ballast_sleeper_batches"][0]["total_cost"] == "$9,000.00"
    # Human rendering carries the same facts.
    assert run(db, *ACTOR, "ballast", "stockpile", "show", "ALP1") == 0
    out = capsys.readouterr().out
    assert "code: ALP1" in out
    assert "balance_kg: 160.0t" in out


def test_cli_rejected_delivery_and_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup_line(db)
    capsys.readouterr()
    setup_yard(db, capsys)
    payload = call(
        db,
        capsys,
        "ballast",
        "delivery",
        "book",
        "--source",
        "QRY1",
        "--stockpile",
        "ALP1",
        "--ticket",
        "WB-DIRTY",
        "--vehicle",
        "XY99 ZZZ",
        "--gross-kg",
        "40000",
        "--tare-kg",
        "12000",
        "--contamination",
        "150",
        "--by",
        "SH01",
        "--delivered",
        "2024-09-03T08:00",
        "--at",
        "2024-09-03T09:00",
    )
    code = payload["code"]
    # Over the contamination limit: a negative answer, exit 1.
    assert (
        run(
            db,
            *ACTOR,
            "ballast",
            "delivery",
            "decide",
            code,
            "accepted",
            "--by",
            "SH01",
            "--at",
            "2024-09-03T10:00",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "ballast",
        "delivery",
        "decide",
        code,
        "rejected",
        "--by",
        "SH01",
        "--reason",
        "soil through the load",
        "--at",
        "2024-09-03T10:00",
    )
    assert payload["status"] == "rejected"
    # Duplicate weighbridge ticket: conflict, exit 1.
    assert (
        run(
            db,
            *ACTOR,
            "ballast",
            "delivery",
            "book",
            "--source",
            "QRY1",
            "--stockpile",
            "ALP1",
            "--ticket",
            "WB-DIRTY",
            "--vehicle",
            "XY99 ZZZ",
            "--gross-kg",
            "40000",
            "--tare-kg",
            "12000",
            "--by",
            "SH01",
            "--at",
            "2024-09-03T11:00",
        )
        == 1
    )
    capsys.readouterr()
    # Unknown pile: unusable input, exit 2.
    assert run(db, *ACTOR, "ballast", "stockpile", "show", "NOPE") == 2
    capsys.readouterr()
    # Missing actor on a mutation: exit 2.
    assert (
        run(
            db,
            "ballast",
            "condemn",
            "ALP1",
            "--tonnes",
            "1",
            "--reason",
            "oil",
            "--by",
            "SE01",
        )
        == 2
    )
    capsys.readouterr()
    # Bad tonnes: exit 2.
    assert (
        run(
            db,
            *ACTOR,
            "ballast",
            "condemn",
            "ALP1",
            "--tonnes",
            "1.2345",
            "--reason",
            "oil",
            "--by",
            "SE01",
        )
        == 2
    )
    capsys.readouterr()


def test_cli_full_renewal_to_completion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup_line(db)
    capsys.readouterr()
    setup_yard(db, capsys)
    job = plan_and_start_job(db, capsys)
    payload = call(
        db,
        capsys,
        "ballast",
        "issue",
        job,
        "--stockpile",
        "ALP1",
        "--tonnes",
        "130",
        "--by",
        "SH01",
        "--at",
        "2024-10-03T07:00",
    )
    assert payload["outstanding_kg"] == 130_000
    payload = call(
        db,
        capsys,
        "ballast",
        "excavation",
        job,
        "--tonnes",
        "100",
        "--depth-mm",
        "250",
        "--by",
        "SH01",
        "--at",
        "2024-10-03T08:00",
    )
    assert payload["spoil_outstanding_kg"] == 100_000
    for ticket, tonnes, cost, when in (
        ("WTN-1", "40", "400.00", "2024-10-03T12:00"),
        ("WTN-2", "40", "400.00", "2024-10-04T08:00"),
        ("WTN-3", "19", "190.00", "2024-10-04T09:00"),
    ):
        payload = call(
            db,
            capsys,
            "ballast",
            "spoil",
            job,
            "--tonnes",
            tonnes,
            "--carrier",
            "HaulCo",
            "--destination",
            "Tip A",
            "--note",
            ticket,
            "--cost",
            cost,
            "--by",
            "SH01",
            "--at",
            when,
        )
    assert payload["spoil_outstanding_kg"] == 1000
    payload = call(
        db,
        capsys,
        "ballast",
        "sleeper-issue",
        job,
        "--batch",
        "SLPB0001",
        "--quantity",
        "160",
        "--by",
        "SH01",
        "--at",
        "2024-10-03T09:00",
    )
    assert payload["sleepers_outstanding"] == 160
    payload = call(
        db,
        capsys,
        "ballast",
        "sleeper-install",
        job,
        "--batch",
        "SLPB0001",
        "--quantity",
        "150",
        "--by",
        "SH01",
        "--at",
        "2024-10-04T09:30",
    )
    assert payload["sleepers_installed"] == 150
    call(
        db,
        capsys,
        "ballast",
        "sleeper-return",
        job,
        "--batch",
        "SLPB0001",
        "--quantity",
        "10",
        "--by",
        "SH01",
        "--at",
        "2024-10-04T10:00",
    )
    payload = call(
        db,
        capsys,
        "ballast",
        "place",
        job,
        "--stockpile",
        "ALP1",
        "--tonnes",
        "125",
        "--by",
        "SH01",
        "--at",
        "2024-10-04T10:30",
    )
    assert payload["placed_kg"] == 125_000
    assert payload["placed_value_cents"] == 250_000
    call(
        db,
        capsys,
        "ballast",
        "return",
        job,
        "--stockpile",
        "ALP1",
        "--tonnes",
        "5",
        "--by",
        "SH01",
        "--at",
        "2024-10-04T11:00",
    )
    for hour, lift in (("14", "30"), ("16", "15")):
        payload = call(
            db,
            capsys,
            "ballast",
            "tamping",
            job,
            "--machine",
            "Tamper 1",
            "--operator",
            "FT01",
            "--from-offset",
            "0",
            "--to-offset",
            "100",
            "--lift-mm",
            lift,
            "--at",
            f"2024-10-04T{hour}:00",
        )
    assert payload["pass_number"] == 2
    payload = call(
        db,
        capsys,
        "ballast",
        "profile",
        "record",
        job,
        "--phase",
        "after",
        "--reading",
        "0:250:3:420",
        "--reading",
        "50:255:-5:450",
        "--reading",
        "100:245:1:430",
        "--by",
        "SE01",
        "--measured",
        "2024-10-04T17:00",
        "--at",
        "2024-10-04T17:00",
    )
    assert payload["within_tolerance"] is True
    payload = call(
        db,
        capsys,
        "ballast",
        "job",
        "cost",
        job,
        "--kind",
        "plant",
        "--description",
        "Excavator hire",
        "--amount",
        "1000.00",
        "--supplier",
        "PlantCo",
        "--incurred",
        "2024-10-04",
        "--by",
        "SH01",
        "--at",
        "2024-10-04T17:30",
    )
    assert payload["job_total_cost_cents"] == 1_124_000
    payload = call(
        db,
        capsys,
        "ballast",
        "job",
        "show",
        job,
        "--at",
        "2024-10-04T18:00",
    )
    assert payload["ready_to_complete"] is True
    assert payload["total_cost"] == "$11,240.00"
    # Supervisor cannot sign off: exit 1.
    assert (
        run(
            db,
            *ACTOR,
            "ballast",
            "job",
            "complete",
            job,
            "--by",
            "SE01",
            "--at",
            "2024-10-04T18:00",
        )
        == 1
    )
    capsys.readouterr()
    payload = call(
        db,
        capsys,
        "ballast",
        "job",
        "complete",
        job,
        "--by",
        "SM02",
        "--at",
        "2024-10-04T18:00",
    )
    assert payload["status"] == "completed"
    payload = call(
        db,
        capsys,
        "ballast",
        "settlement",
        job,
        "--offset",
        "50",
        "--settlement-mm",
        "10",
        "--by",
        "SE01",
        "--measured",
        "2024-10-20T09:00",
        "--at",
        "2024-10-20T09:00",
    )
    assert payload["warning"] is False
    payload = call(
        db,
        capsys,
        "ballast",
        "section-history",
        "S1",
        "--at",
        "2024-10-21T09:00",
    )
    assert payload["renewed_metres"] == 100
    assert payload["last_renewal_job"] == job


def test_cli_stocktake_freeze_and_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup_line(db)
    capsys.readouterr()
    setup_yard(db, capsys)
    payload = call(
        db,
        capsys,
        "ballast",
        "stocktake",
        "record",
        "ALP1",
        "--counted-tonnes",
        "150",
        "--inspector",
        "SH01",
        "--checker",
        "GD01",
        "--findings",
        "pile slumped",
        "--at",
        "2024-09-05T09:00",
    )
    assert payload["status"] == "open"
    assert payload["discrepancy_kg"] == -10_000
    code = payload["code"]
    payload = call(
        db,
        capsys,
        "ballast",
        "stockpile",
        "show",
        "ALP1",
        "--at",
        "2024-09-05T10:00",
    )
    assert payload["frozen"] is True
    payload = call(db, capsys, "ballast", "due", "--at", "2024-09-05T10:00")
    kinds = {item["kind"] for item in payload["items"]}
    assert "stockpile_frozen" in kinds
    payload = call(
        db,
        capsys,
        "ballast",
        "stocktake",
        "resolve",
        code,
        "--resolution",
        "accept the count",
        "--by",
        "SM01",
        "--at",
        "2024-09-05T12:00",
    )
    assert payload["status"] == "resolved"
    payload = call(
        db,
        capsys,
        "ballast",
        "stockpile",
        "show",
        "ALP1",
        "--at",
        "2024-09-05T13:00",
    )
    assert payload["balance_kg"] == 150_000
    assert payload["frozen"] is False
    payload = call(
        db,
        capsys,
        "ballast",
        "movements",
        "--stockpile",
        "ALP1",
        "--kind",
        "stocktake_adjustment",
    )
    assert payload["count"] == 1
    assert payload["ballast_movements"][0]["pile_delta"] == -10_000
    payload = call(db, capsys, "ballast", "low-stock", "--at", "2024-09-05T13:00")
    assert payload["count"] == 0
    payload = call(db, capsys, "ballast", "report", "--at", "2024-09-05T13:00")
    assert payload["total_stock_kg"] == 150_000
    assert payload["deliveries"]["accepted"] == 4
    assert payload["sleepers_in_store"] == 200


def test_cli_transfer_condemn_and_scrap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup_line(db)
    capsys.readouterr()
    setup_yard(db, capsys)
    call(
        db,
        capsys,
        "ballast",
        "stockpile",
        "add",
        "BEX1",
        "Bexhill granite pile",
        "--station",
        "BEX",
        "--location",
        "Yard",
        "--material",
        "granite",
        "--keeper",
        "SH01",
        "--capacity-tonnes",
        "100",
        "--min-stock-tonnes",
        "10",
        "--at",
        "2024-09-05T09:00",
    )
    payload = call(
        db,
        capsys,
        "ballast",
        "transfer",
        "--from",
        "ALP1",
        "--to",
        "BEX1",
        "--tonnes",
        "30",
        "--by",
        "SH01",
        "--reason",
        "stage for Bexhill",
        "--at",
        "2024-09-05T10:00",
    )
    assert payload["to_stockpile"]["balance_kg"] == 30_000
    assert payload["value_cents"] == 60_000
    payload = call(
        db,
        capsys,
        "ballast",
        "condemn",
        "BEX1",
        "--tonnes",
        "5",
        "--reason",
        "oil contamination",
        "--by",
        "SE01",
        "--at",
        "2024-09-05T11:00",
    )
    assert payload["balance_kg"] == 25_000
    assert payload["condemned_kg"] == 5000
    payload = call(
        db,
        capsys,
        "ballast",
        "sleepers",
        "scrap",
        "SLPB0001",
        "--quantity",
        "5",
        "--reason",
        "split ends",
        "--by",
        "SH01",
        "--at",
        "2024-09-05T12:00",
    )
    assert payload["in_store"] == 195
    payload = call(
        db,
        capsys,
        "ballast",
        "source",
        "suspend",
        "QRY1",
        "--reason",
        "gradation drift",
        "--by",
        "SM01",
        "--at",
        "2024-09-06T09:00",
    )
    assert payload["status"] == "suspended"
    # Booking against a suspended source is a negative answer.
    assert (
        run(
            db,
            *ACTOR,
            "ballast",
            "delivery",
            "book",
            "--source",
            "QRY1",
            "--stockpile",
            "ALP1",
            "--ticket",
            "WB-LATE",
            "--vehicle",
            "AB12 CDE",
            "--gross-kg",
            "52000",
            "--tare-kg",
            "12000",
            "--by",
            "SH01",
            "--at",
            "2024-09-06T10:00",
        )
        == 1
    )
    capsys.readouterr()


def test_cli_job_planning_validation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    setup_line(db)
    capsys.readouterr()
    setup_yard(db, capsys)
    # Half the stone the bed needs: unusable input, exit 2.
    assert (
        run(
            db,
            *ACTOR,
            "ballast",
            "job",
            "plan",
            "Thin bed",
            "--section",
            "S1",
            "--kind",
            "full_renewal",
            "--from-m",
            "1000",
            "--to-m",
            "1100",
            "--depth-mm",
            "250",
            "--possession-start",
            "2024-10-03T06:00",
            "--possession-end",
            "2024-10-05T18:00",
            "--supervisor",
            "SE01",
            "--ballast-tonnes",
            "60",
            "--sleepers",
            "150",
            "--budget",
            "12000.00",
            "--at",
            "2024-09-03T09:00",
        )
        == 2
    )
    capsys.readouterr()
    # Bad profile reading format: exit 2.
    job = plan_and_start_job(db, capsys)
    assert (
        run(
            db,
            *ACTOR,
            "ballast",
            "profile",
            "record",
            job,
            "--phase",
            "after",
            "--reading",
            "0:250:3",
            "--by",
            "SE01",
            "--at",
            "2024-10-04T17:00",
        )
        == 2
    )
    capsys.readouterr()
    payload = call(db, capsys, "ballast", "job", "list", "--status", "in_progress")
    assert payload["count"] == 1
    payload = call(db, capsys, "ballast", "profile", "list", job)
    assert payload["count"] == 1
    assert payload["ballast_profiles"][0]["phase"] == "before"
