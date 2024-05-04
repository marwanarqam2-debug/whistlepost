from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, lifting
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="AP01", name="Ann Appointed")
    crew.add_person(store, ACTOR, code="OP01", name="Ollie Operator")
    crew.add_person(store, ACTOR, code="EX01", name="Eve Examiner")


def add_kit(store: Store) -> None:
    lifting.add_equipment(
        store,
        ACTOR,
        code="CRANE-1",
        kind="mobile_crane",
        station_ref="ALP",
        swl_kg=20000,
        rated_radius_m=3,
        max_radius_m=20,
        serial="MC-100",
        registered_on=ON,
    )
    lifting.add_equipment(
        store,
        ACTOR,
        code="CRANE-2",
        kind="mobile_crane",
        station_ref="ALP",
        swl_kg=12000,
        rated_radius_m=3,
        max_radius_m=15,
        registered_on=ON,
    )
    lifting.add_equipment(
        store,
        ACTOR,
        code="GANTRY-1",
        kind="gantry",
        station_ref="ALP",
        swl_kg=10000,
        registered_on=ON,
    )
    lifting.add_equipment(
        store,
        ACTOR,
        code="CHAIN-1",
        kind="chain_block",
        station_ref="ALP",
        swl_kg=5000,
        registered_on=ON,
    )
    lifting.add_equipment(
        store,
        ACTOR,
        code="SLING-1",
        kind="sling",
        station_ref="ALP",
        swl_kg=3000,
        registered_on=ON,
    )


def pass_exam(store: Store, code: str, on: date = ON) -> None:
    lifting.record_exam(store, ACTOR, code, by_ref="EX01", result="pass", on=on)


def examine_all(store: Store) -> None:
    for code in ("CRANE-1", "CRANE-2", "GANTRY-1", "CHAIN-1", "SLING-1"):
        pass_exam(store, code)


def plan(store: Store, code: str = "GANTRY-1", **overrides: object) -> dict:
    kwargs: dict = {
        "load_description": "boiler barrel",
        "load_kg": 2000,
        "appointed_ref": "AP01",
        "operator_ref": "OP01",
        "planned_on": ON,
    }
    kwargs.update(overrides)
    return lifting.plan_lift(store, ACTOR, code, **kwargs)


def test_registration_rules(line_store: Store):
    setup_world(line_store)
    with pytest.raises(ValidationError, match="load chart"):
        lifting.add_equipment(
            line_store,
            ACTOR,
            code="CRANE-X",
            kind="mobile_crane",
            station_ref="ALP",
            swl_kg=20000,
        )
    with pytest.raises(ValidationError, match="inside the rated radius"):
        lifting.add_equipment(
            line_store,
            ACTOR,
            code="CRANE-X",
            kind="jib_crane",
            station_ref="ALP",
            swl_kg=20000,
            rated_radius_m=10,
            max_radius_m=5,
        )
    with pytest.raises(ValidationError, match="no working radius"):
        lifting.add_equipment(
            line_store,
            ACTOR,
            code="SLING-X",
            kind="sling",
            station_ref="ALP",
            swl_kg=3000,
            rated_radius_m=3,
            max_radius_m=9,
        )
    add_kit(line_store)
    with pytest.raises(ConflictError, match="already exists"):
        lifting.add_equipment(
            line_store,
            ACTOR,
            code="CRANE-1",
            kind="gantry",
            station_ref="ALP",
            swl_kg=1000,
        )
    with pytest.raises(NotFoundError):
        lifting.show_equipment(line_store, "NOPE")
    with pytest.raises(NotFoundError):
        lifting.add_equipment(
            line_store,
            ACTOR,
            code="CRANE-9",
            kind="gantry",
            station_ref="ZZZ",
            swl_kg=1000,
        )


def test_examination_clocks_by_kind(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    view = lifting.show_equipment(line_store, "CRANE-1", on=ON)
    assert view["fit"] is False
    assert "never thoroughly examined" in view["fitness_reasons"]
    examine_all(line_store)
    crane = lifting.show_equipment(line_store, "CRANE-1", on=ON)
    assert crane["fit"] is True
    assert crane["exam_interval_months"] == 12
    assert crane["exam_due_on"] == "2027-06-05"
    sling = lifting.show_equipment(line_store, "SLING-1", on=ON)
    assert sling["exam_interval_months"] == 6
    assert sling["exam_due_on"] == "2026-12-05"
    # Six months on the sling is out of date; the crane is not.
    later = date(2026, 12, 6)
    assert lifting.show_equipment(line_store, "SLING-1", on=later)["fit"] is False
    assert lifting.show_equipment(line_store, "CRANE-1", on=later)["fit"] is True
    # On the due day itself the examination still holds.
    due_day = date(2026, 12, 5)
    assert lifting.show_equipment(line_store, "SLING-1", on=due_day)["fit"] is True


def test_load_chart_derating(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    crane = lifting.get_equipment(line_store, "CRANE-1")
    assert lifting.derated_swl_kg(crane, 3) == 20000
    assert lifting.derated_swl_kg(crane, 2) == 20000  # never above marked SWL
    assert lifting.derated_swl_kg(crane, 6) == 10000
    assert lifting.derated_swl_kg(crane, 20) == 3000
    with pytest.raises(ValidationError, match="beyond the chart"):
        lifting.derated_swl_kg(crane, 21)
    with pytest.raises(ValidationError, match="planned at a radius"):
        lifting.derated_swl_kg(crane, None)
    gantry = lifting.get_equipment(line_store, "GANTRY-1")
    assert lifting.derated_swl_kg(gantry, None) == 10000
    with pytest.raises(ValidationError, match="no working radius"):
        lifting.derated_swl_kg(gantry, 5)


def test_plan_refuses_overload_at_radius(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    # 12t is fine close in but beyond the 10t derated load at 6m.
    with pytest.raises(ConflictError, match="derated safe working load"):
        plan(
            line_store,
            "CRANE-1",
            load_kg=12000,
            radius_m=6,
            plan_ref="LP-1",
        )
    lift = plan(line_store, "CRANE-1", load_kg=9000, radius_m=6, plan_ref="LP-1")
    assert lift["derated_swl_kg"] == 10000
    assert lift["utilisation_percent"] == 90.0
    assert lift["status"] == "planned"
    assert lift["appointed_person"] == "AP01"
    assert lift["operator"] == "OP01"


def test_plan_thresholds_need_a_written_plan(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    # Over five tonnes needs a plan even well inside the SWL.
    with pytest.raises(ValidationError, match="written lift plan"):
        plan(line_store, load_kg=6000)
    # Past 90% of the derated load needs one too, under five tonnes.
    with pytest.raises(ValidationError, match="written lift plan"):
        plan(line_store, "CHAIN-1", load_kg=4600)
    lift = plan(line_store, "CHAIN-1", load_kg=4600, plan_ref="LP-2")
    assert lift["plan_required"] is True
    # A light lift well inside the chart needs no plan.
    lift = plan(line_store, "SLING-1", load_kg=1000, planned_on=date(2026, 6, 7))
    assert lift["plan_required"] is False


def test_appointed_person_is_not_the_operator(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    with pytest.raises(ValidationError, match="never the operator"):
        plan(line_store, appointed_ref="OP01")


def test_overdue_examination_blocks_planning(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    # The sling's examination expires before this planned day.
    with pytest.raises(ConflictError, match="not fit to lift"):
        plan(line_store, "SLING-1", load_kg=1000, planned_on=date(2026, 12, 6))
    # Unexamined kit cannot be planned at all.
    lifting.add_equipment(
        line_store,
        ACTOR,
        code="SHACKLE-1",
        kind="shackle",
        station_ref="ALP",
        swl_kg=2000,
        registered_on=ON,
    )
    with pytest.raises(ConflictError, match="never thoroughly examined"):
        plan(line_store, "SHACKLE-1", load_kg=500)


def test_tandem_lift_rules(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    # Tandem always needs a written plan.
    with pytest.raises(ValidationError, match="written lift plan"):
        plan(
            line_store,
            "CRANE-1",
            load_kg=16000,
            radius_m=4,
            tandem_ref="CRANE-2",
        )
    # At 6m the smaller crane cannot carry its 8t half.
    with pytest.raises(ConflictError, match="each tandem crane carries"):
        plan(
            line_store,
            "CRANE-1",
            load_kg=16000,
            radius_m=6,
            plan_ref="LP-3",
            tandem_ref="CRANE-2",
        )
    lift = plan(
        line_store,
        "CRANE-1",
        load_kg=16000,
        radius_m=4,
        plan_ref="LP-3",
        tandem_ref="CRANE-2",
    )
    assert lift["tandem"] is True
    assert lift["second_equipment"] == "CRANE-2"
    assert lift["second_derated_swl_kg"] == 9000
    # A gantry cannot be half of a tandem lift.
    with pytest.raises(ValidationError, match="two cranes"):
        plan(
            line_store,
            "CRANE-1",
            load_kg=4000,
            radius_m=4,
            plan_ref="LP-4",
            tandem_ref="GANTRY-1",
            planned_on=date(2026, 6, 8),
        )


def test_tandem_cranes_share_a_station(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    lifting.add_equipment(
        line_store,
        ACTOR,
        code="CRANE-3",
        kind="mobile_crane",
        station_ref="BEX",
        swl_kg=20000,
        rated_radius_m=3,
        max_radius_m=20,
        registered_on=ON,
    )
    pass_exam(line_store, "CRANE-3")
    with pytest.raises(ValidationError, match="same station"):
        plan(
            line_store,
            "CRANE-1",
            load_kg=8000,
            radius_m=4,
            plan_ref="LP-5",
            tandem_ref="CRANE-3",
        )


def test_double_booking_same_day(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    plan(line_store)
    with pytest.raises(ConflictError, match="already booked"):
        plan(line_store, load_description="second lift same day")
    # Another day is fine.
    plan(line_store, planned_on=date(2026, 6, 7))


def test_defects_ground_by_severity(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    view = lifting.report_defect(
        line_store,
        ACTOR,
        "GANTRY-1",
        severity="minor",
        description="paint blistering on leg",
        by_ref="EX01",
        on=ON,
    )
    # A minor defect is chased, not grounding.
    assert view["fit"] is True
    assert view["open_defects"][0]["due_on"] == "2026-07-06"
    view = lifting.report_defect(
        line_store,
        ACTOR,
        "GANTRY-1",
        severity="critical",
        description="crack in cross beam weld",
        by_ref="EX01",
        on=ON,
    )
    assert view["status"] == "faulty"
    assert view["fit"] is False
    critical = [d for d in view["open_defects"] if d["severity"] == "critical"][0]
    assert critical["due_on"] == "2026-06-07"
    with pytest.raises(ConflictError, match="not fit to lift"):
        plan(line_store, planned_on=date(2026, 6, 9))
    view = lifting.remedy_defect(
        line_store,
        ACTOR,
        critical["code"],
        by_ref="EX01",
        remedy_note="weld ground out and rewelded",
        cost_cents=42000,
        on=date(2026, 6, 8),
    )
    # Repaired is not proved: still faulty until an examination passes.
    assert view["status"] == "faulty"
    view = lifting.record_exam(
        line_store,
        ACTOR,
        "GANTRY-1",
        by_ref="EX01",
        result="pass",
        on=date(2026, 6, 8),
    )
    assert view["status"] == "in_service"
    assert view["fit"] is True
    with pytest.raises(ConflictError, match="already remedied"):
        lifting.remedy_defect(
            line_store,
            ACTOR,
            critical["code"],
            by_ref="EX01",
            remedy_note="again",
            on=date(2026, 6, 9),
        )


def test_failed_examination_raises_a_defect(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    with pytest.raises(ValidationError, match="what failed"):
        lifting.record_exam(
            line_store, ACTOR, "SLING-1", by_ref="EX01", result="fail", on=ON
        )
    view = lifting.record_exam(
        line_store,
        ACTOR,
        "SLING-1",
        by_ref="EX01",
        result="fail",
        on=ON,
        note="cut webbing at the eye",
    )
    assert view["status"] == "faulty"
    assert view["open_defects"][0]["severity"] == "major"
    assert view["fit"] is False


def test_completion_rechecks_fitness_but_abort_always_works(
    line_store: Store,
):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    lift = plan(line_store, planned_on=date(2026, 6, 10))
    with pytest.raises(ValidationError, match="before its planned day"):
        lifting.finish_lift(line_store, ACTOR, lift["code"], "completed", on=ON)
    # A defect found after planning blocks completion...
    lifting.report_defect(
        line_store,
        ACTOR,
        "GANTRY-1",
        severity="major",
        description="hoist brake slipping",
        by_ref="EX01",
        on=date(2026, 6, 10),
    )
    with pytest.raises(ConflictError, match="not fit to lift"):
        lifting.finish_lift(
            line_store, ACTOR, lift["code"], "completed", on=date(2026, 6, 10)
        )
    # ...but nobody is talked out of aborting.
    with pytest.raises(ValidationError, match="says why"):
        lifting.finish_lift(
            line_store, ACTOR, lift["code"], "aborted", on=date(2026, 6, 10)
        )
    view = lifting.finish_lift(
        line_store,
        ACTOR,
        lift["code"],
        "aborted",
        on=date(2026, 6, 10),
        reason="brake fault found on pre-lift check",
    )
    assert view["status"] == "aborted"
    assert "brake fault" in view["outcome_reason"]
    with pytest.raises(TransitionError, match="cannot go from aborted"):
        lifting.finish_lift(
            line_store, ACTOR, lift["code"], "completed", on=date(2026, 6, 11)
        )


def test_complete_and_cancel_lifts(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    lift = plan(line_store)
    view = lifting.finish_lift(line_store, ACTOR, lift["code"], "completed", on=ON)
    assert view["status"] == "completed"
    assert view["outcome_on"] == "2026-06-06"
    other = plan(line_store, "CHAIN-1", load_kg=1000)
    view = lifting.finish_lift(
        line_store,
        ACTOR,
        other["code"],
        "cancelled",
        on=ON,
        reason="load not ready",
    )
    assert view["status"] == "cancelled"
    assert (
        lifting.list_lifts(line_store, status="completed")[0]["code"] == (lift["code"])
    )
    assert len(lifting.list_lifts(line_store, equipment_ref="GANTRY-1")) == 1


def test_withdrawal_gates(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    plan(line_store)
    with pytest.raises(ConflictError, match="planned lift"):
        lifting.set_status(
            line_store, ACTOR, "GANTRY-1", "withdrawn", reason="scrapped", on=ON
        )
    lifting.report_defect(
        line_store,
        ACTOR,
        "SLING-1",
        severity="minor",
        description="faded label",
        by_ref="EX01",
        on=ON,
    )
    with pytest.raises(ConflictError, match="open defect"):
        lifting.set_status(
            line_store, ACTOR, "SLING-1", "withdrawn", reason="scrapped", on=ON
        )
    view = lifting.set_status(
        line_store, ACTOR, "CHAIN-1", "withdrawn", reason="replaced", on=ON
    )
    assert view["status"] == "withdrawn"
    with pytest.raises(ValidationError, match="report a defect"):
        lifting.set_status(
            line_store, ACTOR, "CRANE-1", "faulty", reason="broken", on=ON
        )


def test_due_list_and_report(line_store: Store):
    setup_world(line_store)
    add_kit(line_store)
    examine_all(line_store)
    lift = plan(line_store)
    lifting.finish_lift(line_store, ACTOR, lift["code"], "completed", on=ON)
    stale = plan(line_store, "CHAIN-1", load_kg=1000, planned_on=ON)
    report = lifting.report(line_store, on=ON)
    assert report["equipment"] == 5
    assert report["by_kind"]["mobile_crane"] == 2
    assert report["fit"] == 5
    assert report["lifts_completed"] == 1
    assert report["kg_lifted"] == 2000
    # A month on, the stale planned lift and nothing else is due.
    due = lifting.due_list(line_store, on=date(2026, 7, 6))
    assert [entry["code"] for entry in due["stale_planned_lifts"]] == [stale["code"]]
    # In December the sling examination is overdue and it is unfit.
    due = lifting.due_list(line_store, on=date(2026, 12, 6))
    assert [e["equipment"] for e in due["exams_overdue"]] == ["SLING-1"]
    assert "SLING-1" in [e["equipment"] for e in due["unfit_equipment"]]
    # A fortnight before, it is merely due soon.
    due = lifting.due_list(line_store, on=date(2026, 11, 20))
    assert [e["equipment"] for e in due["exams_due_soon"]] == ["SLING-1"]
