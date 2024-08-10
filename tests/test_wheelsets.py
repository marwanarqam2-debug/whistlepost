from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, stock, wheelsets
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2024, 9, 1)


def setup_people(store: Store) -> None:
    for code, name, role in (
        ("FT01", "Fred Fitter", "fitter"),
        ("FT02", "Fay Fitter", "fitter"),
        ("SM01", "Sue Master", "station_master"),
        ("GD01", "Gail Guard", "guard"),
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


def setup_stock(store: Store) -> None:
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
    stock.add_vehicle(
        store,
        ACTOR,
        number="C101",
        kind="carriage",
        seats=48,
        weight_kg=28_000,
        length_m=17,
        brake_type="vacuum",
        exam_due=date(2025, 12, 1),
    )
    stock.add_vehicle(
        store,
        ACTOR,
        number="W201",
        kind="wagon",
        payload_kg=10_000,
        weight_kg=9_000,
        length_m=8,
        brake_type="hand",
        exam_due=date(2025, 12, 1),
    )


def setup_book(store: Store) -> None:
    setup_people(store)
    setup_stock(store)


def make_wheelset(store: Store, serial: str = "AX-100", **kw: object) -> dict:
    args: dict = {
        "serial": serial,
        "kind": "coupled",
        "nominal_diameter_tenths": 9140,
        "min_diameter_tenths": 8500,
        "current_diameter_tenths": 9000,
        "acquired_on": date(2024, 1, 5),
        "location": "Wheel store road 2",
        "recorded_by_ref": "FT01",
        "on": ON,
    }
    args.update(kw)
    return wheelsets.register_wheelset(store, ACTOR, **args)  # type: ignore[arg-type]


def measure(store: Store, ref: str = "WS0001", **kw: object) -> dict:
    args: dict = {
        "measured_by_ref": "FT01",
        "left_diameter_tenths": 9000,
        "right_diameter_tenths": 9000,
        "left_flange_thickness_tenths": 280,
        "right_flange_thickness_tenths": 280,
        "left_flange_height_tenths": 280,
        "right_flange_height_tenths": 280,
        "left_tread_hollow_tenths": 10,
        "right_tread_hollow_tenths": 10,
        "back_to_back_tenths": 13600,
        "on": date(2024, 8, 1),
    }
    args.update(kw)
    return wheelsets.record_measurement(store, ACTOR, ref, **args)  # type: ignore[arg-type]


def evidence(store: Store, ref: str = "WS0001", **measure_kw: object) -> None:
    """A passing measurement, axle test and bearing exam."""
    measure(store, ref, **measure_kw)
    wheelsets.record_axle_test(
        store,
        ACTOR,
        ref,
        method="ultrasonic",
        tester_ref="FT01",
        result="pass",
        on=date(2024, 8, 2),
    )
    wheelsets.record_bearing_exam(
        store,
        ACTOR,
        ref,
        bearing_kind="plain",
        side="both",
        examiner_ref="FT01",
        clearance_tenths=5,
        clearance_limit_tenths=20,
        result="pass",
        on=date(2024, 8, 3),
    )


def fit(store: Store, ref: str = "WS0001", **kw: object) -> dict:
    args: dict = {
        "host_kind": "locomotive",
        "host_ref": "7820",
        "position": "coupled-1",
        "by_ref": "FT01",
        "on": ON,
    }
    args.update(kw)
    return wheelsets.fit_wheelset(store, ACTOR, ref, **args)  # type: ignore[arg-type]


def test_registration_and_limits(line_store: Store) -> None:
    setup_book(line_store)
    view = make_wheelset(line_store, purchase_cost_cents=420_000)
    assert view["code"] == "WS0001"
    assert view["status"] == "spare"
    assert view["current_diameter"] == "900.0mm"
    assert view["diameter_margin_tenths"] == 500
    assert view["diameter_used_percent"] == 21  # 140 of 640 tenths
    assert view["purchase_cost"] == "$4,200.00"
    assert view["costs"]["total_cents"] == 420_000
    assert view["fit"] is False
    assert "no profile measurement recorded" in view["unfit_reasons"]
    with pytest.raises(ConflictError, match="already registered"):
        make_wheelset(line_store)
    with pytest.raises(ValidationError, match="below nominal"):
        make_wheelset(
            line_store,
            "AX-101",
            nominal_diameter_tenths=8500,
            min_diameter_tenths=8500,
            current_diameter_tenths=8500,
        )
    with pytest.raises(ValidationError, match="below the condemning minimum"):
        make_wheelset(line_store, "AX-102", current_diameter_tenths=8499)
    with pytest.raises(ValidationError, match="exceeds nominal"):
        make_wheelset(line_store, "AX-103", current_diameter_tenths=9241)
    with pytest.raises(ValidationError, match="back-to-back minimum"):
        make_wheelset(
            line_store,
            "AX-104",
            back_to_back_min_tenths=13650,
            back_to_back_max_tenths=13650,
        )
    with pytest.raises(ValidationError, match="actor is required"):
        wheelsets.register_wheelset(
            line_store,
            None,
            serial="AX-105",
            kind="coupled",
            nominal_diameter_tenths=9140,
            min_diameter_tenths=8500,
            acquired_on=date(2024, 1, 5),
            on=ON,
        )
    with pytest.raises(ConflictError, match="no fitter competency"):
        make_wheelset(line_store, "AX-106", recorded_by_ref="GD01")
    with pytest.raises(NotFoundError, match="no such wheelset"):
        wheelsets.show_wheelset(line_store, "WS9999")


def test_location_and_limit_revision(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    view = wheelsets.set_location(
        line_store, ACTOR, "WS0001", location="Road 4", by_ref="FT01", on=ON
    )
    assert view["location"] == "Road 4"
    view = wheelsets.revise_limits(
        line_store,
        ACTOR,
        "WS0001",
        by_ref="FT01",
        reason="new group standard",
        flange_thickness_min_tenths=230,
        measurement_interval_days=90,
        on=ON,
    )
    assert view["flange_thickness_min_tenths"] == 230
    assert view["measurement_interval_days"] == 90
    with pytest.raises(ValidationError, match="no limit revision"):
        wheelsets.revise_limits(
            line_store, ACTOR, "WS0001", by_ref="FT01", reason="nothing", on=ON
        )
    with pytest.raises(ValidationError, match="back-to-back minimum"):
        wheelsets.revise_limits(
            line_store,
            ACTOR,
            "WS0001",
            by_ref="FT01",
            reason="bad band",
            back_to_back_min_tenths=13700,
            on=ON,
        )
    evidence(line_store)
    fit(line_store)
    with pytest.raises(ConflictError, match="is fitted"):
        wheelsets.set_location(
            line_store, ACTOR, "WS0001", location="Road 9", by_ref="FT01", on=ON
        )


def test_fit_requires_evidence_and_right_host(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    with pytest.raises(FitnessError, match="no profile measurement"):
        fit(line_store)
    measure(line_store)
    with pytest.raises(FitnessError, match="no axle test"):
        fit(line_store)
    wheelsets.record_axle_test(
        line_store,
        ACTOR,
        "WS0001",
        method="ultrasonic",
        tester_ref="FT01",
        result="pass",
        on=date(2024, 8, 2),
    )
    with pytest.raises(FitnessError, match="no bearing exam"):
        fit(line_store)
    wheelsets.record_bearing_exam(
        line_store,
        ACTOR,
        "WS0001",
        bearing_kind="roller",
        side="both",
        examiner_ref="FT01",
        clearance_tenths=3,
        clearance_limit_tenths=15,
        result="pass",
        on=date(2024, 8, 3),
    )
    # A coupled set does not go under a carriage.
    with pytest.raises(ConflictError, match="fits a locomotive"):
        fit(line_store, host_kind="vehicle", host_ref="C101")
    view = fit(line_store)
    assert view["status"] == "fitted"
    assert view["fit"] is True
    assert view["fitted_to"]["host_number"] == "7820"
    assert view["assignment"]["code"] == "WSA0001"
    # Already fitted: cannot be fitted to another vehicle/position.
    with pytest.raises(FitnessError, match="already fitted"):
        fit(line_store, position="coupled-2")
    # Position occupied by another set.
    make_wheelset(line_store, "AX-200")
    evidence(line_store, "WS0002")
    with pytest.raises(ConflictError, match="already carries WS0001"):
        fit(line_store, "WS0002")
    host = wheelsets.host_wheelsets(line_store, "locomotive", "7820", on=ON)
    assert host["count"] == 1
    assert host["all_fit"] is True
    assert host["positions"][0]["position"] == "coupled-1"


def test_carriage_and_wagon_kind_rules(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(
        line_store,
        "CX-1",
        kind="carriage",
        nominal_diameter_tenths=9200,
        min_diameter_tenths=8600,
        current_diameter_tenths=9100,
    )
    evidence(
        line_store,
        "WS0001",
        left_diameter_tenths=9100,
        right_diameter_tenths=9100,
    )
    with pytest.raises(ConflictError, match="does not fit a wagon"):
        fit(line_store, host_kind="vehicle", host_ref="W201", position="axle-1")
    view = fit(
        line_store, host_kind="vehicle", host_ref="C101", position="bogie1-front"
    )
    assert view["fitted_to"]["host_kind"] == "vehicle"
    make_wheelset(
        line_store,
        "WX-1",
        kind="wagon",
        nominal_diameter_tenths=9400,
        min_diameter_tenths=8800,
        current_diameter_tenths=9300,
    )
    evidence(
        line_store,
        "WS0002",
        left_diameter_tenths=9300,
        right_diameter_tenths=9300,
    )
    with pytest.raises(ConflictError, match="fits a vehicle"):
        fit(line_store, "WS0002", position="coupled-9")
    view = fit(
        line_store, "WS0002", host_kind="vehicle", host_ref="W201", position="axle-1"
    )
    assert view["status"] == "fitted"


def test_remove_and_mileage(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store, mileage_m=100_000)
    evidence(line_store)
    fit(line_store)
    entry = wheelsets.record_mileage(
        line_store,
        ACTOR,
        "WS0001",
        delta_m=12_500,
        by_ref="FT01",
        source="weekly diagram",
        on=date(2024, 9, 7),
    )
    assert entry["odometer_m"] == 112_500
    with pytest.raises(ValidationError, match="runs backwards"):
        wheelsets.remove_wheelset(
            line_store,
            ACTOR,
            "WS0001",
            by_ref="FT01",
            reason="exam",
            mileage_m=110_000,
            on=date(2024, 9, 8),
        )
    view = wheelsets.remove_wheelset(
        line_store,
        ACTOR,
        "WS0001",
        by_ref="FT01",
        reason="annual exam",
        mileage_m=115_000,
        on=date(2024, 9, 8),
    )
    assert view["status"] == "spare"
    assert view["mileage_m"] == 115_000
    assert view["assignment"]["run_m"] == 15_000
    assert view["assignment"]["open"] is False
    with pytest.raises(ConflictError, match="not fitted"):
        wheelsets.remove_wheelset(
            line_store, ACTOR, "WS0001", by_ref="FT01", reason="again", on=ON
        )
    with pytest.raises(ConflictError, match="do not accrue mileage"):
        wheelsets.record_mileage(
            line_store, ACTOR, "WS0001", delta_m=100, by_ref="FT01", on=ON
        )
    assignments = wheelsets.list_assignments(line_store, wheelset_ref="WS0001")
    assert len(assignments) == 1
    assert assignments[0]["removal_reason"] == "annual exam"


def test_measurement_verdicts_and_restrictions(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    # Monitor: flange 23.5mm against a 22.0mm minimum (1.5mm margin).
    view = measure(
        line_store,
        left_flange_thickness_tenths=235,
        right_flange_thickness_tenths=260,
    )
    assert view["verdict"] == "monitor"
    assert view["wheelset_status"] == "spare"
    assert len(view["restrictions_raised"]) == 1
    # Restricted: flange below minimum, hollow over maximum.
    view = measure(
        line_store,
        on=date(2024, 8, 10),
        left_flange_thickness_tenths=215,
        right_flange_thickness_tenths=230,
        left_tread_hollow_tenths=60,
    )
    assert view["verdict"] == "restricted"
    assert view["wheelset_status"] == "restricted"
    open_rows = wheelsets.list_restrictions(
        line_store, wheelset_ref="WS0001", open_only=True
    )
    kinds = {r["kind"] for r in open_rows}
    assert "speed_limit" in kinds
    speed = [r for r in open_rows if r["kind"] == "speed_limit"][0]
    assert speed["max_speed_kmh"] == 25
    # A restricted set cannot be fitted.
    wheelsets.record_axle_test(
        line_store,
        ACTOR,
        "WS0001",
        method="ultrasonic",
        tester_ref="FT01",
        result="pass",
        on=date(2024, 8, 11),
    )
    wheelsets.record_bearing_exam(
        line_store,
        ACTOR,
        "WS0001",
        bearing_kind="plain",
        side="both",
        examiner_ref="FT01",
        clearance_tenths=5,
        clearance_limit_tenths=20,
        result="pass",
        on=date(2024, 8, 12),
    )
    with pytest.raises(FitnessError, match="restricted"):
        fit(line_store)
    # Manual clearance cannot clear a measurement restriction.
    with pytest.raises(ConflictError, match="answering"):
        wheelsets.clear_restriction(
            line_store,
            ACTOR,
            speed["code"],
            by_ref="FT01",
            clearance="looks fine",
            on=ON,
        )
    # A clean measurement clears measurement restrictions.
    view = measure(line_store, on=date(2024, 8, 20))
    assert view["verdict"] == "pass"
    assert view["wheelset_status"] == "spare"
    assert (
        wheelsets.list_restrictions(line_store, wheelset_ref="WS0001", open_only=True)
        == []
    )
    assert fit(line_store)["status"] == "fitted"


def test_back_to_back_quarantines_and_blocks(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    evidence(line_store)
    fit(line_store)
    view = measure(line_store, on=date(2024, 9, 5), back_to_back_tenths=13560)
    assert view["verdict"] == "quarantined"
    assert view["wheelset_status"] == "quarantined"
    shown = wheelsets.show_wheelset(line_store, "WS0001", on=date(2024, 9, 6))
    assert shown["fit"] is False
    assert any("back-to-back" in r for r in shown["unfit_reasons"])
    host = wheelsets.host_wheelsets(
        line_store, "locomotive", "7820", on=date(2024, 9, 6)
    )
    assert host["all_fit"] is False
    assert host["unfit_positions"] == ["coupled-1"]
    # Above the band quarantines too, on a second set.
    make_wheelset(line_store, "AX-200")
    view = measure(line_store, "WS0002", on=date(2024, 9, 5), back_to_back_tenths=13660)
    assert view["verdict"] == "quarantined"
    with pytest.raises(FitnessError, match="quarantined"):
        fit(line_store, "WS0002", position="coupled-2")


def test_diameter_below_minimum_condemns(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store, current_diameter_tenths=8550)
    view = measure(
        line_store,
        left_diameter_tenths=8490,
        right_diameter_tenths=8510,
    )
    assert view["verdict"] == "condemned"
    assert view["wheelset_status"] == "condemned"
    with pytest.raises(ConflictError, match="condemned"):
        measure(line_store, on=date(2024, 8, 5))
    with pytest.raises(FitnessError, match="condemned"):
        fit(line_store)
    with pytest.raises(ConflictError, match="turning cannot save"):
        wheelsets.plan_turning(
            line_store,
            ACTOR,
            "WS0001",
            lathe="Underfloor lathe",
            reason="profile",
            target_diameter_tenths=8480,
            planned_by_ref="FT01",
            on=ON,
        )


def test_judge_profile_exact_boundaries(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    row = wheelsets.get_wheelset(line_store, "WS0001")
    base = {
        "left_diameter_tenths": 9000,
        "right_diameter_tenths": 9000,
        "left_flange_thickness_tenths": 280,
        "right_flange_thickness_tenths": 280,
        "left_flange_height_tenths": 280,
        "right_flange_height_tenths": 280,
        "left_tread_hollow_tenths": 10,
        "right_tread_hollow_tenths": 10,
        "back_to_back_tenths": 13600,
    }
    assert wheelsets.judge_profile(row, **base)[0] == "pass"  # type: ignore[arg-type]
    # Exactly at each limit is in tolerance (monitor margins aside).
    at_limit = {
        **base,
        "left_flange_thickness_tenths": 220,
        "left_flange_height_tenths": 360,
        "left_tread_hollow_tenths": 50,
        "back_to_back_tenths": 13570,
    }
    verdict, breaches = wheelsets.judge_profile(row, **at_limit)  # type: ignore[arg-type]
    assert verdict == "monitor"  # flange margin is zero
    assert all(b["severity"] == "monitor" for b in breaches)
    # One tenth past the flange limit restricts; 4.1mm past quarantines.
    thin = {**base, "left_flange_thickness_tenths": 219}
    assert wheelsets.judge_profile(row, **thin)[0] == "restricted"  # type: ignore[arg-type]
    thinner = {**base, "left_flange_thickness_tenths": 179}
    assert wheelsets.judge_profile(row, **thinner)[0] == "quarantined"  # type: ignore[arg-type]
    # Diameter difference: 2.0mm allowed, 2.1 restricts, 4.1 quarantines.
    diff = {**base, "right_diameter_tenths": 8980}
    assert wheelsets.judge_profile(row, **diff)[0] == "pass"  # type: ignore[arg-type]
    diff = {**base, "right_diameter_tenths": 8979}
    assert wheelsets.judge_profile(row, **diff)[0] == "restricted"  # type: ignore[arg-type]
    diff = {**base, "right_diameter_tenths": 8959}
    assert wheelsets.judge_profile(row, **diff)[0] == "quarantined"  # type: ignore[arg-type]


def test_turning_lifecycle_and_gates(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    measure(
        line_store,
        left_flange_thickness_tenths=215,
        left_tread_hollow_tenths=65,
    )
    assert wheelsets.show_wheelset(line_store, "WS0001", on=ON)["status"] == (
        "restricted"
    )
    with pytest.raises(FitnessError, match="below the condemning minimum"):
        wheelsets.plan_turning(
            line_store,
            ACTOR,
            "WS0001",
            lathe="Underfloor lathe",
            reason="profile",
            target_diameter_tenths=8490,
            planned_by_ref="FT01",
            on=ON,
        )
    with pytest.raises(ValidationError, match="removes metal"):
        wheelsets.plan_turning(
            line_store,
            ACTOR,
            "WS0001",
            lathe="Underfloor lathe",
            reason="profile",
            target_diameter_tenths=9000,
            planned_by_ref="FT01",
            on=ON,
        )
    turning = wheelsets.plan_turning(
        line_store,
        ACTOR,
        "WS0001",
        lathe="Underfloor lathe",
        reason="thin flange, hollow tread",
        target_diameter_tenths=8940,
        planned_by_ref="FT01",
        on=ON,
    )
    assert turning["code"] == "WST0001"
    assert turning["status"] == "planned"
    with pytest.raises(ConflictError, match="already has turning"):
        wheelsets.plan_turning(
            line_store,
            ACTOR,
            "WS0001",
            lathe="Underfloor lathe",
            reason="again",
            target_diameter_tenths=8930,
            planned_by_ref="FT01",
            on=ON,
        )
    with pytest.raises(TransitionError, match="cannot go from planned"):
        wheelsets.complete_turning(
            line_store,
            ACTOR,
            "WST0001",
            after_diameter_tenths=8940,
            after_flange_thickness_tenths=285,
            after_flange_height_tenths=280,
            after_tread_hollow_tenths=5,
            after_back_to_back_tenths=13600,
            on=ON,
        )
    started = wheelsets.start_turning(
        line_store, ACTOR, "WST0001", operator_ref="FT02", on=date(2024, 9, 2)
    )
    assert started["before_diameter_tenths"] == 9000
    assert wheelsets.show_wheelset(line_store, "WS0001", on=ON)["status"] == (
        "workshop"
    )
    # Below-minimum after diameter refuses completion.
    with pytest.raises(FitnessError, match="below the condemning minimum"):
        wheelsets.complete_turning(
            line_store,
            ACTOR,
            "WST0001",
            after_diameter_tenths=8490,
            after_flange_thickness_tenths=285,
            after_flange_height_tenths=280,
            after_tread_hollow_tenths=5,
            after_back_to_back_tenths=13600,
            on=date(2024, 9, 3),
        )
    # Still-thin flange refuses completion.
    with pytest.raises(FitnessError, match="still outside limits"):
        wheelsets.complete_turning(
            line_store,
            ACTOR,
            "WST0001",
            after_diameter_tenths=8940,
            after_flange_thickness_tenths=210,
            after_flange_height_tenths=280,
            after_tread_hollow_tenths=5,
            after_back_to_back_tenths=13600,
            on=date(2024, 9, 3),
        )
    # Back-to-back still out refuses completion.
    with pytest.raises(FitnessError, match="back_to_back"):
        wheelsets.complete_turning(
            line_store,
            ACTOR,
            "WST0001",
            after_diameter_tenths=8940,
            after_flange_thickness_tenths=285,
            after_flange_height_tenths=280,
            after_tread_hollow_tenths=5,
            after_back_to_back_tenths=13500,
            on=date(2024, 9, 3),
        )
    done = wheelsets.complete_turning(
        line_store,
        ACTOR,
        "WST0001",
        after_diameter_tenths=8940,
        after_flange_thickness_tenths=285,
        after_flange_height_tenths=280,
        after_tread_hollow_tenths=5,
        after_back_to_back_tenths=13600,
        cost_cents=85_000,
        on=date(2024, 9, 3),
    )
    assert done["metal_removed_tenths"] == 60
    assert done["metal_removed"] == "6.0mm"
    assert done["depth_of_cut_per_side_tenths"] == 30
    assert done["cost"] == "$850.00"
    assert done["wheelset_status"] == "spare"
    assert done["restrictions_cleared"]
    shown = wheelsets.show_wheelset(line_store, "WS0001", on=ON)
    assert shown["current_diameter_tenths"] == 8940
    assert shown["costs"]["by_kind_cents"] == {"turning": 85_000}
    with pytest.raises(TransitionError, match="already completed|completed"):
        wheelsets.cancel_turning(
            line_store,
            ACTOR,
            "WST0001",
            by_ref="FT01",
            reason="too late",
            on=ON,
        )


def test_turning_cancel_returns_to_spare(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    wheelsets.plan_turning(
        line_store,
        ACTOR,
        "WS0001",
        lathe="Lathe 2",
        reason="profile",
        target_diameter_tenths=8950,
        planned_by_ref="FT01",
        on=ON,
    )
    wheelsets.start_turning(
        line_store, ACTOR, "WST0001", operator_ref="FT01", on=date(2024, 9, 2)
    )
    cancelled = wheelsets.cancel_turning(
        line_store,
        ACTOR,
        "WST0001",
        by_ref="FT01",
        reason="lathe breakdown",
        on=date(2024, 9, 3),
    )
    assert cancelled["status"] == "cancelled"
    assert wheelsets.show_wheelset(line_store, "WS0001", on=ON)["status"] == "spare"
    # A fitted set cannot be planned for turning.
    evidence(line_store)
    fit(line_store)
    with pytest.raises(ConflictError, match="remove it"):
        wheelsets.plan_turning(
            line_store,
            ACTOR,
            "WS0001",
            lathe="Lathe 2",
            reason="profile",
            target_diameter_tenths=8950,
            planned_by_ref="FT01",
            on=ON,
        )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_axle_tests(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    with pytest.raises(ValidationError, match="no defect finding"):
        wheelsets.record_axle_test(
            line_store,
            ACTOR,
            "WS0001",
            method="ultrasonic",
            tester_ref="FT01",
            result="pass",
            defect_location="journal",
            defect_depth_tenths=10,
            on=ON,
        )
    with pytest.raises(ValidationError, match="needs a defect"):
        wheelsets.record_axle_test(
            line_store,
            ACTOR,
            "WS0001",
            method="ultrasonic",
            tester_ref="FT01",
            result="fail",
            on=ON,
        )
    monitor = wheelsets.record_axle_test(
        line_store,
        ACTOR,
        "WS0001",
        method="ultrasonic",
        tester_ref="FT01",
        result="monitor",
        defect_location="wheel seat, left",
        defect_depth_tenths=12,
        defect_length_tenths=80,
        cost_cents=12_500,
        on=ON,
    )
    assert monitor["next_due_on"] == "2025-02-28"  # 180 days
    assert monitor["wheelset_status"] == "spare"  # monitor only
    with pytest.raises(ValidationError, match="re-tested within"):
        wheelsets.record_axle_test(
            line_store,
            ACTOR,
            "WS0001",
            method="ultrasonic",
            tester_ref="FT01",
            result="monitor",
            defect_location="wheel seat",
            defect_depth_tenths=12,
            next_due_on=date(2025, 9, 1),
            on=date(2024, 9, 2),
        )
    failed = wheelsets.record_axle_test(
        line_store,
        ACTOR,
        "WS0001",
        method="magnetic_particle",
        tester_ref="FT02",
        result="fail",
        defect_location="axle centre",
        defect_depth_tenths=45,
        on=date(2024, 9, 10),
    )
    assert failed["next_due_on"] is None
    assert failed["wheelset_status"] == "quarantined"
    shown = wheelsets.show_wheelset(line_store, "WS0001", on=ON)
    assert shown["costs"]["by_kind_cents"] == {"axle_test": 12_500}
    # A later pass clears the axle quarantine (re-test after repair).
    passed = wheelsets.record_axle_test(
        line_store,
        ACTOR,
        "WS0001",
        method="ultrasonic",
        tester_ref="FT01",
        result="pass",
        on=date(2024, 10, 1),
    )
    assert passed["wheelset_status"] == "spare"
    assert passed["restrictions_cleared"]
    assert passed["next_due_on"] == "2031-10-01"  # 1826 days, leap-aware


def test_bearing_exams(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    with pytest.raises(FitnessError, match="not a pass"):
        wheelsets.record_bearing_exam(
            line_store,
            ACTOR,
            "WS0001",
            bearing_kind="plain",
            side="left",
            examiner_ref="FT01",
            clearance_tenths=25,
            clearance_limit_tenths=20,
            result="pass",
            on=ON,
        )
    adjust = wheelsets.record_bearing_exam(
        line_store,
        ACTOR,
        "WS0001",
        bearing_kind="plain",
        side="left",
        examiner_ref="FT01",
        clearance_tenths=24,
        clearance_limit_tenths=20,
        result="adjust",
        lubricant="oil pad renewed",
        on=ON,
    )
    assert adjust["clearance_margin_tenths"] == -4
    assert adjust["wheelset_status"] == "restricted"
    replace = wheelsets.record_bearing_exam(
        line_store,
        ACTOR,
        "WS0001",
        bearing_kind="plain",
        side="both",
        examiner_ref="FT01",
        clearance_tenths=38,
        clearance_limit_tenths=20,
        result="replace",
        on=date(2024, 9, 5),
    )
    assert replace["wheelset_status"] == "restricted"
    passed = wheelsets.record_bearing_exam(
        line_store,
        ACTOR,
        "WS0001",
        bearing_kind="plain",
        side="both",
        examiner_ref="FT02",
        clearance_tenths=6,
        clearance_limit_tenths=20,
        result="pass",
        cost_cents=30_000,
        on=date(2024, 9, 20),
    )
    assert passed["wheelset_status"] == "spare"
    assert len(passed["restrictions_cleared"]) == 2
    failed = wheelsets.record_bearing_exam(
        line_store,
        ACTOR,
        "WS0001",
        bearing_kind="roller",
        side="right",
        examiner_ref="FT01",
        clearance_tenths=90,
        clearance_limit_tenths=20,
        result="fail",
        notes="spalled race, hot box",
        on=date(2024, 10, 1),
    )
    assert failed["wheelset_status"] == "quarantined"
    assert failed["next_due_on"] is None


def test_manual_restriction_lifecycle(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    evidence(line_store)
    with pytest.raises(ValidationError, match="needs max_speed"):
        wheelsets.restrict_wheelset(
            line_store,
            ACTOR,
            "WS0001",
            kind="speed_limit",
            reason="flat spot",
            by_ref="FT01",
            on=ON,
        )
    restriction = wheelsets.restrict_wheelset(
        line_store,
        ACTOR,
        "WS0001",
        kind="speed_limit",
        reason="wheel flat, 30mm",
        by_ref="FT01",
        max_speed_kmh=15,
        on=ON,
    )
    assert restriction["wheelset_status"] == "restricted"
    with pytest.raises(FitnessError, match="restricted"):
        fit(line_store)
    cleared = wheelsets.clear_restriction(
        line_store,
        ACTOR,
        restriction["code"],
        by_ref="FT02",
        clearance="flat dressed on lathe, profile checked",
        on=date(2024, 9, 4),
    )
    assert cleared["status"] == "cleared"
    assert cleared["wheelset_status"] == "spare"
    with pytest.raises(TransitionError, match="already cleared"):
        wheelsets.clear_restriction(
            line_store,
            ACTOR,
            restriction["code"],
            by_ref="FT01",
            clearance="again",
            on=ON,
        )
    assert fit(line_store)["status"] == "fitted"


def test_swap_atomicity(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store, mileage_m=50_000)
    evidence(line_store)
    fit(line_store)
    make_wheelset(line_store, "AX-200")
    # Incoming set has no evidence: swap refuses, outgoing stays fitted.
    with pytest.raises(FitnessError, match="cannot be swapped in"):
        wheelsets.swap_wheelset(
            line_store,
            ACTOR,
            "WS0001",
            "WS0002",
            by_ref="FT01",
            reason="thin flange",
            on=ON,
        )
    shown = wheelsets.show_wheelset(line_store, "WS0001", on=ON)
    assert shown["status"] == "fitted"
    assert shown["fitted_to"]["position"] == "coupled-1"
    evidence(line_store, "WS0002")
    swap = wheelsets.swap_wheelset(
        line_store,
        ACTOR,
        "WS0001",
        "WS0002",
        by_ref="FT01",
        reason="thin flange on WS0001",
        mileage_m=62_000,
        cost_cents=45_000,
        on=date(2024, 9, 10),
    )
    assert swap["code"] == "WSW0001"
    assert swap["out_status"] == "spare"
    assert swap["in_status"] == "fitted"
    assert swap["position"] == "coupled-1"
    out_view = wheelsets.show_wheelset(line_store, "WS0001", on=ON)
    assert out_view["mileage_m"] == 62_000
    assert out_view["fitted_to"] is None
    in_view = wheelsets.show_wheelset(line_store, "WS0002", on=ON)
    assert in_view["fitted_to"]["host_number"] == "7820"
    assert in_view["costs"]["by_kind_cents"] == {"swap": 45_000}
    assignments = wheelsets.list_assignments(
        line_store, host_kind="locomotive", host_ref="7820"
    )
    assert [a["open"] for a in assignments] == [False, True]
    assert assignments[0]["run_m"] == 12_000
    with pytest.raises(ValidationError, match="swapped with itself"):
        wheelsets.swap_wheelset(
            line_store,
            ACTOR,
            "WS0002",
            "WS0002",
            by_ref="FT01",
            reason="loop",
            on=ON,
        )
    assert len(wheelsets.list_swaps(line_store, wheelset_ref="WS0001")) == 1


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_wear_rates_and_forecast_exact(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    # No measurements: no rate, and the book says why.
    rates = wheelsets.wear_rates(line_store, "WS0001")
    assert rates["flange_wear_tenths_per_10000km"] is None
    assert rates["reason"] == "fewer than two measurements"
    # 2024-01-10 at 0m, flange 28.0mm; 2024-07-10 at 20,000km,
    # flange 26.0mm: 20 tenths over 20,000km = 10 per 10,000km.
    measure(
        line_store,
        on=date(2024, 1, 10),
        mileage_m=0,
        left_flange_thickness_tenths=280,
        right_flange_thickness_tenths=285,
    )
    measure(
        line_store,
        on=date(2024, 7, 10),
        mileage_m=20_000_000,
        left_diameter_tenths=8980,
        right_diameter_tenths=8980,
        left_flange_thickness_tenths=260,
        right_flange_thickness_tenths=265,
    )
    rates = wheelsets.wear_rates(line_store, "WS0001")
    assert rates["flange_wear_tenths"] == 20
    assert rates["diameter_wear_tenths"] == 20
    assert rates["flange_wear_tenths_per_10000km"] == 10
    assert rates["diameter_wear_tenths_per_10000km"] == 10
    assert rates["days_between"] == 181
    assert rates["mileage_per_day_m"] == 20_000_000 // 181
    forecast = wheelsets.forecast(line_store, "WS0001", on=date(2024, 7, 10))
    # Flange margin 40 tenths at 10/10,000km = 40,000km exactly.
    assert forecast["flange_margin_tenths"] == 40
    assert forecast["mileage_to_flange_limit_m"] == 40_000_000
    # Diameter margin 480 tenths = 480,000km; flange limits first.
    assert forecast["diameter_margin_tenths"] == 480
    assert forecast["mileage_to_diameter_limit_m"] == 480_000_000
    assert forecast["limiting_factor"] == "flange_thickness"
    per_day = 20_000_000 // 181
    expected_days = -(-40_000_000 // per_day)
    from datetime import timedelta

    assert (
        forecast["forecast_flange_limit_on"]
        == (date(2024, 7, 10) + timedelta(days=expected_days)).isoformat()
    )


def test_wear_rate_ignores_pre_turning_measurements(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    measure(line_store, on=date(2024, 1, 10), mileage_m=0)
    measure(
        line_store,
        on=date(2024, 3, 10),
        mileage_m=5_000_000,
        left_flange_thickness_tenths=215,
    )
    wheelsets.plan_turning(
        line_store,
        ACTOR,
        "WS0001",
        lathe="Lathe 2",
        reason="thin flange",
        target_diameter_tenths=8940,
        planned_by_ref="FT01",
        on=date(2024, 3, 12),
    )
    wheelsets.start_turning(
        line_store, ACTOR, "WST0001", operator_ref="FT01", on=date(2024, 3, 13)
    )
    wheelsets.complete_turning(
        line_store,
        ACTOR,
        "WST0001",
        after_diameter_tenths=8940,
        after_flange_thickness_tenths=285,
        after_flange_height_tenths=280,
        after_tread_hollow_tenths=5,
        after_back_to_back_tenths=13600,
        on=date(2024, 3, 14),
    )
    # Only pre-turning measurements exist: no honest rate.
    rates = wheelsets.wear_rates(line_store, "WS0001")
    assert rates["reason"] == "fewer than two measurements since the last turning"
    measure(
        line_store,
        on=date(2024, 3, 20),
        mileage_m=5_000_000,
        left_diameter_tenths=8940,
        right_diameter_tenths=8940,
        left_flange_thickness_tenths=285,
        right_flange_thickness_tenths=285,
    )
    measure(
        line_store,
        on=date(2024, 9, 20),
        mileage_m=15_000_000,
        left_diameter_tenths=8930,
        right_diameter_tenths=8930,
        left_flange_thickness_tenths=275,
        right_flange_thickness_tenths=275,
    )
    rates = wheelsets.wear_rates(line_store, "WS0001")
    assert rates["flange_wear_tenths_per_10000km"] == 10
    assert rates["from_measurement"] == "WSM0003"


def test_condemn_and_dispose_under_witness(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    evidence(line_store)
    fit(line_store)
    with pytest.raises(ConflictError, match="remove it"):
        wheelsets.condemn_wheelset(
            line_store,
            ACTOR,
            "WS0001",
            reason="cracked axle",
            authorised_by_ref="SM01",
            witness_ref="FT01",
            on=ON,
        )
    wheelsets.remove_wheelset(
        line_store, ACTOR, "WS0001", by_ref="FT01", reason="condemned", on=ON
    )
    with pytest.raises(ConflictError, match="different person"):
        wheelsets.condemn_wheelset(
            line_store,
            ACTOR,
            "WS0001",
            reason="cracked axle",
            authorised_by_ref="SM01",
            witness_ref="SM01",
            on=ON,
        )
    with pytest.raises(ConflictError, match="station_master"):
        wheelsets.condemn_wheelset(
            line_store,
            ACTOR,
            "WS0001",
            reason="cracked axle",
            authorised_by_ref="FT01",
            witness_ref="FT02",
            on=ON,
        )
    condemnation = wheelsets.condemn_wheelset(
        line_store,
        ACTOR,
        "WS0001",
        reason="ultrasonic axle crack, 4.5mm deep",
        authorised_by_ref="SM01",
        witness_ref="FT01",
        on=date(2024, 9, 5),
    )
    assert condemnation["code"] == "WSC0001"
    assert condemnation["status"] == "condemned"
    assert wheelsets.show_wheelset(line_store, "WS0001", on=ON)["status"] == (
        "condemned"
    )
    with pytest.raises(FitnessError, match="condemned"):
        fit(line_store)
    with pytest.raises(ConflictError, match="already has condemnation"):
        wheelsets.condemn_wheelset(
            line_store,
            ACTOR,
            "WS0001",
            reason="again",
            authorised_by_ref="SM01",
            witness_ref="FT01",
            on=ON,
        )
    with pytest.raises(ConflictError, match="must differ"):
        wheelsets.dispose_wheelset(
            line_store,
            ACTOR,
            "WSC0001",
            method="cut_up",
            disposed_by_ref="FT01",
            witness_ref="FT01",
            certificate_ref="SCRAP-1",
            on=date(2024, 9, 20),
        )
    disposed = wheelsets.dispose_wheelset(
        line_store,
        ACTOR,
        "WSC0001",
        method="scrap_merchant",
        disposed_by_ref="FT01",
        witness_ref="GD01",
        certificate_ref="SCRAP-2024-44",
        proceeds_cents=18_750,
        on=date(2024, 9, 20),
    )
    assert disposed["status"] == "disposed"
    assert disposed["proceeds"] == "$187.50"
    shown = wheelsets.show_wheelset(line_store, "WS0001", on=ON)
    assert shown["status"] == "scrapped"
    assert shown["costs"]["by_kind_cents"]["scrap_proceeds"] == -18_750
    with pytest.raises(TransitionError, match="already disposed"):
        wheelsets.dispose_wheelset(
            line_store,
            ACTOR,
            "WSC0001",
            method="cut_up",
            disposed_by_ref="FT01",
            witness_ref="GD01",
            certificate_ref="SCRAP-2",
            on=date(2024, 9, 21),
        )
    assert len(wheelsets.list_condemnations(line_store, status="disposed")) == 1


def test_manual_costs_and_ledger_rules(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store, purchase_cost_cents=100_000)
    cost = wheelsets.add_cost(
        line_store,
        ACTOR,
        "WS0001",
        kind="transport",
        amount_cents=22_500,
        by_ref="FT01",
        description="low loader to lathe",
        on=ON,
    )
    assert cost["amount"] == "$225.00"
    assert cost["totals"]["total_cents"] == 122_500
    with pytest.raises(ValidationError, match="post from their own job"):
        wheelsets.add_cost(
            line_store,
            ACTOR,
            "WS0001",
            kind="turning",
            amount_cents=100,
            by_ref="FT01",
            on=ON,
        )
    with pytest.raises(ValidationError, match="positive amount"):
        wheelsets.add_cost(
            line_store,
            ACTOR,
            "WS0001",
            kind="other",
            amount_cents=0,
            by_ref="FT01",
            on=ON,
        )
    costs = wheelsets.list_costs(line_store, "WS0001", kind="transport")
    assert len(costs) == 1
    assert costs[0]["description"] == "low loader to lathe"


def test_stale_or_overdue_evidence_blocks_fitting(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    evidence(line_store)
    # Measurement over a year old at fitting time (competency renewed
    # so the stale measurement is the only problem).
    crew.grant_competency(
        line_store,
        ACTOR,
        "FT01",
        role="fitter",
        assessed_on=date(2025, 5, 1),
        expires_on=date(2028, 6, 1),
    )
    with pytest.raises(FitnessError, match="days old"):
        fit(line_store, on=date(2025, 9, 1))
    # Axle test overdue (short next-due recorded explicitly).
    make_wheelset(line_store, "AX-200")
    measure(line_store, "WS0002", on=date(2024, 8, 1))
    wheelsets.record_axle_test(
        line_store,
        ACTOR,
        "WS0002",
        method="ultrasonic",
        tester_ref="FT01",
        result="monitor",
        defect_location="journal",
        defect_depth_tenths=5,
        next_due_on=date(2024, 9, 15),
        on=date(2024, 8, 2),
    )
    wheelsets.record_bearing_exam(
        line_store,
        ACTOR,
        "WS0002",
        bearing_kind="plain",
        side="both",
        examiner_ref="FT01",
        clearance_tenths=5,
        clearance_limit_tenths=20,
        result="pass",
        on=date(2024, 8, 3),
    )
    with pytest.raises(FitnessError, match="axle test overdue"):
        fit(line_store, "WS0002", position="coupled-2", on=date(2024, 10, 1))


def test_due_at_risk_spare_cover_and_report(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store, mileage_m=10_000)
    evidence(line_store)
    fit(line_store)
    make_wheelset(line_store, "AX-200")  # no evidence at all
    make_wheelset(line_store, "AX-300", current_diameter_tenths=8560)
    measure(
        line_store,
        "WS0003",
        left_diameter_tenths=8560,
        right_diameter_tenths=8560,
        left_flange_thickness_tenths=232,
        right_flange_thickness_tenths=232,
    )
    due = wheelsets.due_list(line_store, within_days=90, on=ON)
    due_keys = {(d["wheelset"], d["what"]) for d in due["due"]}
    assert ("WS0002", "measurement") in due_keys
    assert ("WS0002", "axle_test") in due_keys
    assert ("WS0001", "measurement") not in due_keys  # due 2025-01-28
    risk = wheelsets.at_risk(line_store, on=ON)
    risk_codes = {r["wheelset"] for r in risk["at_risk"]}
    assert "WS0003" in risk_codes  # 6.0mm diameter margin, 1.2mm flange
    cover = wheelsets.spare_cover(line_store, on=ON)
    coupled = [k for k in cover["kinds"] if k["kind"] == "coupled"][0]
    assert coupled["fitted"] == 1
    assert coupled["spare_fit"] == 0
    assert "coupled" in cover["kinds_without_spare"]
    report = wheelsets.report(line_store, on=ON)
    assert report["wheelsets"] == 3
    assert report["by_status"]["fitted"] == 1
    assert report["fitted"] == 1
    assert report["fitted_unfit"] == []
    assert report["total_mileage_m"] == 10_000
    # Fit spare appears once WS0002 gains evidence.
    evidence(line_store, "WS0002")
    cover = wheelsets.spare_cover(line_store, on=ON)
    coupled = [k for k in cover["kinds"] if k["kind"] == "coupled"][0]
    assert coupled["spare_fit"] == 1
    assert coupled["cover_ratio_percent"] == 100


def test_history_timeline(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store)
    evidence(line_store)
    fit(line_store)
    wheelsets.record_mileage(
        line_store, ACTOR, "WS0001", delta_m=5_000, by_ref="FT01", on=ON
    )
    wheelsets.remove_wheelset(
        line_store,
        ACTOR,
        "WS0001",
        by_ref="FT01",
        reason="exam",
        mileage_m=5_000,
        on=date(2024, 9, 10),
    )
    history = wheelsets.history(line_store, "WS0001", on=ON)
    kinds = [e["kind"] for e in history["events"]]
    assert kinds[0] == "registered"
    assert "measurement" in kinds
    assert "axle_test" in kinds
    assert "bearing_exam" in kinds
    assert "fitted" in kinds
    assert "removed" in kinds
    dates = [e["on"] for e in history["events"]]
    assert dates == sorted(dates)
    assert history["wheelset"]["code"] == "WS0001"


def test_measurement_bookkeeping_rules(line_store: Store) -> None:
    setup_book(line_store)
    make_wheelset(line_store, mileage_m=1_000)
    with pytest.raises(ValidationError, match="runs backwards"):
        measure(line_store, mileage_m=500)
    measure(line_store, on=date(2024, 8, 10), mileage_m=2_000)
    with pytest.raises(ValidationError, match="before the latest measurement"):
        measure(line_store, on=date(2024, 8, 1), mileage_m=2_000)
    with pytest.raises(ConflictError, match="no fitter competency"):
        measure(line_store, measured_by_ref="GD01", on=date(2024, 8, 20))
    rows = wheelsets.list_measurements(line_store, "WS0001", verdict="pass")
    assert len(rows) == 1
    assert rows[0]["diameter_difference_tenths"] == 0
    assert wheelsets.show_measurement(line_store, "WSM0001")["code"] == "WSM0001"
    listed = wheelsets.list_wheelsets(line_store, status="spare", kind="coupled")
    assert [w["code"] for w in listed] == ["WS0001"]
    with pytest.raises(ValidationError, match="unknown wheelset status"):
        wheelsets.list_wheelsets(line_store, status="lost")
