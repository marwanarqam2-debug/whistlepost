from datetime import date, datetime, timedelta

import pytest
from conftest import ACTOR

from whistlepost import crew, maintenance, steamings, stock, washouts
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

BASELINE = date(2024, 8, 1)


def at(day: int, hour: int, minute: int = 0, month: int = 9) -> datetime:
    return datetime(2024, month, day, hour, minute)


def setup_people(store: Store) -> None:
    for code, name in (
        ("FT01", "Fay Fitter"),
        ("SH01", "Sam Shedhand"),
        ("DR01", "Dan Driver"),
        ("FM01", "Flo Fireman"),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)
    for code, role in (("FT01", "fitter"), ("DR01", "driver"), ("FM01", "fireman")):
        crew.grant_competency(
            store,
            ACTOR,
            code,
            role=role,
            assessed_on=date(2024, 1, 1),
            expires_on=date(2025, 6, 1),
        )


def add_loco(store: Store, number: str, **kw: object) -> None:
    args: dict = {
        "kind": "steam",
        "wheel_arrangement": "4-6-0",
        "weight_kg": 64_500,
        "max_trailing_kg": 200_000,
        "max_speed_kmh": 80,
        "tractive_effort_deci_kn": 1200,
        "exam_due": date(2025, 12, 1),
        "boiler_cert_expires": date(2025, 12, 1),
    }
    args.update(kw)
    if args["kind"] == "diesel":
        args["boiler_cert_expires"] = None
    stock.add_locomotive(store, ACTOR, number=number, **args)  # type: ignore[arg-type]
    stock.set_locomotive_status(store, ACTOR, number, "operational", on=BASELINE)


def setup_fleet(store: Store) -> None:
    setup_people(store)
    add_loco(store, "7820")
    add_loco(store, "5555", wheel_arrangement="0-6-0")
    add_loco(store, "D1", kind="diesel", wheel_arrangement="B")


def baseline(store: Store, number: str = "7820", on: date = BASELINE) -> None:
    steamings.record_washout(
        store, ACTOR, locomotive_ref=number, washed_by_ref="SH01", washed_on=on
    )


def steam_days(store: Store, number: str, first: date, count: int) -> None:
    for offset in range(count):
        day = first + timedelta(days=offset)
        view = steamings.light_up(
            store,
            ACTOR,
            locomotive_ref=number,
            driver_ref="DR01",
            fireman_ref="FM01",
            lit_up_min=360,
            on=day,
        )
        steamings.dispose(
            store,
            ACTOR,
            steaming_ref=view["code"],
            disposed_min=1080,
            distance_m=50_000,
            coal_kg=800,
            water_litres=9000,
        )


def water_test(store: Store, number: str = "7820", **kw: object) -> dict:
    args: dict = {
        "locomotive_ref": number,
        "tested_by_ref": "SH01",
        "tds_ppm": 1800,
        "ph_tenths": 108,
        "hardness_mg_l": 20,
        "at": at(20, 9, month=8),
    }
    args.update(kw)
    return washouts.record_water_test(store, ACTOR, **args)  # type: ignore[arg-type]


def plan(store: Store, number: str = "7820", **kw: object) -> dict:
    args: dict = {
        "locomotive_ref": number,
        "planned_by_ref": "SH01",
        "lead_ref": "FT01",
        "planned_for": date(2024, 9, 2),
        "at": at(1, 9),
    }
    args.update(kw)
    return washouts.plan_job(store, ACTOR, **args)  # type: ignore[arg-type]


def drive_to_washed(store: Store, code: str = "WSH0001") -> None:
    washouts.drain(store, ACTOR, code, by_ref="SH01", at=at(2, 8))
    washouts.remove_plugs(store, ACTOR, code, by_ref="SH01", at=at(2, 12))
    washouts.wash(store, ACTOR, code, by_ref="SH01", at=at(2, 14))


def drive_to_steam_tested(store: Store, code: str = "WSH0001") -> dict:
    drive_to_washed(store, code)
    washouts.inspect(store, ACTOR, code, by_ref="FT01", at=at(2, 15))
    washouts.refill(store, ACTOR, code, by_ref="SH01", at=at(2, 16))
    return washouts.steam_test(
        store, ACTOR, code, by_ref="FT01", pressure_psi=180, at=at(2, 20)
    )


def test_water_verdict_bands() -> None:
    assert washouts.water_verdict(1800, 108, 20) == ("in_spec", [])
    verdict, reasons = washouts.water_verdict(3200, 108, 20)
    assert verdict == "warning" and "TDS" in reasons[0]
    assert washouts.water_verdict(3501, 108, 20)[0] == "out_of_spec"
    assert washouts.water_verdict(1800, 94, 20)[0] == "out_of_spec"
    assert washouts.water_verdict(1800, 121, 20)[0] == "out_of_spec"
    assert washouts.water_verdict(1800, 98, 20)[0] == "warning"
    assert washouts.water_verdict(1800, 108, 101)[0] == "out_of_spec"
    assert washouts.water_verdict(1800, 108, 51)[0] == "warning"
    # Worst measure wins, and every failing measure is named.
    verdict, reasons = washouts.water_verdict(4000, 90, 200)
    assert verdict == "out_of_spec" and len(reasons) == 3


def test_effective_limits_shortening_and_floors() -> None:
    assert washouts.effective_limits(0) == (28, 42)
    assert washouts.effective_limits(1) == (28, 42)
    assert washouts.effective_limits(2) == (21, 35)
    assert washouts.effective_limits(3) == (14, 28)
    assert washouts.effective_limits(10) == (7, 14)


def test_due_by_steaming_days(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    steam_days(store, "7820", date(2024, 8, 2), 28)
    day_before = washouts.locomotive_due(store, "7820", on=date(2024, 8, 28))
    assert day_before["steaming_days_since"] == 27
    assert day_before["overdue"] is False
    assert day_before["due_soon"] is True
    state = washouts.locomotive_due(store, "7820", on=date(2024, 8, 29))
    assert state["steaming_days_since"] == 28
    assert state["calendar_days_since"] == 28
    assert state["overdue"] is True
    assert "28 steaming days" in state["reason"]
    assert state["last_washout_source"] == "shed book"
    assert state["steaming_days_remaining"] == 0


def test_due_by_calendar_and_projection(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    steam_days(store, "7820", date(2024, 8, 2), 14)
    state = washouts.locomotive_due(store, "7820", on=date(2024, 8, 15))
    assert state["overdue"] is False
    assert state["calendar_deadline"] == "2024-09-12"
    assert state["recent_steaming_days_28d"] == 14
    # 14 steaming days left at 14 per 28 days projects to 12 Sep,
    # before the first calendar-overdue day, 13 Sep.
    assert state["projected_overdue_on"] == "2024-09-12"
    last_day = washouts.locomotive_due(store, "7820", on=date(2024, 9, 12))
    assert last_day["calendar_days_since"] == 42
    assert last_day["overdue"] is False
    assert last_day["due_soon"] is True
    overdue = washouts.locomotive_due(store, "7820", on=date(2024, 9, 13))
    assert overdue["overdue"] is True
    assert "43 days since washout" in overdue["reason"]
    assert overdue["days_to_calendar_deadline"] == -1


def test_no_baseline_is_overdue_and_diesel_refused(store: Store) -> None:
    setup_fleet(store)
    state = washouts.locomotive_due(store, "5555", on=date(2024, 9, 1))
    assert state["overdue"] is True
    assert state["last_washout_on"] is None
    assert "no washout on the book" in state["reason"]
    with pytest.raises(ConflictError, match="no boiler"):
        washouts.locomotive_due(store, "D1", on=date(2024, 9, 1))
    with pytest.raises(NotFoundError):
        washouts.locomotive_due(store, "NOPE", on=date(2024, 9, 1))


def test_out_of_spec_streak_shortens_interval(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    steam_days(store, "7820", date(2024, 8, 2), 14)
    for day in (10, 17, 24):
        view = water_test(store, tds_ppm=4000, at=at(day, 9, month=8))
        assert view["verdict"] == "out_of_spec"
    assert view["out_of_spec_streak"] == 3
    assert view["steaming_day_limit"] == 14
    assert view["calendar_day_limit"] == 28
    state = washouts.locomotive_due(store, "7820", on=date(2024, 8, 24))
    # 14 steaming days is nothing on the standard cycle, everything
    # on the shortened one; the calendar has not bitten yet.
    assert state["overdue"] is True
    assert state["interval_shortened"] is True
    assert "shortened by 3" in state["reason"]
    # One in-spec test breaks the streak and restores the cycle.
    water_test(store, at=at(25, 9, month=8))
    state = washouts.locomotive_due(store, "7820", on=date(2024, 8, 25))
    assert state["out_of_spec_streak"] == 0
    assert state["overdue"] is False
    assert state["due"] is False


def test_paperwork_warnings_in_due_view(store: Store) -> None:
    setup_people(store)
    add_loco(
        store,
        "9999",
        boiler_cert_expires=date(2024, 9, 20),
        exam_due=date(2024, 8, 20),
    )
    baseline(store, "9999")
    state = washouts.locomotive_due(store, "9999", on=date(2024, 9, 1))
    warnings = " ".join(state["paperwork_warnings"])
    assert "boiler certificate expires 2024-09-20 (19 days)" in warnings
    assert "exam overdue since 2024-08-20" in warnings
    assert state["boiler_cert_expires"] == "2024-09-20"


def test_plan_rules(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    steam_days(store, "7820", date(2024, 8, 2), 10)
    view = plan(store)
    assert view["code"] == "WSH0001"
    assert view["status"] == "planned"
    assert view["steaming_days_at_plan"] == 10
    assert view["calendar_days_at_plan"] == 31
    assert view["lead"] == "FT01"
    with pytest.raises(ConflictError, match="already has live washout job"):
        plan(store)
    with pytest.raises(ConflictError, match="no boiler"):
        plan(store, "D1")
    with pytest.raises(ValidationError, match="backdated"):
        plan(store, "5555", planned_for=date(2024, 8, 31))
    with pytest.raises(ValidationError, match="actor"):
        washouts.plan_job(
            store,
            None,
            locomotive_ref="5555",
            planned_by_ref="SH01",
            lead_ref="FT01",
            planned_for=date(2024, 9, 2),
            at=at(1, 9),
        )
    # Cancelling the plan frees the locomotive for a fresh job.
    cancelled = washouts.cancel_job(
        store, ACTOR, "WSH0001", reason="gala weekend", at=at(1, 10)
    )
    assert cancelled["status"] == "cancelled"
    assert plan(store)["code"] == "WSH0002"


def test_cancel_only_before_draining(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    plan(store)
    washouts.drain(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 8))
    with pytest.raises(TransitionError, match="cannot go from drained"):
        washouts.cancel_job(store, ACTOR, "WSH0001", reason="changed mind", at=at(2, 9))


def test_drain_guards(store: Store) -> None:
    setup_fleet(store)
    baseline(store, "5555", date(2024, 8, 20))
    plan(store, "5555")
    with pytest.raises(ConflictError, match="ahead of the plan"):
        washouts.drain(store, ACTOR, "WSH0001", by_ref="SH01", at=at(1, 12))
    steamings.light_up(
        store,
        ACTOR,
        locomotive_ref="5555",
        driver_ref="DR01",
        fireman_ref="FM01",
        lit_up_min=360,
        on=date(2024, 9, 2),
    )
    with pytest.raises(ConflictError, match="in steam today"):
        washouts.drain(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 12))
    steamings.dispose(
        store,
        ACTOR,
        steaming_ref="STM0001",
        disposed_min=1080,
        distance_m=10_000,
        coal_kg=200,
        water_litres=3000,
    )
    with pytest.raises(ConflictError, match="cools for 240 minutes"):
        washouts.drain(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 20))
    view = washouts.drain(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 22))
    assert view["status"] == "drained"


def test_stage_order_and_minimum_durations(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    plan(store)
    with pytest.raises(TransitionError, match="cannot go from planned to washed"):
        washouts.wash(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 8))
    washouts.drain(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 8))
    with pytest.raises(ValidationError, match="runs forwards"):
        washouts.remove_plugs(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 7))
    with pytest.raises(ConflictError, match="120 of the minimum 240"):
        washouts.remove_plugs(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 10))
    washouts.remove_plugs(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 12))
    with pytest.raises(ConflictError, match="60 of the minimum 120"):
        washouts.wash(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 13))
    washouts.wash(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 14))
    with pytest.raises(ConflictError, match="no fitter competency"):
        washouts.inspect(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 15))
    washouts.inspect(store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 15))
    washouts.refill(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 16))
    with pytest.raises(ConflictError, match="minimum 180"):
        washouts.steam_test(
            store, ACTOR, "WSH0001", by_ref="FT01", pressure_psi=180, at=at(2, 18)
        )
    view = washouts.steam_test(
        store, ACTOR, "WSH0001", by_ref="FT01", pressure_psi=180, at=at(2, 20)
    )
    assert view["steam_test_passed"] is True
    water_test(store, job_ref="WSH0001", at=at(2, 20, 10))
    with pytest.raises(ConflictError, match="minimum 30"):
        washouts.return_to_service(
            store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 20, 15)
        )
    view = washouts.return_to_service(
        store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 20, 45)
    )
    assert view["status"] == "returned_to_service"


def test_critical_finding_blocks_and_raises_defect(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    plan(store)
    with pytest.raises(ConflictError, match="while the boiler is open"):
        washouts.record_finding(
            store,
            ACTOR,
            "WSH0001",
            kind="scale",
            severity="minor",
            description="scale everywhere",
            found_by_ref="FT01",
            scale_mm_tenths=65,
            at=at(1, 10),
        )
    drive_to_washed(store)
    with pytest.raises(ValidationError, match="needs its thickness"):
        washouts.record_finding(
            store,
            ACTOR,
            "WSH0001",
            kind="scale",
            severity="minor",
            description="scale",
            found_by_ref="FT01",
            at=at(2, 14, 30),
        )
    view = washouts.record_finding(
        store,
        ACTOR,
        "WSH0001",
        kind="scale",
        severity="minor",
        description="6.5mm scale on the crown",
        found_by_ref="FT01",
        scale_mm_tenths=65,
        at=at(2, 14, 30),
    )
    finding = view["finding"]
    # The recorder said minor; 6.5mm of scale is critical, and a
    # safety defect stops the engine at once.
    assert finding["severity"] == "critical"
    assert finding["scale_mm"] == 6.5
    assert finding["defect_id"] is not None
    assert finding["defect_status"] == "open"
    assert stock.show_locomotive(store, "7820", on=date(2024, 9, 2))["status"] == (
        "maintenance"
    )
    washouts.inspect(store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 15))
    with pytest.raises(ConflictError, match="open critical findings"):
        washouts.refill(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 16))
    with pytest.raises(ConflictError, match="still open"):
        washouts.resolve_finding(
            store,
            ACTOR,
            finding["code"],
            resolution="descaled",
            resolved_by_ref="FT01",
            at=at(2, 16),
        )
    maintenance.set_defect_status(
        store,
        ACTOR,
        finding["defect_id"],
        "resolved",
        resolution="crown descaled and thickness checked",
        on=date(2024, 9, 2),
    )
    view = washouts.resolve_finding(
        store,
        ACTOR,
        finding["code"],
        resolution="descaled, re-measured at 0.4mm",
        resolved_by_ref="FT01",
        at=at(2, 16, 30),
    )
    assert view["finding"]["status"] == "resolved"
    assert view["open_critical_findings"] == 0
    washouts.refill(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 17))


def test_finding_severity_floors(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    plan(store)
    drive_to_washed(store)
    tube = washouts.record_finding(
        store,
        ACTOR,
        "WSH0001",
        kind="tube_leak",
        severity="minor",
        description="weeping tube end",
        found_by_ref="FT01",
        at=at(2, 14, 30),
    )["finding"]
    assert tube["severity"] == "major"
    assert tube["defect_id"] is None
    door = washouts.record_finding(
        store,
        ACTOR,
        "WSH0001",
        kind="mudhole_door",
        severity="minor",
        description="joint weeping",
        found_by_ref="FT01",
        raise_defect=True,
        at=at(2, 14, 40),
    )["finding"]
    assert door["severity"] == "minor"
    assert door["defect_id"] is not None
    with pytest.raises(ValidationError, match="belongs to a scale finding"):
        washouts.record_finding(
            store,
            ACTOR,
            "WSH0001",
            kind="stay_leak",
            severity="major",
            description="stay weeping",
            found_by_ref="FT01",
            scale_mm_tenths=10,
            at=at(2, 14, 50),
        )


def test_major_finding_blocks_return_not_refill(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    plan(store)
    drive_to_washed(store)
    finding = washouts.record_finding(
        store,
        ACTOR,
        "WSH0001",
        kind="fusible_plug",
        severity="major",
        description="plug lead creeping",
        found_by_ref="FT01",
        at=at(2, 14, 30),
    )["finding"]
    washouts.inspect(store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 15))
    washouts.refill(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 16))
    washouts.steam_test(
        store, ACTOR, "WSH0001", by_ref="FT01", pressure_psi=180, at=at(2, 20)
    )
    water_test(store, job_ref="WSH0001", at=at(2, 20, 30))
    with pytest.raises(ConflictError, match="open findings"):
        washouts.return_to_service(store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 21))
    washouts.resolve_finding(
        store,
        ACTOR,
        finding["code"],
        resolution="new fusible plug fitted",
        resolved_by_ref="FT01",
        at=at(2, 21, 5),
    )
    view = washouts.return_to_service(
        store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 21, 15)
    )
    assert view["status"] == "returned_to_service"


def test_steam_test_failures_are_recorded(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    plan(store)
    drive_to_washed(store)
    washouts.inspect(store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 15))
    washouts.refill(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 16))
    failed = washouts.steam_test(
        store,
        ACTOR,
        "WSH0001",
        by_ref="FT01",
        pressure_psi=180,
        leaks_found=2,
        at=at(2, 20),
    )
    assert failed["steam_test_passed"] is False
    assert failed["status"] == "refilled"
    assert failed["steam_test_attempts"] == 1
    failed = washouts.steam_test(
        store, ACTOR, "WSH0001", by_ref="FT01", pressure_psi=90, at=at(2, 21)
    )
    assert failed["steam_test_passed"] is False
    assert failed["steam_test_attempts"] == 2
    passed = washouts.steam_test(
        store, ACTOR, "WSH0001", by_ref="FT01", pressure_psi=180, at=at(2, 22)
    )
    assert passed["steam_test_passed"] is True
    assert passed["steam_test_attempts"] == 3
    stages = [s["stage"] for s in washouts.show_job(store, "WSH0001")["stages"]]
    assert stages.count("steam_test_failed") == 2


def test_return_guards_and_cycle_reset(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    steam_days(store, "7820", date(2024, 8, 2), 10)
    plan(store)
    drive_to_steam_tested(store)
    with pytest.raises(ConflictError, match="no boiler-water test"):
        washouts.return_to_service(store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 21))
    water_test(store, tds_ppm=4000, job_ref="WSH0001", at=at(2, 21, 5))
    with pytest.raises(ConflictError, match="out of spec"):
        washouts.return_to_service(
            store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 21, 10)
        )
    water_test(
        store,
        job_ref="WSH0001",
        chemical="tannin compound",
        dose_g=2500,
        at=at(2, 21, 15),
    )
    view = washouts.return_to_service(
        store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 21, 30)
    )
    assert view["status"] == "returned_to_service"
    assert view["washout_cycle_reset_on"] == "2024-09-02"
    assert view["turnaround_minutes"] == 13 * 60 + 30
    # The shed book now counts from the returned job.
    state = washouts.locomotive_due(store, "7820", on=date(2024, 9, 3))
    assert state["last_washout_on"] == "2024-09-02"
    assert state["last_washout_source"] == "washout job WSH0001"
    assert state["steaming_days_since"] == 0
    assert state["overdue"] is False
    shed = steamings.washout_state(
        store, stock.get_locomotive(store, "7820"), date(2024, 9, 3)
    )
    assert shed["last_washout_on"] == "2024-09-02"
    assert shed["washout_overdue"] is False


def test_return_refused_on_expired_certificate(store: Store) -> None:
    setup_people(store)
    add_loco(store, "9999", boiler_cert_expires=date(2024, 9, 3))
    baseline(store, "9999")
    plan(store, "9999")
    drive_to_steam_tested(store)
    water_test(store, "9999", job_ref="WSH0001", at=at(2, 20, 30))
    with pytest.raises(FitnessError, match="boiler certificate expired"):
        washouts.return_to_service(store, ACTOR, "WSH0001", by_ref="FT01", at=at(4, 9))


def test_cost_arithmetic(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    plan(store)
    drive_to_steam_tested(store)
    water_test(store, job_ref="WSH0001", at=at(2, 20, 30))
    washouts.return_to_service(store, ACTOR, "WSH0001", by_ref="FT01", at=at(2, 21))
    washouts.record_cost(
        store,
        ACTOR,
        "WSH0001",
        kind="labour",
        labour_minutes=600,
        rate_cents_per_hour=2500,
        at=at(3, 9),
    )
    washouts.record_cost(
        store,
        ACTOR,
        "WSH0001",
        kind="chemicals",
        chemical_kg_tenths=125,
        price_cents_per_kg=840,
        at=at(3, 9),
    )
    washouts.record_cost(
        store,
        ACTOR,
        "WSH0001",
        kind="water",
        water_litres=18_000,
        price_cents_per_kl=250,
        at=at(3, 9),
    )
    view = washouts.record_cost(
        store, ACTOR, "WSH0001", kind="other", amount_cents=1234, at=at(3, 9)
    )
    costs = view["costs"]
    assert costs["labour_cents"] == 25_000
    assert costs["chemicals_cents"] == 10_500
    assert costs["water_cents"] == 4_500
    assert costs["total_cents"] == 41_234
    assert costs["total"] == "$412.34"
    assert costs["labour_minutes"] == 600
    assert costs["chemical_kg"] == 12.5
    # Half-up rounding, exactly once.
    rounding = washouts.record_cost(
        store,
        ACTOR,
        "WSH0001",
        kind="labour",
        labour_minutes=7,
        rate_cents_per_hour=1000,
        at=at(3, 10),
    )
    assert rounding["costs"]["labour_cents"] == 25_117
    with pytest.raises(ValidationError, match="disagrees with the arithmetic"):
        washouts.record_cost(
            store,
            ACTOR,
            "WSH0001",
            kind="labour",
            labour_minutes=60,
            rate_cents_per_hour=2500,
            amount_cents=9999,
            at=at(3, 11),
        )
    with pytest.raises(ValidationError, match="does not belong"):
        washouts.record_cost(
            store,
            ACTOR,
            "WSH0001",
            kind="other",
            amount_cents=100,
            labour_minutes=60,
            at=at(3, 11),
        )
    summary = washouts.costs_summary(store, "WSH0001")
    assert summary["total_cents"] == 41_351


def test_water_test_rules(store: Store) -> None:
    setup_fleet(store)
    baseline(store)
    plan(store)
    with pytest.raises(ConflictError, match="no boiler"):
        water_test(store, "D1")
    with pytest.raises(ValidationError, match="names its chemical"):
        water_test(store, dose_g=100)
    with pytest.raises(ValidationError, match="not a dose"):
        water_test(store, chemical="tannin compound")
    with pytest.raises(ValidationError, match="not 5555"):
        water_test(store, "5555", job_ref="WSH0001")
    view = water_test(
        store, chemical="tannin compound", dose_g=2500, sample_point="tender"
    )
    assert view["code"] == "WTST0001"
    assert view["dose_kg"] == 2.5
    assert view["ph"] == 10.8
    rows = washouts.list_water_tests(store, locomotive_ref="7820", verdict="in_spec")
    assert len(rows) == 1


def test_due_list_report_and_compliance(store: Store) -> None:
    setup_fleet(store)
    baseline(store)  # 7820, calendar-overdue by 13 Sep
    baseline(store, "5555", date(2024, 8, 20))
    plan(store, "5555", planned_for=date(2024, 9, 2))
    washouts.drain(store, ACTOR, "WSH0001", by_ref="SH01", at=at(2, 8))
    due = washouts.due_list(store, on=date(2024, 9, 13))
    assert due["steam_locomotives"] == 2
    assert [s["locomotive"] for s in due["overdue"]] == ["7820"]
    assert [s["locomotive"] for s in due["in_washout"]] == ["5555"]
    assert due["in_washout"][0]["live_job_status"] == "drained"
    # Drained eleven days ago: stale, and steaming it anyway is flagged.
    compliance = washouts.compliance(store, "WSH0001", now=at(13, 9))
    assert compliance["compliant"] is False
    assert any("still not returned" in p for p in compliance["problems"])
    steamings.light_up(
        store,
        ACTOR,
        locomotive_ref="5555",
        driver_ref="DR01",
        fireman_ref="FM01",
        lit_up_min=360,
        on=date(2024, 9, 3),
    )
    compliance = washouts.compliance(store, "WSH0001", now=at(13, 9))
    assert any("while drained" in p for p in compliance["problems"])
    report = washouts.report(store, on=date(2024, 9, 13))
    assert report["jobs"] == 1
    assert report["live_jobs"] == 1
    assert report["overdue_count"] == 1
    assert report["in_washout_count"] == 1
    assert report["average_turnaround_hours"] is None
    jobs = washouts.list_jobs(store, status="drained")
    assert [j["code"] for j in jobs] == ["WSH0001"]
    show = washouts.show_job(store, "WSH0001", now=at(13, 9))
    assert [s["stage"] for s in show["stages"]] == ["planned", "drained"]
    assert show["due"]["locomotive"] == "5555"
