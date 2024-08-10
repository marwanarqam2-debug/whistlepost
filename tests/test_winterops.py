from datetime import date, datetime

import pytest
from conftest import ACTOR

from whistlepost import crew, stock, weather, winterops
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store


def at(day: int, hour: int, minute: int = 0, month: int = 12) -> datetime:
    return datetime(2024, month, day, hour, minute)


def setup_people(store: Store) -> None:
    for code, name, role in (
        ("SM01", "Sue Master", "station_master"),
        ("SM02", "Second Master", "station_master"),
        ("SG01", "Sid Signalman", "signalman"),
        ("DR01", "Dan Driver", "driver"),
        ("DR02", "Dora Driver", "driver"),
        ("GD01", "Gail Guard", "guard"),
        ("FT01", "Fred Fitter", "fitter"),
        ("ST01", "Sana Technician", "signalling_technician"),
        ("SE01", "Erin Examiner", "structures_examiner"),
        ("SH01", "Sam Shedhand", None),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)
        if role is not None:
            crew.grant_competency(
                store,
                ACTOR,
                code,
                role=role,
                assessed_on=date(2024, 1, 1),
                expires_on=date(2025, 6, 1),
            )


def setup_assets(store: Store) -> None:
    """Plough examined, heater tested, water lagged, salt stocked."""
    setup_people(store)
    stock.add_locomotive(
        store,
        ACTOR,
        number="7820",
        kind="steam",
        wheel_arrangement="4-6-0",
        weight_kg=64_500,
        max_trailing_kg=200_000,
        max_speed_kmh=80,
        tractive_effort_deci_kn=1200,
        exam_due=date(2025, 12, 1),
        boiler_cert_expires=date(2025, 12, 1),
    )
    stock.set_locomotive_status(
        store, ACTOR, "7820", "operational", on=date(2024, 10, 1)
    )
    winterops.add_plough(
        store,
        ACTOR,
        code="PL01",
        name="Alport plough",
        kind="loco_mounted",
        home_station_ref="ALP",
        blade_width_mm=2800,
        max_depth_mm=400,
        exam_due_on=date(2024, 10, 20),
        locomotive_ref="7820",
        at=at(1, 9, month=10),
    )
    winterops.record_plough_exam(
        store,
        ACTOR,
        "PL01",
        examiner_ref="FT01",
        result="pass",
        blade_wear_mm=12,
        next_due_on=date(2025, 10, 1),
        cost_cents=15_000,
        at=at(2, 9, month=10),
    )
    winterops.add_heater(
        store,
        ACTOR,
        code="HT01",
        station_ref="ALP",
        points_label="No 3 points",
        installed_on=date(2023, 9, 1),
        at=at(1, 10, month=10),
    )
    winterops.add_heater(
        store,
        ACTOR,
        code="HT02",
        station_ref="BEX",
        points_label="Loop points",
        kind="gas",
        installed_on=date(2023, 9, 1),
        at=at(1, 10, month=10),
    )
    winterops.record_heater_test(
        store,
        ACTOR,
        "HT01",
        tester_ref="ST01",
        result="pass",
        rail_temp_c_x10=40,
        at=at(3, 9, month=10),
    )
    winterops.add_water_point(
        store,
        ACTOR,
        code="WC01",
        station_ref="ALP",
        kind="water_column",
        location="Platform end",
        lagged=True,
    )
    winterops.add_deicer_store(
        store,
        ACTOR,
        code="SALT1",
        name="Alport salt store",
        station_ref="ALP",
        keeper_ref="SM01",
        material="rock_salt",
        min_level=500,
        capacity=5000,
        at=at(1, 11, month=10),
    )
    winterops.receive_deicer(
        store,
        ACTOR,
        "SALT1",
        quantity=2000,
        by_ref="SM01",
        unit_cost_cents=18,
        reason="season delivery",
        at=at(4, 9, month=10),
    )


def setup_plan(store: Store, *, ready: bool = True) -> dict:
    setup_assets(store)
    plan = winterops.add_plan(
        store,
        ACTOR,
        code="W2627",
        season_label="2024/27 winter",
        starts_on=date(2024, 11, 1),
        ends_on=date(2025, 3, 31),
        coordinator_ref="SM01",
        budget_cents=500_000,
        at=at(5, 9, month=10),
    )
    for kind, description, owner in (
        ("snowplough", "Examine PL01 blade", "FT01"),
        ("points_heater", "Test HT01 and HT02", "ST01"),
        ("deicer_stock", "Stock salt above minimum", "SM01"),
        ("water_column", "Lag WC01", "FT01"),
        ("crew_standby", "Name standby crew", "SM01"),
        ("icicle_inspection", "Inspect Cinderford cutting", "SE01"),
    ):
        winterops.add_plan_item(
            store,
            ACTOR,
            plan_ref="W2627",
            kind=kind,
            description=description,
            owner_ref=owner,
            due_on=date(2024, 10, 31),
            at=at(5, 10, month=10),
        )
    if ready:
        for index in range(1, 7):
            winterops.set_plan_item(
                store,
                ACTOR,
                f"WITM{index:04d}",
                "done",
                by_ref="SM01",
                evidence="done and witnessed",
                cost_cents=1000 * index,
                at=at(20, 9, month=10),
            )
        plan = winterops.set_plan_status(
            store, ACTOR, "W2627", "ready", by_ref="SM01", at=at(21, 9, month=10)
        )
        plan = winterops.set_plan_status(
            store, ACTOR, "W2627", "active", by_ref="SM01", at=at(1, 9, month=11)
        )
    return plan


def storm_forecast(store: Store) -> dict:
    return winterops.record_forecast(
        store,
        ACTOR,
        source="Met Office",
        valid_from=at(11, 0),
        valid_to=at(13, 0),
        min_temp_c_x10=-60,
        snow_mm=120,
        ice_risk="high",
        wind_kmh=45,
        plan_ref="W2627",
        recorded_by_ref="SG01",
        at=at(10, 18),
    )


def test_plan_registration_rules(line_store: Store) -> None:
    setup_people(line_store)
    with pytest.raises(ConflictError, match="no live"):
        winterops.add_plan(
            line_store,
            ACTOR,
            code="W2627",
            season_label="Winter",
            starts_on=date(2024, 11, 1),
            ends_on=date(2025, 3, 31),
            coordinator_ref="SH01",
            at=at(1, 9, month=10),
        )
    with pytest.raises(ValidationError, match="reopen depth"):
        winterops.add_plan(
            line_store,
            ACTOR,
            code="W2627",
            season_label="Winter",
            starts_on=date(2024, 11, 1),
            ends_on=date(2025, 3, 31),
            coordinator_ref="SM01",
            suspend_depth_mm=100,
            reopen_depth_mm=100,
            at=at(1, 9, month=10),
        )
    with pytest.raises(ValidationError, match="actor is required"):
        winterops.add_plan(
            line_store,
            None,
            code="W2627",
            season_label="Winter",
            starts_on=date(2024, 11, 1),
            ends_on=date(2025, 3, 31),
            coordinator_ref="SM01",
            at=at(1, 9, month=10),
        )
    plan = winterops.add_plan(
        line_store,
        ACTOR,
        code="W2627",
        season_label="2024/27 winter",
        starts_on=date(2024, 11, 1),
        ends_on=date(2025, 3, 31),
        coordinator_ref="SM01",
        budget_cents=500_000,
        at=at(1, 9, month=10),
    )
    assert plan["status"] == "draft"
    assert plan["suspend_depth_mm"] == 200
    assert plan["reopen_depth_mm"] == 100
    assert plan["trigger_temp"] == "-2.0C"
    assert plan["budget"] == "$5,000.00"
    assert plan["ready"] is False
    assert any("checklist is empty" in b for b in plan["readiness_blockers"])
    assert any("no serviceable snowplough" in b for b in plan["readiness_blockers"])
    assert any("no active de-icer store" in b for b in plan["readiness_blockers"])
    with pytest.raises(ConflictError, match="already covers"):
        winterops.add_plan(
            line_store,
            ACTOR,
            code="W2628",
            season_label="Overlap",
            starts_on=date(2025, 1, 1),
            ends_on=date(2025, 4, 30),
            coordinator_ref="SM01",
            at=at(2, 9, month=10),
        )
    with pytest.raises(NotFoundError, match="no such winter plan"):
        winterops.show_plan(line_store, "NOPE")


def test_readiness_is_derived_not_asserted(line_store: Store) -> None:
    setup_plan(line_store, ready=False)
    with pytest.raises(ConflictError, match="is not ready"):
        winterops.set_plan_status(
            line_store,
            ACTOR,
            "W2627",
            "ready",
            by_ref="SM01",
            at=at(21, 9, month=10),
        )
    for index in range(1, 7):
        winterops.set_plan_item(
            line_store,
            ACTOR,
            f"WITM{index:04d}",
            "done",
            by_ref="SM01",
            evidence="done",
            at=at(20, 9, month=10),
        )
    plan = winterops.show_plan(line_store, "W2627", at=at(21, 9, month=10))
    assert plan["ready"] is True
    assert plan["checklist_done"] == 6
    assert plan["serviceable_ploughs"] == ["PL01"]
    # A heater fault un-readies the plan in fact, whatever the
    # stored status says, and blocks the ready transition.
    winterops.report_heater_fault(
        line_store,
        ACTOR,
        "HT01",
        reported_by_ref="SG01",
        fault_kind="no_heat",
        at=at(22, 9, month=10),
    )
    plan = winterops.show_plan(line_store, "W2627", at=at(22, 10, month=10))
    assert plan["ready"] is False
    assert any("HT01" in b and "open fault" in b for b in plan["readiness_blockers"])
    with pytest.raises(ConflictError, match="open fault"):
        winterops.set_plan_status(
            line_store,
            ACTOR,
            "W2627",
            "ready",
            by_ref="SM01",
            at=at(22, 11, month=10),
        )
    # Manual clearing works the points but does not repair the
    # heater, so readiness stays blocked until repair.
    fault = winterops.list_heater_faults(line_store, open_only=True)[0]
    cleared = winterops.manual_clear_heater(
        line_store, ACTOR, fault["code"], by_ref="SG01", at=at(22, 12, month=10)
    )
    assert cleared["status"] == "manual_clearing"
    assert cleared["manual_clearings"] == 1
    assert winterops.show_plan(line_store, "W2627")["ready"] is False
    repaired = winterops.repair_heater_fault(
        line_store,
        ACTOR,
        fault["code"],
        by_ref="ST01",
        repair_notes="Replaced heating element",
        cost_cents=22_500,
        at=at(23, 9, month=10),
    )
    assert repaired["status"] == "repaired"
    assert repaired["cost"] == "$225.00"
    assert winterops.show_heater(line_store, "HT01")["status"] == "working"
    plan = winterops.set_plan_status(
        line_store, ACTOR, "W2627", "ready", by_ref="SM01", at=at(24, 9, month=10)
    )
    assert plan["status"] == "ready"
    # Adding checklist work to a ready plan drops it to draft.
    winterops.add_plan_item(
        line_store,
        ACTOR,
        plan_ref="W2627",
        kind="salt_bin",
        description="Fill platform salt bins",
        owner_ref="SM01",
        due_on=date(2024, 10, 31),
        station_ref="ALP",
        at=at(25, 9, month=10),
    )
    assert winterops.show_plan(line_store, "W2627")["status"] == "draft"


def test_plan_item_rules(line_store: Store) -> None:
    setup_plan(line_store, ready=False)
    with pytest.raises(ValidationError, match="needs evidence"):
        winterops.set_plan_item(
            line_store,
            ACTOR,
            "WITM0001",
            "done",
            by_ref="SM01",
            at=at(20, 9, month=10),
        )
    item = winterops.set_plan_item(
        line_store,
        ACTOR,
        "WITM0001",
        "waived",
        by_ref="SM01",
        evidence="No cutting on this section",
        at=at(20, 9, month=10),
    )
    assert item["status"] == "waived"
    with pytest.raises(TransitionError, match="already waived"):
        winterops.set_plan_item(
            line_store,
            ACTOR,
            "WITM0001",
            "waived",
            by_ref="SM01",
            evidence="again",
            at=at(20, 10, month=10),
        )
    with pytest.raises(TransitionError, match="not rewritten"):
        winterops.set_plan_item(
            line_store,
            ACTOR,
            "WITM0001",
            "failed",
            by_ref="SM01",
            at=at(20, 11, month=10),
        )
    with pytest.raises(ConflictError, match="already has that"):
        winterops.add_plan_item(
            line_store,
            ACTOR,
            plan_ref="W2627",
            kind="snowplough",
            description="Examine PL01 blade",
            owner_ref="FT01",
            due_on=date(2024, 10, 31),
        )


def test_plough_exam_rules(line_store: Store) -> None:
    setup_people(line_store)
    winterops.add_plough(
        line_store,
        ACTOR,
        code="PL09",
        name="Hand plough",
        kind="hand",
        home_station_ref="ALP",
        blade_width_mm=1200,
        max_depth_mm=150,
        exam_due_on=date(2024, 10, 20),
        at=at(1, 9, month=10),
    )
    view = winterops.show_plough(line_store, "PL09", at=at(21, 9, month=10))
    assert view["fit"] is False
    assert any("maintenance" in r for r in view["unfit_reasons"])
    assert any("overdue" in r for r in view["unfit_reasons"])
    with pytest.raises(ConflictError, match="no live"):
        winterops.record_plough_exam(
            line_store,
            ACTOR,
            "PL09",
            examiner_ref="SG01",
            result="pass",
            next_due_on=date(2025, 10, 1),
            at=at(21, 10, month=10),
        )
    with pytest.raises(ConflictError, match="exceeds the 40mm limit"):
        winterops.record_plough_exam(
            line_store,
            ACTOR,
            "PL09",
            examiner_ref="FT01",
            result="pass",
            blade_wear_mm=55,
            next_due_on=date(2025, 10, 1),
            at=at(21, 10, month=10),
        )
    failed = winterops.record_plough_exam(
        line_store,
        ACTOR,
        "PL09",
        examiner_ref="FT01",
        result="fail",
        blade_wear_mm=55,
        findings="Edge worn through",
        at=at(21, 11, month=10),
    )
    assert failed["status"] == "defective"
    # defective -> maintenance is allowed; returning to
    # serviceable is what a failed exam blocks.
    winterops.set_plough_status(
        line_store,
        ACTOR,
        "PL09",
        "maintenance",
        by_ref="FT01",
        at=at(22, 9, month=10),
    )
    with pytest.raises(ConflictError, match="exam expired|last exam failed"):
        winterops.set_plough_status(
            line_store,
            ACTOR,
            "PL09",
            "serviceable",
            by_ref="FT01",
            at=at(22, 10, month=10),
        )
    winterops.record_plough_exam(
        line_store,
        ACTOR,
        "PL09",
        examiner_ref="FT01",
        result="pass",
        blade_wear_mm=5,
        next_due_on=date(2025, 10, 1),
        at=at(23, 9, month=10),
    )
    view = winterops.show_plough(line_store, "PL09", at=at(24, 9, month=10))
    assert view["fit"] is True
    assert view["exam_days_left"] == (date(2025, 10, 1) - date(2024, 10, 24)).days


def test_heater_test_failure_opens_fault(line_store: Store) -> None:
    setup_assets(line_store)
    view = winterops.record_heater_test(
        line_store,
        ACTOR,
        "HT02",
        tester_ref="ST01",
        result="fail",
        rail_temp_c_x10=-30,
        findings="No current draw",
        at=at(5, 9, month=11),
    )
    assert view["status"] == "faulty"
    assert view["fault"] == "WHFT0001"
    assert view["open_faults"] == ["WHFT0001"]
    with pytest.raises(ConflictError, match="already has open fault"):
        winterops.report_heater_fault(
            line_store,
            ACTOR,
            "HT02",
            reported_by_ref="SG01",
            fault_kind="power_loss",
            at=at(5, 10, month=11),
        )
    with pytest.raises(ConflictError, match="repair it before"):
        winterops.record_heater_test(
            line_store,
            ACTOR,
            "HT02",
            tester_ref="ST01",
            result="pass",
            at=at(5, 11, month=11),
        )
    with pytest.raises(ConflictError, match="no live"):
        winterops.repair_heater_fault(
            line_store,
            ACTOR,
            "WHFT0001",
            by_ref="SG01",
            repair_notes="Kicked it",
            at=at(5, 12, month=11),
        )
    repaired = winterops.repair_heater_fault(
        line_store,
        ACTOR,
        "WHFT0001",
        by_ref="FT01",
        repair_notes="Replaced gas valve",
        cost_cents=9_900,
        at=at(6, 9, month=11),
    )
    assert repaired["cost"] == "$99.00"
    view = winterops.record_heater_test(
        line_store,
        ACTOR,
        "HT02",
        tester_ref="SG01",
        result="pass",
        at=at(6, 10, month=11),
    )
    assert view["status"] == "working"
    assert view["last_test_result"] == "pass"


def test_freeze_and_thaw(line_store: Store) -> None:
    setup_assets(line_store)
    with pytest.raises(ValidationError, match="not a freeze"):
        winterops.report_freeze(
            line_store,
            ACTOR,
            "WC01",
            reported_by_ref="SG01",
            temp_c_x10=80,
            at=at(11, 6),
        )
    freeze = winterops.report_freeze(
        line_store,
        ACTOR,
        "WC01",
        reported_by_ref="SG01",
        temp_c_x10=-85,
        severity="major",
        at=at(11, 6),
    )
    assert freeze["code"] == "WFRZ0001"
    assert freeze["temp"] == "-8.5C"
    assert winterops.show_water_point(line_store, "WC01")["status"] == "frozen"
    with pytest.raises(ConflictError, match="already frozen"):
        winterops.report_freeze(
            line_store,
            ACTOR,
            "WC01",
            reported_by_ref="SG01",
            temp_c_x10=-90,
            at=at(11, 7),
        )
    with pytest.raises(TransitionError, match="cannot go from frozen to restored"):
        winterops.update_freeze(
            line_store,
            ACTOR,
            "WFRZ0001",
            "restored",
            by_ref="FT01",
            thaw_method="steam_lance",
            at=at(11, 8),
        )
    thawing = winterops.update_freeze(
        line_store,
        ACTOR,
        "WFRZ0001",
        "thawing",
        by_ref="FT01",
        thaw_method="steam_lance",
        at=at(11, 8),
    )
    assert thawing["status"] == "thawing"
    restored = winterops.update_freeze(
        line_store,
        ACTOR,
        "WFRZ0001",
        "restored",
        by_ref="FT01",
        thaw_method="steam_lance",
        cost_cents=7_500,
        at=at(11, 11),
    )
    assert restored["cost"] == "$75.00"
    assert winterops.show_water_point(line_store, "WC01")["status"] == "in_service"
    # A burst pipe cannot be thawed back into service.
    winterops.add_water_point(
        line_store,
        ACTOR,
        code="WC02",
        station_ref="BEX",
        kind="pipe",
        location="Shed feed",
    )
    burst = winterops.report_freeze(
        line_store,
        ACTOR,
        "WC02",
        reported_by_ref="SG01",
        temp_c_x10=-100,
        severity="serious",
        burst=True,
        at=at(12, 6),
    )
    winterops.update_freeze(
        line_store,
        ACTOR,
        burst["code"],
        "thawing",
        by_ref="FT01",
        thaw_method="hot_water",
        at=at(12, 7),
    )
    with pytest.raises(ConflictError, match="restored by repair"):
        winterops.update_freeze(
            line_store,
            ACTOR,
            burst["code"],
            "restored",
            by_ref="FT01",
            thaw_method="hot_water",
            at=at(12, 9),
        )
    fixed = winterops.update_freeze(
        line_store,
        ACTOR,
        burst["code"],
        "restored",
        by_ref="FT01",
        thaw_method="lagging_repair",
        cost_cents=31_000,
        lagged=True,
        at=at(12, 15),
    )
    assert fixed["burst"] is True
    assert winterops.show_water_point(line_store, "WC02")["lagged"] is True


def test_deicer_ledger_arithmetic(line_store: Store) -> None:
    setup_assets(line_store)
    view = winterops.show_deicer_store(line_store, "SALT1")
    assert view["balance"] == 2000
    assert view["low_stock"] is False
    assert view["headroom"] == 3000
    with pytest.raises(ConflictError, match="cannot be taken"):
        winterops.issue_deicer(
            line_store,
            ACTOR,
            "SALT1",
            quantity=2001,
            by_ref="SM01",
            section_ref="S1",
            at=at(11, 7),
        )
    view = winterops.issue_deicer(
        line_store,
        ACTOR,
        "SALT1",
        quantity=650,
        by_ref="SM01",
        section_ref="S1",
        reason="points and platforms",
        at=at(11, 7),
    )
    assert view["balance"] == 1350
    view = winterops.return_deicer(
        line_store, ACTOR, "SALT1", quantity=150, by_ref="SM01", at=at(11, 18)
    )
    assert view["balance"] == 1500
    view = winterops.spoil_deicer(
        line_store,
        ACTOR,
        "SALT1",
        quantity=200,
        by_ref="SM01",
        reason="rain got into the pile",
        at=at(12, 9),
    )
    assert view["balance"] == 1300
    assert view["totals"]["issue"] == 650
    assert view["totals"]["spoilage"] == 200
    # Stocktake adjusts by exactly the counted difference.
    view = winterops.stocktake_deicer(
        line_store,
        ACTOR,
        "SALT1",
        counted=1250,
        by_ref="SM01",
        reason="monthly count",
        at=at(13, 9),
    )
    assert view["expected"] == 1300
    assert view["discrepancy"] == -50
    assert view["balance"] == 1250
    view = winterops.stocktake_deicer(
        line_store,
        ACTOR,
        "SALT1",
        counted=1250,
        by_ref="SM01",
        reason="recount",
        at=at(13, 10),
    )
    assert view["discrepancy"] == 0
    assert view["movement"] is None
    # Capacity and minimum are watched on the derived balance.
    with pytest.raises(ConflictError, match="overfill"):
        winterops.receive_deicer(
            line_store,
            ACTOR,
            "SALT1",
            quantity=4000,
            by_ref="SM01",
            at=at(14, 9),
        )
    winterops.issue_deicer(
        line_store,
        ACTOR,
        "SALT1",
        quantity=900,
        by_ref="SM01",
        station_ref="ALP",
        at=at(14, 10),
    )
    low = winterops.low_stock(line_store)
    assert low["count"] == 1
    assert low["low_stock"][0]["code"] == "SALT1"
    assert low["low_stock"][0]["shortfall"] == 150
    movements = winterops.list_deicer_movements(line_store, store_ref="SALT1")
    assert sum(m["delta"] for m in movements) == 350
    assert movements[0]["total_cost_cents"] == 2000 * 18


def test_deicer_transfer_rules(line_store: Store) -> None:
    setup_assets(line_store)
    winterops.add_deicer_store(
        line_store,
        ACTOR,
        code="SALT2",
        name="Bexhill salt",
        station_ref="BEX",
        keeper_ref="SG01",
        material="rock_salt",
        min_level=200,
        capacity=1000,
        at=at(1, 12, month=10),
    )
    winterops.add_deicer_store(
        line_store,
        ACTOR,
        code="FLUID1",
        name="De-icer fluid",
        station_ref="ALP",
        keeper_ref="SM01",
        material="deicer_fluid",
        min_level=50,
        capacity=500,
        at=at(1, 12, month=10),
    )
    assert winterops.show_deicer_store(line_store, "FLUID1")["unit"] == "litre"
    with pytest.raises(ConflictError, match="unlike materials"):
        winterops.transfer_deicer(
            line_store,
            ACTOR,
            "SALT1",
            to_ref="FLUID1",
            quantity=100,
            by_ref="SM01",
            at=at(11, 7),
        )
    view = winterops.transfer_deicer(
        line_store,
        ACTOR,
        "SALT1",
        to_ref="SALT2",
        quantity=400,
        by_ref="SM01",
        reason="Bexhill running low",
        at=at(11, 8),
    )
    assert view["code"] == "SALT2"
    assert view["balance"] == 400
    assert view["from_balance"] == 1600
    with pytest.raises(ConflictError, match="overfill"):
        winterops.transfer_deicer(
            line_store,
            ACTOR,
            "SALT1",
            to_ref="SALT2",
            quantity=700,
            by_ref="SM01",
            at=at(11, 9),
        )
    # A store holding stock cannot close.
    with pytest.raises(ConflictError, match="still holds"):
        winterops.set_deicer_store_status(
            line_store,
            ACTOR,
            "SALT2",
            "closed",
            by_ref="SM01",
            reason="season over",
            at=at(20, 9),
        )


def test_forecast_trigger_thresholds(line_store: Store) -> None:
    setup_plan(line_store)
    mild = winterops.record_forecast(
        line_store,
        ACTOR,
        source="Met Office",
        valid_from=at(11, 0),
        valid_to=at(12, 0),
        min_temp_c_x10=-30,
        snow_mm=10,
        ice_risk="low",
        plan_ref="W2627",
        recorded_by_ref="SG01",
        at=at(10, 12),
    )
    assert mild["triggered"] is False
    cold_ice = winterops.record_forecast(
        line_store,
        ACTOR,
        source="Met Office",
        valid_from=at(11, 0),
        valid_to=at(12, 0),
        min_temp_c_x10=-25,
        snow_mm=0,
        ice_risk="high",
        plan_ref="W2627",
        recorded_by_ref="SG01",
        at=at(10, 13),
    )
    assert cold_ice["triggered"] is True
    assert any("ice risk" in r for r in cold_ice["trigger_reasons"])
    snow = storm_forecast(line_store)
    assert snow["triggered"] is True
    assert snow["trigger_active"] is False  # assessed at issue time
    live = winterops.show_forecast(line_store, snow["code"], at=at(11, 6))
    assert live["trigger_active"] is True
    with pytest.raises(ValidationError, match="valid from before"):
        winterops.record_forecast(
            line_store,
            ACTOR,
            source="Late",
            valid_from=at(9, 0),
            valid_to=at(12, 0),
            min_temp_c_x10=-50,
            snow_mm=80,
            recorded_by_ref="SG01",
            at=at(10, 12),
        )


def test_standby_roster_and_stand_down(line_store: Store) -> None:
    setup_plan(line_store)
    mild = winterops.record_forecast(
        line_store,
        ACTOR,
        source="Met Office",
        valid_from=at(11, 0),
        valid_to=at(12, 0),
        min_temp_c_x10=-10,
        snow_mm=5,
        ice_risk="low",
        plan_ref="W2627",
        recorded_by_ref="SG01",
        at=at(10, 12),
    )
    with pytest.raises(ConflictError, match="does not cross"):
        winterops.add_standby(
            line_store,
            ACTOR,
            plan_ref="W2627",
            forecast_ref=mild["code"],
            station_ref="ALP",
            coordinator_ref="SM01",
            starts_at=at(11, 6),
            ends_at=at(11, 18),
            at=at(10, 13),
        )
    forecast = storm_forecast(line_store)
    with pytest.raises(ValidationError, match="at most 16 hours"):
        winterops.add_standby(
            line_store,
            ACTOR,
            plan_ref="W2627",
            forecast_ref=forecast["code"],
            station_ref="ALP",
            coordinator_ref="SM01",
            starts_at=at(11, 0),
            ends_at=at(12, 1),
            at=at(10, 19),
        )
    standby = winterops.add_standby(
        line_store,
        ACTOR,
        plan_ref="W2627",
        forecast_ref=forecast["code"],
        station_ref="ALP",
        coordinator_ref="SM01",
        starts_at=at(11, 6),
        ends_at=at(11, 22),
        at=at(10, 19),
    )
    assert standby["code"] == "WSTB0001"
    assert standby["hours"] == 16.0
    with pytest.raises(ConflictError, match="holds no"):
        winterops.add_standby_crew(
            line_store, ACTOR, "WSTB0001", person_ref="SH01", role="driver"
        )
    for person, role in (("DR01", "driver"), ("GD01", "guard"), ("SG01", "signalman")):
        standby = winterops.add_standby_crew(
            line_store, ACTOR, "WSTB0001", person_ref=person, role=role
        )
    assert standby["crew_total"] == 3
    assert standby["roles_covered"] == ["driver", "guard", "signalman"]
    with pytest.raises(ConflictError, match="already rostered|already on standby"):
        winterops.add_standby_crew(
            line_store, ACTOR, "WSTB0001", person_ref="DR01", role="driver"
        )
    for person in ("DR01", "GD01", "SG01"):
        standby = winterops.set_standby_crew(
            line_store,
            ACTOR,
            "WSTB0001",
            person_ref=person,
            status="confirmed",
            at=at(10, 20),
        )
    assert standby["status"] == "confirmed"
    assert standby["crew_confirmed"] == 3
    standby = winterops.set_standby_crew(
        line_store,
        ACTOR,
        "WSTB0001",
        person_ref="DR01",
        status="called",
        at=at(11, 6, 30),
    )
    driver = [c for c in standby["crew"] if c["person"] == "DR01"][0]
    assert driver["reported_at"] == "2024-12-11T06:30"
    # The trigger is live: the roster cannot be stood down.
    with pytest.raises(ConflictError, match="trigger is still active"):
        winterops.stand_down_standby(
            line_store,
            ACTOR,
            "WSTB0001",
            by_ref="SM01",
            reason="looks fine outside",
            at=at(11, 12),
        )
    # A superseding mild forecast releases it.
    mild2 = winterops.record_forecast(
        line_store,
        ACTOR,
        source="Met Office update",
        valid_from=at(11, 12),
        valid_to=at(13, 0),
        min_temp_c_x10=20,
        snow_mm=0,
        ice_risk="low",
        plan_ref="W2627",
        recorded_by_ref="SG01",
        at=at(11, 12),
    )
    winterops.supersede_forecast(
        line_store,
        ACTOR,
        forecast["code"],
        by_forecast_ref=mild2["code"],
        by_ref="SG01",
        at=at(11, 12, 30),
    )
    down = winterops.stand_down_standby(
        line_store,
        ACTOR,
        "WSTB0001",
        by_ref="SM01",
        reason="storm tracked north",
        at=at(11, 13),
    )
    assert down["status"] == "stood_down"
    assert all(c["status"] == "stood_down" for c in down["crew"])


def test_standby_overlap_conflict(line_store: Store) -> None:
    setup_plan(line_store)
    forecast = storm_forecast(line_store)
    first = winterops.add_standby(
        line_store,
        ACTOR,
        plan_ref="W2627",
        forecast_ref=forecast["code"],
        station_ref="ALP",
        coordinator_ref="SM01",
        starts_at=at(11, 6),
        ends_at=at(11, 18),
        at=at(10, 19),
    )
    second = winterops.add_standby(
        line_store,
        ACTOR,
        plan_ref="W2627",
        forecast_ref=forecast["code"],
        station_ref="BEX",
        coordinator_ref="SM01",
        starts_at=at(11, 12),
        ends_at=at(12, 0),
        at=at(10, 19),
    )
    winterops.add_standby_crew(
        line_store, ACTOR, first["code"], person_ref="DR01", role="driver"
    )
    with pytest.raises(ConflictError, match="already on standby"):
        winterops.add_standby_crew(
            line_store, ACTOR, second["code"], person_ref="DR01", role="driver"
        )
    # A relief driver is fine.
    view = winterops.add_standby_crew(
        line_store, ACTOR, second["code"], person_ref="DR02", role="driver"
    )
    assert view["crew_total"] == 1


def test_clearance_run_and_reopening(line_store: Store) -> None:
    setup_plan(line_store)
    forecast = storm_forecast(line_store)
    standby = winterops.add_standby(
        line_store,
        ACTOR,
        plan_ref="W2627",
        forecast_ref=forecast["code"],
        station_ref="ALP",
        coordinator_ref="SM01",
        starts_at=at(11, 6),
        ends_at=at(11, 22),
        at=at(10, 19),
    )
    reading = winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=260,
        drift_mm=420,
        section_ref="S1",
        temp_c_x10=-55,
        at=at(11, 8),
    )
    assert reading["depth_mm"] == 260
    status = winterops.section_winter_status(line_store, "S1", at=at(11, 8, 30))
    assert status["verdict"] == "suspend_recommended"
    suspension = winterops.suspend_section(
        line_store,
        ACTOR,
        decided_by_ref="SM01",
        reason="snow_depth",
        section_ref="S1",
        plan_ref="W2627",
        at=at(11, 8, 30),
    )
    assert suspension["depth_mm"] == 260
    assert suspension["status"] == "suspended"
    # Reopening on the same deep reading is refused.
    with pytest.raises(ConflictError, match="above the 100mm"):
        winterops.reopen_section(
            line_store,
            ACTOR,
            suspension["code"],
            decided_by_ref="SM01",
            at=at(11, 9),
        )
    run = winterops.plan_clearance_run(
        line_store,
        ACTOR,
        section_ref="S1",
        plough_ref="PL01",
        driver_ref="DR01",
        guard_ref="GD01",
        planned_at=at(11, 9),
        plan_ref="W2627",
        standby_ref=standby["code"],
        at=at(11, 8, 45),
    )
    assert run["depth_before_mm"] == 260  # from the reading
    assert run["locomotive"] == "7820"
    with pytest.raises(ConflictError, match="already committed"):
        winterops.plan_clearance_run(
            line_store,
            ACTOR,
            section_ref="S2",
            plough_ref="PL01",
            driver_ref="DR02",
            planned_at=at(11, 10),
            depth_before_mm=150,
            at=at(11, 8, 50),
        )
    winterops.start_clearance_run(line_store, ACTOR, run["code"], at=at(11, 9))
    with pytest.raises(ConflictError, match="cannot be taken"):
        winterops.complete_clearance_run(
            line_store,
            ACTOR,
            run["code"],
            depth_after_mm=60,
            passes=3,
            deicer_store_ref="SALT1",
            deicer_quantity=9999,
            by_ref="DR01",
            at=at(11, 11),
        )
    # The failed completion left the run running and salt intact.
    assert winterops.show_clearance_run(line_store, run["code"])["status"] == "running"
    assert winterops.show_deicer_store(line_store, "SALT1")["balance"] == 2000
    done = winterops.complete_clearance_run(
        line_store,
        ACTOR,
        run["code"],
        depth_after_mm=60,
        passes=3,
        result="cleared",
        cost_cents=45_000,
        deicer_store_ref="SALT1",
        deicer_quantity=300,
        by_ref="DR01",
        at=at(11, 11),
    )
    assert done["cleared_mm"] == 200
    assert done["distance_m"] == 6400 * 3
    assert done["duration_minutes"] == 120
    assert done["cost"] == "$450.00"
    assert winterops.show_deicer_store(line_store, "SALT1")["balance"] == 1700
    reopened = winterops.reopen_section(
        line_store,
        ACTOR,
        suspension["code"],
        decided_by_ref="SM01",
        speed_limit_kmh=25,
        at=at(11, 12),
    )
    assert reopened["status"] == "reopened"
    assert reopened["reopen_depth_mm"] == 60
    assert reopened["clearance_run"] == run["code"]
    assert reopened["suspended_minutes"] == 210
    status = winterops.section_winter_status(line_store, "S1", at=at(11, 12, 30))
    assert status["verdict"] == "open"
    assert status["depth_mm"] == 60


def test_reopen_needs_clearance_run_not_just_thaw(line_store: Store) -> None:
    setup_plan(line_store)
    winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=240,
        section_ref="S2",
        at=at(11, 8),
    )
    suspension = winterops.suspend_section(
        line_store,
        ACTOR,
        decided_by_ref="SM01",
        reason="snow_depth",
        section_ref="S2",
        at=at(11, 8, 30),
    )
    # A warm afternoon reading below threshold is not enough.
    winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=80,
        section_ref="S2",
        at=at(11, 15),
    )
    with pytest.raises(ConflictError, match="no completed clearance run"):
        winterops.reopen_section(
            line_store,
            ACTOR,
            suspension["code"],
            decided_by_ref="SM01",
            at=at(11, 16),
        )
    # Nor is a stale reading after a real run.
    run = winterops.plan_clearance_run(
        line_store,
        ACTOR,
        section_ref="S2",
        plough_ref="PL01",
        driver_ref="DR01",
        planned_at=at(11, 16, 30),
        depth_before_mm=80,
        at=at(11, 16),
    )
    winterops.start_clearance_run(line_store, ACTOR, run["code"], at=at(11, 16, 30))
    winterops.complete_clearance_run(
        line_store,
        ACTOR,
        run["code"],
        depth_after_mm=40,
        passes=2,
        by_ref="DR01",
        at=at(11, 18),
    )
    with pytest.raises(ConflictError, match="hours old"):
        winterops.reopen_section(
            line_store,
            ACTOR,
            suspension["code"],
            decided_by_ref="SM01",
            at=at(12, 8),
        )
    winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=35,
        section_ref="S2",
        at=at(12, 8, 30),
    )
    reopened = winterops.reopen_section(
        line_store,
        ACTOR,
        suspension["code"],
        decided_by_ref="SM01",
        at=at(12, 9),
    )
    assert reopened["reopen_depth_mm"] == 35


def test_suspension_threshold_and_overlap(line_store: Store) -> None:
    setup_plan(line_store)
    winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=120,
        section_ref="S1",
        at=at(11, 8),
    )
    with pytest.raises(ConflictError, match="below the 200mm"):
        winterops.suspend_section(
            line_store,
            ACTOR,
            decided_by_ref="SM01",
            reason="snow_depth",
            section_ref="S1",
            at=at(11, 8, 30),
        )
    # Ice can suspend below the depth threshold.
    suspension = winterops.suspend_section(
        line_store,
        ACTOR,
        decided_by_ref="SM01",
        reason="ice",
        section_ref="S1",
        at=at(11, 9),
    )
    assert suspension["depth_mm"] == 120
    with pytest.raises(ConflictError, match="already covers"):
        winterops.suspend_section(
            line_store,
            ACTOR,
            decided_by_ref="SM01",
            reason="ice",
            section_ref="S1",
            depth_mm=120,
            at=at(11, 10),
        )
    with pytest.raises(ConflictError, match="no live"):
        winterops.suspend_section(
            line_store,
            ACTOR,
            decided_by_ref="SG01",
            reason="ice",
            section_ref="S2",
            depth_mm=50,
            at=at(11, 10),
        )


def test_run_fitness_rules(line_store: Store) -> None:
    setup_plan(line_store)
    winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=450,
        section_ref="S1",
        at=at(11, 8),
    )
    with pytest.raises(FitnessError, match="deeper than plough"):
        winterops.plan_clearance_run(
            line_store,
            ACTOR,
            section_ref="S1",
            plough_ref="PL01",
            driver_ref="DR01",
            planned_at=at(11, 9),
            at=at(11, 8, 30),
        )
    with pytest.raises(ConflictError, match="holds no driver"):
        winterops.plan_clearance_run(
            line_store,
            ACTOR,
            section_ref="S1",
            plough_ref="PL01",
            driver_ref="GD01",
            planned_at=at(11, 9),
            depth_before_mm=200,
            at=at(11, 8, 30),
        )
    winterops.set_plough_status(
        line_store, ACTOR, "PL01", "maintenance", by_ref="FT01", at=at(11, 8, 40)
    )
    with pytest.raises(FitnessError, match="only a serviceable plough"):
        winterops.plan_clearance_run(
            line_store,
            ACTOR,
            section_ref="S1",
            plough_ref="PL01",
            driver_ref="DR01",
            planned_at=at(11, 9),
            depth_before_mm=200,
            at=at(11, 8, 45),
        )


def test_run_completion_rules(line_store: Store) -> None:
    setup_plan(line_store)
    run = winterops.plan_clearance_run(
        line_store,
        ACTOR,
        section_ref="S1",
        plough_ref="PL01",
        driver_ref="DR01",
        planned_at=at(11, 9),
        depth_before_mm=180,
        at=at(11, 8),
    )
    with pytest.raises(TransitionError, match="is planned"):
        winterops.complete_clearance_run(
            line_store,
            ACTOR,
            run["code"],
            depth_after_mm=50,
            passes=2,
            by_ref="DR01",
            at=at(11, 10),
        )
    winterops.start_clearance_run(line_store, ACTOR, run["code"], at=at(11, 9))
    with pytest.raises(ConflictError, match="leaves less snow"):
        winterops.complete_clearance_run(
            line_store,
            ACTOR,
            run["code"],
            depth_after_mm=180,
            passes=2,
            result="cleared",
            by_ref="DR01",
            at=at(11, 10),
        )
    with pytest.raises(ValidationError, match="exceeds depth before"):
        winterops.complete_clearance_run(
            line_store,
            ACTOR,
            run["code"],
            depth_after_mm=220,
            passes=2,
            result="failed",
            by_ref="DR01",
            at=at(11, 10),
        )
    abandoned = winterops.abandon_clearance_run(
        line_store,
        ACTOR,
        run["code"],
        reason="Blade struck a buried sleeper",
        at=at(11, 10, 30),
    )
    assert abandoned["status"] == "abandoned"
    assert abandoned["depth_after_mm"] is None


def test_ice_inspection_blocks_reopening(line_store: Store) -> None:
    setup_plan(line_store)
    with pytest.raises(ConflictError, match="high risk by size"):
        winterops.record_ice_inspection(
            line_store,
            ACTOR,
            location_kind="tunnel",
            location="Cinderford tunnel",
            inspector_ref="SE01",
            risk="moderate",
            section_ref="S2",
            icicle_max_mm=700,
            action="monitor",
            at=at(11, 7),
        )
    ice = winterops.record_ice_inspection(
        line_store,
        ACTOR,
        location_kind="tunnel",
        location="Cinderford tunnel",
        inspector_ref="SE01",
        risk="high",
        section_ref="S2",
        icicle_max_mm=700,
        ice_on_rail=True,
        action="close_section",
        at=at(11, 7),
    )
    assert ice["status"] == "open"
    winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=60,
        section_ref="S2",
        at=at(11, 8),
    )
    suspension = winterops.suspend_section(
        line_store,
        ACTOR,
        decided_by_ref="SM01",
        reason="icicles",
        section_ref="S2",
        at=at(11, 8, 30),
    )
    with pytest.raises(ConflictError, match="high-risk ice inspection"):
        winterops.reopen_section(
            line_store,
            ACTOR,
            suspension["code"],
            decided_by_ref="SM01",
            at=at(11, 10),
        )
    cleared = winterops.clear_ice_inspection(
        line_store,
        ACTOR,
        ice["code"],
        by_ref="SE01",
        cost_cents=12_000,
        at=at(11, 11),
    )
    assert cleared["status"] == "cleared"
    reopened = winterops.reopen_section(
        line_store,
        ACTOR,
        suspension["code"],
        decided_by_ref="SM01",
        at=at(11, 12),
    )
    assert reopened["status"] == "reopened"


def test_heater_fault_blocks_reopening_until_hand_cleared(
    line_store: Store,
) -> None:
    setup_plan(line_store)
    winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=50,
        section_ref="S1",
        at=at(11, 8),
    )
    suspension = winterops.suspend_section(
        line_store,
        ACTOR,
        decided_by_ref="SM01",
        reason="frozen_points",
        section_ref="S1",
        at=at(11, 8, 30),
    )
    fault = winterops.report_heater_fault(
        line_store,
        ACTOR,
        "HT01",
        reported_by_ref="SG01",
        fault_kind="no_heat",
        at=at(11, 9),
    )
    with pytest.raises(ConflictError, match="not even been hand-cleared"):
        winterops.reopen_section(
            line_store,
            ACTOR,
            suspension["code"],
            decided_by_ref="SM01",
            at=at(11, 10),
        )
    winterops.manual_clear_heater(
        line_store, ACTOR, fault["code"], by_ref="SG01", at=at(11, 10, 30)
    )
    reopened = winterops.reopen_section(
        line_store,
        ACTOR,
        suspension["code"],
        decided_by_ref="SM01",
        speed_limit_kmh=15,
        at=at(11, 11),
    )
    assert reopened["speed_limit_kmh"] == 15
    status = winterops.section_winter_status(line_store, "S1", at=at(11, 11, 30))
    assert status["verdict"] == "caution"
    assert status["heater_faults"] == [fault["code"]]


def test_review_costs_and_actions(line_store: Store) -> None:
    setup_plan(line_store)
    # Book a small storm: salt receipt already in October is
    # outside the window; run, repair, thaw and ice costs in it.
    run = winterops.plan_clearance_run(
        line_store,
        ACTOR,
        section_ref="S1",
        plough_ref="PL01",
        driver_ref="DR01",
        planned_at=at(11, 9),
        depth_before_mm=200,
        plan_ref="W2627",
        at=at(11, 8),
    )
    winterops.start_clearance_run(line_store, ACTOR, run["code"], at=at(11, 9))
    winterops.complete_clearance_run(
        line_store,
        ACTOR,
        run["code"],
        depth_after_mm=50,
        passes=2,
        cost_cents=45_000,
        deicer_store_ref="SALT1",
        deicer_quantity=100,
        by_ref="DR01",
        at=at(11, 11),
    )
    fault = winterops.report_heater_fault(
        line_store,
        ACTOR,
        "HT01",
        reported_by_ref="SG01",
        fault_kind="no_heat",
        at=at(11, 12),
    )
    winterops.repair_heater_fault(
        line_store,
        ACTOR,
        fault["code"],
        by_ref="ST01",
        repair_notes="Element replaced",
        cost_cents=22_500,
        at=at(11, 15),
    )
    freeze = winterops.report_freeze(
        line_store,
        ACTOR,
        "WC01",
        reported_by_ref="SG01",
        temp_c_x10=-70,
        at=at(11, 16),
    )
    winterops.update_freeze(
        line_store,
        ACTOR,
        freeze["code"],
        "thawing",
        by_ref="FT01",
        thaw_method="steam_lance",
        at=at(11, 17),
    )
    winterops.update_freeze(
        line_store,
        ACTOR,
        freeze["code"],
        "restored",
        by_ref="FT01",
        thaw_method="steam_lance",
        cost_cents=7_500,
        at=at(11, 19),
    )
    costs = winterops.winter_costs(line_store, from_at=at(11, 0), to_at=at(12, 0))
    assert costs["clearance_runs_cents"] == 45_000
    assert costs["heater_repairs_cents"] == 22_500
    assert costs["freeze_thaws_cents"] == 7_500
    assert costs["deicer_receipts_cents"] == 0
    assert costs["total_cents"] == 75_000
    assert costs["total"] == "$750.00"
    review = winterops.add_review(
        line_store,
        ACTOR,
        plan_ref="W2627",
        chair_ref="SM01",
        event_from=at(11, 0),
        event_to=at(12, 0),
        at=at(13, 9),
    )
    assert review["costs"]["total_cents"] == 75_000
    with pytest.raises(ValidationError, match="records its findings"):
        winterops.finalise_review(
            line_store, ACTOR, review["code"], by_ref="SM01", at=at(13, 10)
        )
    review = winterops.add_review_action(
        line_store,
        ACTOR,
        review["code"],
        title="Lag Bexhill pipe run",
        owner_ref="FT01",
        due_on=date(2025, 1, 31),
        at=at(13, 10),
    )
    action = review["actions"][0]
    assert action["code"] == "WRVA0001"
    review = winterops.finalise_review(
        line_store,
        ACTOR,
        review["code"],
        by_ref="SM01",
        findings="Standby worked; heater HT01 is the weak point.",
        at=at(13, 11),
    )
    assert review["status"] == "finalised"
    assert review["actions_open"] == 1
    with pytest.raises(ConflictError, match="finalised"):
        winterops.add_review_action(
            line_store,
            ACTOR,
            review["code"],
            title="Late idea",
            owner_ref="FT01",
            due_on=date(2025, 2, 1),
            at=at(13, 12),
        )
    review = winterops.complete_review_action(
        line_store,
        ACTOR,
        "WRVA0001",
        by_ref="FT01",
        completion="Lagging fitted",
        at=datetime(2025, 1, 20, 9, 0),
    )
    assert review["actions_open"] == 0


def test_due_list_and_report(line_store: Store) -> None:
    setup_plan(line_store)
    winterops.report_heater_fault(
        line_store,
        ACTOR,
        "HT02",
        reported_by_ref="SG01",
        fault_kind="gas_supply",
        at=at(11, 6),
    )
    winterops.issue_deicer(
        line_store,
        ACTOR,
        "SALT1",
        quantity=1700,
        by_ref="SM01",
        station_ref="ALP",
        at=at(11, 7),
    )
    winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=260,
        section_ref="S1",
        at=at(11, 8),
    )
    winterops.suspend_section(
        line_store,
        ACTOR,
        decided_by_ref="SM01",
        reason="snow_depth",
        section_ref="S1",
        at=at(11, 8, 30),
    )
    due = winterops.due_list(line_store, at=at(11, 12))
    kinds = {d["kind"] for d in due["due"]}
    assert "heater_fault" in kinds
    assert "deicer_low" in kinds
    assert "suspension" in kinds
    report = winterops.report(line_store, at=at(11, 12))
    assert report["suspensions"][0]["section"] == "S1"
    assert report["low_stock"]["count"] == 1
    verdicts = {s["section"]: s["verdict"] for s in report["sections"]}
    assert verdicts["S1"] == "suspended"
    assert report["plans"][0]["code"] == "W2627"
    # Plan spend: checklist 1000+2000+...+6000, salt receipt
    # 2000*18 in season window? Receipt was October, before
    # the November season, so it is not counted.
    plan = winterops.show_plan(line_store, "W2627", at=at(11, 12))
    assert plan["spent_cents"] == 21_000


def test_reading_with_weather_observation(line_store: Store) -> None:
    setup_plan(line_store)
    observation = weather.record_observation(
        line_store,
        ACTOR,
        condition="snow",
        observed_on=date(2024, 12, 11),
        observed_min=480,
        section="S1",
        temperature_c_x10=-55,
    )
    reading = winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=140,
        section_ref="S1",
        temp_c_x10=-55,
        weather_ref=observation["code"],
        at=at(11, 8, 30),
    )
    assert reading["weather_observation"] == observation["code"]
    with pytest.raises(ValidationError, match="at least as deep"):
        winterops.record_snow_reading(
            line_store,
            ACTOR,
            measured_by_ref="SG01",
            depth_mm=140,
            drift_mm=100,
            section_ref="S1",
            at=at(11, 9),
        )
    readings = winterops.list_snow_readings(line_store, section_ref="S1")
    assert len(readings) == 1


def test_plan_close_blocked_by_live_work(line_store: Store) -> None:
    setup_plan(line_store)
    winterops.record_snow_reading(
        line_store,
        ACTOR,
        measured_by_ref="SG01",
        depth_mm=260,
        section_ref="S1",
        at=at(11, 8),
    )
    winterops.suspend_section(
        line_store,
        ACTOR,
        decided_by_ref="SM01",
        reason="snow_depth",
        section_ref="S1",
        plan_ref="W2627",
        at=at(11, 8, 30),
    )
    with pytest.raises(ConflictError, match="still live"):
        winterops.set_plan_status(
            line_store,
            ACTOR,
            "W2627",
            "closed",
            by_ref="SM01",
            reason="season over",
            at=datetime(2025, 3, 31, 18, 0),
        )


def test_ice_list_query_count_is_constant(line_store: Store) -> None:
    setup_people(line_store)

    def record(station: str, inspector: str, day: int) -> None:
        winterops.record_ice_inspection(
            line_store,
            ACTOR,
            location_kind="platform",
            location="canopy edge",
            inspector_ref=inspector,
            risk="moderate",
            station_ref=station,
            at=at(day, 8),
        )

    def count_selects() -> tuple[int, int]:
        seen: list[str] = []
        line_store.conn.set_trace_callback(seen.append)
        try:
            rows = winterops.list_ice_inspections(line_store, at=at(10, 9))
        finally:
            line_store.conn.set_trace_callback(None)
        selects = [s for s in seen if s.lstrip().upper().startswith("SELECT")]
        return len(rows), len(selects)

    record("ALP", "SG01", 5)
    rows_one, selects_one = count_selects()
    record("BEX", "SE01", 6)
    record("CIN", "SG01", 7)
    record("ALP", "SE01", 8)
    rows_four, selects_four = count_selects()
    assert (rows_one, rows_four) == (1, 4)
    # Codes resolve through one CodeBook query per table, however
    # many inspections the list carries.
    assert selects_four == selects_one
    listed = winterops.list_ice_inspections(line_store, at=at(10, 9))
    assert [r["station"] for r in listed] == ["ALP", "BEX", "CIN", "ALP"]
    assert [r["inspector"] for r in listed] == ["SG01", "SE01", "SG01", "SE01"]
