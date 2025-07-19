from datetime import date, datetime

import pytest
from conftest import ACTOR

from whistlepost import adhesion, crew, stock, trains
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

DAY = date(2026, 10, 5)  # leaf-fall season


def at(hour: int, minute: int, day: int = 5) -> datetime:
    return datetime(2026, 10, day, hour, minute)


def setup_people(store: Store) -> None:
    people = (
        ("SM01", "Sue Stationmaster", "station_master"),
        ("SG01", "Sid Signalman", "signalman"),
        ("DR01", "Dan Driver", "driver"),
        ("DR02", "Dee Driver", "driver"),
        ("FM01", "Flo Fireman", "fireman"),
        ("FT01", "Fred Fitter", "fitter"),
    )
    for code, name, role in people:
        crew.add_person(store, ACTOR, code=code, name=name)
        crew.grant_competency(
            store,
            ACTOR,
            code,
            role=role,
            assessed_on=date(2026, 1, 1),
            expires_on=date(2027, 6, 1),
        )
    crew.add_person(store, ACTOR, code="XX01", name="Xan Nobody")
    for section in ("S1", "S2"):
        crew.grant_route_knowledge(
            store, ACTOR, "DR01", section_ref=section, expires_on=date(2027, 6, 1)
        )


def add_loco(store: Store, number: str, **kw: object) -> None:
    args: dict = {
        "kind": "diesel",
        "wheel_arrangement": "B",
        "weight_kg": 40_000,
        "max_trailing_kg": 150_000,
        "max_speed_kmh": 60,
        "tractive_effort_deci_kn": 900,
        "exam_due": date(2027, 12, 1),
    }
    args.update(kw)
    stock.add_locomotive(store, ACTOR, number=number, **args)  # type: ignore[arg-type]
    stock.set_locomotive_status(store, ACTOR, number, "operational", on=DAY)


def setup_railway(store: Store) -> None:
    setup_people(store)
    add_loco(store, "8137")  # diesel treatment engine
    add_loco(
        store,
        "7820",
        kind="steam",
        wheel_arrangement="4-6-0",
        weight_kg=64_500,
        max_trailing_kg=200_000,
        boiler_cert_expires=date(2027, 12, 1),
    )
    add_loco(store, "D98")
    stock.set_locomotive_status(store, ACTOR, "D98", "maintenance", on=DAY)
    stock.add_vehicle(
        store,
        ACTOR,
        number="C1",
        kind="carriage",
        weight_kg=30_000,
        length_m=17,
        brake_type="vacuum",
        exam_due=date(2027, 12, 1),
        seats=60,
    )
    stock.set_vehicle_status(store, ACTOR, "C1", "operational", on=DAY)
    trains.create_formation(
        store, ACTOR, code="F1", purpose="passenger", locomotive="7820"
    )
    trains.add_vehicle_to_formation(store, ACTOR, "F1", "C1")
    trains.set_formation_status(store, ACTOR, "F1", "ready", on=DAY)
    trains.plan_service(
        store,
        ACTOR,
        code="SVC1",
        service_date=DAY,
        formation_ref="F1",
        from_station="ALP",
        to_station="CIN",
        depart_min=600,
        arrive_min=660,
    )
    trains.plan_service(
        store,
        ACTOR,
        code="SVC2",
        service_date=DAY,
        formation_ref="F1",
        from_station="CIN",
        to_station="ALP",
        depart_min=780,
        arrive_min=840,
    )


def report(store: Store, **kw: object) -> dict:
    args: dict = {
        "section_ref": "S1",
        "condition": "leaf_mulch",
        "severity": "severe",
        "effect": "both",
        "service_ref": "SVC1",
        "reported_by_ref": "DR01",
        "chainage_m": 3200,
        "overrun_m": 45,
        "description": "Slid past the Bexhill distant",
        "at": at(10, 20),
    }
    args.update(kw)
    return adhesion.report_adhesion(store, ACTOR, **args)  # type: ignore[arg-type]


def assess(store: Store, code: str = "ADH0001", **kw: object) -> dict:
    args: dict = {"assessed_by_ref": "SM01", "at": at(10, 35)}
    args.update(kw)
    return adhesion.assess(store, ACTOR, code, **args)  # type: ignore[arg-type]


def restrict(store: Store, code: str = "ADH0001", **kw: object) -> dict:
    args: dict = {
        "imposed_by_ref": "SG01",
        "max_speed_kmh": 10,
        "valid_minutes": 720,
        "at": at(10, 40),
    }
    args.update(kw)
    return adhesion.impose_restriction(  # type: ignore[arg-type]
        store, ACTOR, code, **args
    )


def sander_ok(store: Store, loco: str = "8137", **kw: object) -> dict:
    args: dict = {
        "locomotive_ref": loco,
        "checked_by_ref": "FT01",
        "sand_level_pct_before": 80,
        "nozzle_test": "pass",
        "at": at(8, 0),
    }
    args.update(kw)
    return adhesion.record_sander_check(store, ACTOR, **args)  # type: ignore[arg-type]


def plan(store: Store, code: str = "ADH0001", **kw: object) -> dict:
    args: dict = {
        "locomotive_ref": "8137",
        "driver_ref": "DR01",
        "planned_at": at(13, 0),
        "at": at(11, 0),
    }
    args.update(kw)
    return adhesion.plan_treatment(store, ACTOR, code, **args)  # type: ignore[arg-type]


def drive_to_treated(store: Store) -> dict:
    report(store)
    assess(store)
    restrict(store)
    sander_ok(store)
    planned = plan(store)
    return adhesion.complete_treatment(
        store,
        ACTOR,
        planned["planned_treatment"]["code"],
        duration_minutes=90,
        at=at(14, 30),
    )


def test_report_rules(line_store: Store) -> None:
    setup_railway(line_store)
    view = report(line_store)
    assert view["code"] == "ADH0001"
    assert view["status"] == "reported"
    assert view["season"] == "leaf_fall"
    assert view["severity_cap_kmh"] == 10
    assert view["line_speed_kmh"] == 40
    assert view["service"] == "SVC1"
    # A slide without an overrun, and an overrun without a slide.
    with pytest.raises(ValidationError, match="overrun"):
        report(line_store, effect="wheelslide", overrun_m=0, at=at(10, 25))
    with pytest.raises(ValidationError, match="overrun"):
        report(line_store, effect="wheelslip", overrun_m=10, at=at(10, 25))
    # Chainage beyond the section, and a reporter with no competency.
    with pytest.raises(ValidationError, match="beyond section"):
        report(line_store, chainage_m=9999, at=at(10, 25))
    with pytest.raises(ConflictError, match="none of"):
        report(line_store, reported_by_ref="XX01", at=at(10, 25))
    with pytest.raises(ValidationError, match="actor"):
        adhesion.report_adhesion(
            line_store,
            None,
            section_ref="S1",
            condition="dew",
            severity="minor",
            at=at(10, 25),
        )


def test_assessment_and_restriction_caps(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    # Restriction before assessment is refused.
    with pytest.raises(ConflictError, match="once assessed"):
        restrict(line_store)
    # Only station master / signalman assess.
    with pytest.raises(ConflictError, match="none of"):
        assess(line_store, assessed_by_ref="DR01")
    # Recommended ceiling above the severe cap (10) is refused.
    with pytest.raises(ValidationError, match="caps speed at 10"):
        assess(line_store, recommended_max_kmh=15)
    view = assess(line_store, recommended_max_kmh=10)
    assert view["status"] == "assessed"
    assert view["restriction_required"] is True
    with pytest.raises(TransitionError):
        assess(line_store)
    # Above the severity cap, and at line speed, both refused.
    with pytest.raises(ValidationError, match="caps speed at 10"):
        restrict(line_store, max_speed_kmh=15)
    with pytest.raises(ValidationError, match="not a restriction"):
        restrict(line_store, max_speed_kmh=40)
    view = restrict(line_store)
    assert view["status"] == "restricted"
    imposed = view["imposed_restriction"]
    assert imposed["code"] == "ADHR0001"
    assert imposed["in_force"] is True
    assert imposed["valid_until"] == "2026-10-05T22:40"


def test_restriction_overlap_and_supersede(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    assess(line_store)
    restrict(line_store)
    # A second report on the same section cannot quietly overlap.
    report(
        line_store,
        service_ref="SVC2",
        severity="moderate",
        effect="wheelslip",
        overrun_m=0,
        at=at(11, 0),
    )
    assess(line_store, "ADH0002", at=at(11, 5))
    with pytest.raises(ConflictError, match="supersede"):
        restrict(line_store, "ADH0002", max_speed_kmh=20, at=at(11, 10))
    view = restrict(
        line_store, "ADH0002", max_speed_kmh=20, supersede=True, at=at(11, 10)
    )
    assert view["status"] == "restricted"
    rows = adhesion.list_restrictions(line_store, section_ref="S1", now=at(11, 15))
    assert [(r["code"], r["status"]) for r in rows] == [
        ("ADHR0001", "superseded"),
        ("ADHR0002", "active"),
    ]
    in_force = adhesion.restrictions_in_force(line_store, at(11, 15))
    assert in_force["count"] == 1
    assert in_force["slowest_kmh"] == 20
    assert in_force["sections_affected"] == ["S1"]
    # Half-open windows: at the exact expiry minute it is not in force.
    assert adhesion.restrictions_in_force(line_store, at(23, 10))["count"] == 0


def test_sander_check_derivation_and_gating(line_store: Store) -> None:
    setup_railway(line_store)
    # Failed nozzle derives a failed result and flags the engine.
    failed = sander_ok(line_store, nozzle_test="fail", sand_level_pct_before=60)
    assert failed["result"] == "failed"
    status = adhesion.sander_status(line_store, "8137", now=at(9, 0))
    assert status["ready"] is False
    assert "failed" in status["problems"][0]
    # Low sand fails even with clear nozzles; refill arithmetic is checked.
    low = sander_ok(
        line_store,
        loco="7820",
        sand_level_pct_before=10,
        refilled_kg=50,
        sand_level_pct_after=20,
    )
    assert low["result"] == "failed"
    with pytest.raises(ValidationError, match="stayed"):
        sander_ok(
            line_store,
            loco="7820",
            sand_level_pct_before=20,
            refilled_kg=50,
            sand_level_pct_after=20,
            at=at(9, 30),
        )
    with pytest.raises(ConflictError, match="already has sander check"):
        sander_ok(line_store)  # same engine, same minute as the first
    # A passing check eight days before the run is stale.
    report(line_store)
    assess(line_store)
    restrict(line_store)
    add_loco(line_store, "D97")
    sander_ok(line_store, loco="D97", at=datetime(2026, 9, 27, 8, 0))
    with pytest.raises(FitnessError, match="days old"):
        plan(line_store, locomotive_ref="D97")
    # A fresh pass unblocks planning.
    sander_ok(line_store, loco="D97", at=at(11, 30))
    planned = plan(line_store, locomotive_ref="D97")
    assert planned["planned_treatment"]["status"] == "planned"


def test_treatment_gates_and_exact_costing(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    assess(line_store)
    restrict(line_store)
    # No sander check at all blocks the run.
    with pytest.raises(FitnessError, match="no sander check"):
        plan(line_store)
    sander_ok(line_store)
    # Unfit engine, driver without route knowledge, steam w/o fireman.
    sander_ok(line_store, loco="D98")
    with pytest.raises(FitnessError, match="not operational"):
        plan(line_store, locomotive_ref="D98")
    with pytest.raises(ConflictError, match="route knowledge"):
        plan(line_store, driver_ref="DR02")
    sander_ok(line_store, loco="7820")
    with pytest.raises(ValidationError, match="needs a fireman"):
        plan(line_store, locomotive_ref="7820")
    view = plan(line_store)
    planned = view["planned_treatment"]
    # 6400m at 250ml/100m is exactly 16000ml.
    assert planned["planned_gel_ml"] == 16_000
    assert adhesion.planned_gel_ml(5500, 250) == 13_750
    assert adhesion.planned_gel_ml(1, 250) == 3  # rounds up
    # One planned run per report and per locomotive.
    with pytest.raises(ConflictError, match="already has planned"):
        plan(line_store, at=at(11, 5))
    # Gel far from plan is refused; exact costing on completion.
    with pytest.raises(ValidationError, match="outside half"):
        adhesion.complete_treatment(
            line_store,
            ACTOR,
            planned["code"],
            duration_minutes=90,
            gel_used_ml=1000,
            at=at(14, 30),
        )
    done = adhesion.complete_treatment(
        line_store,
        ACTOR,
        planned["code"],
        duration_minutes=90,
        at=at(14, 30),
    )
    assert done["status"] == "treated"
    completed = done["completed_treatment"]
    # Gel 16000ml at 450c/litre = 7200c; 90min at 8500c/h = 12750c.
    assert completed["gel_cost_cents"] == 7200
    assert completed["loco_cost_cents"] == 12_750
    assert completed["total_cost_cents"] == 19_950
    assert completed["total_cost"] == "$199.50"
    with pytest.raises(TransitionError):
        adhesion.complete_treatment(
            line_store, ACTOR, planned["code"], duration_minutes=10, at=at(15, 0)
        )


def test_retest_clearance_and_failure_loop(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    assess(line_store)
    restrict(line_store)
    # A pass before any treatment cannot clear a restricted report.
    with pytest.raises(ConflictError, match="no treatment has completed"):
        adhesion.record_retest(
            line_store,
            ACTOR,
            "ADH0001",
            checked_by_ref="DR01",
            passed=True,
            at=at(12, 0),
        )
    sander_ok(line_store)
    planned = plan(line_store)
    adhesion.complete_treatment(
        line_store,
        ACTOR,
        planned["planned_treatment"]["code"],
        duration_minutes=60,
        at=at(14, 0),
    )
    # Failed retest: back to restricted, restriction still in force.
    failed = adhesion.record_retest(
        line_store,
        ACTOR,
        "ADH0001",
        checked_by_ref="DR01",
        passed=False,
        at=at(15, 0),
    )
    assert failed["status"] == "restricted"
    assert failed["last_retest_passed"] is False
    assert adhesion.restrictions_in_force(line_store, at(15, 5))["count"] == 1
    # Second run, then a pass clears and lifts the restriction.
    planned2 = plan(line_store, planned_at=at(16, 0), at=at(15, 10))
    adhesion.complete_treatment(
        line_store,
        ACTOR,
        planned2["planned_treatment"]["code"],
        duration_minutes=60,
        at=at(17, 0),
    )
    cleared = adhesion.record_retest(
        line_store,
        ACTOR,
        "ADH0001",
        checked_by_ref="SG01",
        passed=True,
        kind="inspection",
        at=at(17, 30),
    )
    assert cleared["status"] == "cleared"
    assert cleared["lifted_restrictions"] == ["ADHR0001"]
    assert cleared["retest_count"] == 2
    assert adhesion.restrictions_in_force(line_store, at(17, 35))["count"] == 0
    closed = adhesion.close_report(line_store, ACTOR, "ADH0001", at=at(18, 0))
    assert closed["status"] == "closed"
    assert closed["compliance"]["compliant"] is True


def test_no_restriction_path_and_cancellation(line_store: Store) -> None:
    setup_railway(line_store)
    report(
        line_store,
        severity="minor",
        effect="wheelslip",
        overrun_m=0,
        condition="dew",
    )
    with pytest.raises(ValidationError, match="no restriction|belongs"):
        assess(line_store, restriction_required=False, recommended_max_kmh=20)
    assess(line_store, restriction_required=False)
    with pytest.raises(ConflictError, match="needing no restriction"):
        restrict(line_store, max_speed_kmh=20)
    cleared = adhesion.record_retest(
        line_store,
        ACTOR,
        "ADH0001",
        checked_by_ref="SM01",
        passed=True,
        kind="inspection",
        at=at(12, 0),
    )
    assert cleared["status"] == "cleared"
    # Cancellation only before a restriction; reason required.
    report(line_store, at=at(12, 30), service_ref="SVC2")
    with pytest.raises(ValidationError, match="reason"):
        adhesion.cancel_report(line_store, ACTOR, "ADH0002", reason=" ", at=at(12, 40))
    cancelled = adhesion.cancel_report(
        line_store,
        ACTOR,
        "ADH0002",
        reason="False alarm, railhead dry",
        at=at(12, 40),
    )
    assert cancelled["status"] == "cancelled"


def test_delay_attribution_and_ranking(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    delay = adhesion.record_delay(
        line_store,
        ACTOR,
        section_ref="S1",
        service_ref="SVC1",
        delay_minutes=18,
        cause="wheelslide",
        report_ref="ADH0001",
        recorded_by_ref="SG01",
        at=at(11, 30),
    )
    assert delay["code"] == "ADHD0001"
    assert delay["season"] == "leaf_fall"
    with pytest.raises(ConflictError, match="already has adhesion delay"):
        adhesion.record_delay(
            line_store,
            ACTOR,
            section_ref="S1",
            service_ref="SVC1",
            delay_minutes=5,
            cause="restriction",
            at=at(11, 40),
        )
    adhesion.record_delay(
        line_store,
        ACTOR,
        section_ref="S2",
        service_ref="SVC1",
        delay_minutes=7,
        cause="cautious_running",
        at=at(11, 45),
    )
    adhesion.record_delay(
        line_store,
        ACTOR,
        section_ref="S1",
        service_ref="SVC2",
        delay_minutes=12,
        cause="restriction",
        at=at(13, 30),
    )
    summary = adhesion.delay_summary(line_store)
    assert summary["total_delay_minutes"] == 37
    assert summary["worst_section"] == "S1"
    assert summary["by_section"][0] == {
        "section": "S1",
        "delay_minutes": 30,
        "rows": 2,
    }
    assert summary["by_cause"]["restriction"] == 12
    assert adhesion.delay_summary(line_store, season="winter")["delay_rows"] == 0
    view = adhesion.show_report(line_store, "ADH0001", now=at(14, 0))
    assert view["delay_minutes"] == 18
    assert len(view["delay_detail"]) == 1


def test_overdue_due_and_digest(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    # Unassessed past the hour shows in due and compliance.
    due = adhesion.due_list(line_store, now=at(12, 0))
    assert due["awaiting_assessment"] == ["ADH0001"]
    assert (
        adhesion.compliance(line_store, "ADH0001", now=at(12, 0))["compliant"] is False
    )
    assess(line_store, at=at(12, 5))
    restrict(line_store, valid_minutes=2880, at=at(12, 10))
    # Restriction older than 12h with no completed treatment: overdue.
    later = at(1, 0, day=6)
    view = adhesion.show_report(line_store, "ADH0001", now=later)
    assert view["overdue_treatment"]["overdue"] is True
    due = adhesion.due_list(line_store, now=later)
    assert due["overdue_treatment"] == ["ADH0001"]
    # Operational engines with no sander check are flagged.
    flagged = {f["locomotive"] for f in due["sander_flagged_locomotives"]}
    assert "8137" in flagged
    digest = adhesion.report(line_store, now=at(13, 0))
    assert digest["reports"] == 1
    assert digest["open"] == 1
    assert digest["by_condition"] == {"leaf_mulch": 1}
    assert digest["restrictions_in_force"] == 1
    listed = adhesion.list_reports(
        line_store, status="restricted", section_ref="S1", now=at(13, 0)
    )
    assert [r["code"] for r in listed] == ["ADH0001"]


def test_full_lifecycle_digest_money(line_store: Store) -> None:
    setup_railway(line_store)
    done = drive_to_treated(line_store)
    assert done["treatments"]["total_cost_cents"] == 19_950
    cleared = adhesion.record_retest(
        line_store,
        ACTOR,
        "ADH0001",
        checked_by_ref="DR01",
        passed=True,
        at=at(15, 0),
    )
    assert cleared["minutes_to_clear"] == 280
    digest = adhesion.report(line_store, now=at(16, 0))
    assert digest["treatments_completed"] == 1
    assert digest["gel_used_ml"] == 16_000
    assert digest["treatment_cost"] == "$199.50"
    assert digest["average_minutes_to_clear"] == 280.0
    assert adhesion.season_of(date(2026, 1, 15)) == "winter"
    assert adhesion.parse_moment("2026-10-05 10:20") == at(10, 20)
    with pytest.raises(ValidationError, match="invalid moment"):
        adhesion.parse_moment("next Tuesday")
