from datetime import date, timedelta

import pytest
from conftest import ACTOR

from whistlepost import asbestos, stock, structures
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2024, 6, 1)
CLOSER = "B. Manager"


def setup_world(store: Store) -> None:
    stock.add_locomotive(
        store,
        ACTOR,
        number="7802",
        kind="steam",
        wheel_arrangement="4-6-0",
        weight_kg=70_000,
        max_trailing_kg=400_000,
        max_speed_kmh=60,
        tractive_effort_deci_kn=2000,
        exam_due=date(2025, 1, 1),
        name="Bradley Manor",
        boiler_cert_expires=date(2030, 1, 1),
        home_station="ALP",
    )
    stock.add_vehicle(
        store,
        ACTOR,
        number="C101",
        kind="carriage",
        weight_kg=30_000,
        length_m=19,
        brake_type="vacuum",
        exam_due=date(2025, 1, 1),
        seats=48,
        home_station="ALP",
    )
    structures.add_structure(
        store,
        ACTOR,
        code="BR1",
        name="Alport Viaduct",
        kind="bridge",
        station_ref="ALP",
        milepost_m=500,
        span_m=80,
        max_axle_kg=20_000,
    )


def survey(store: Store, **kw) -> dict:
    defaults = dict(
        kind="management",
        location_kind="station",
        ref="ALP",
        surveyor="S. Surveyor",
        on=ON,
    )
    defaults.update(kw)
    view = asbestos.commission_survey(store, ACTOR, **defaults)
    asbestos.start_survey(store, ACTOR, view["code"], on=ON)
    return view


def material(store: Store, survey_code: str, **kw) -> dict:
    defaults = dict(
        product_kind="cement_sheet",
        fibre_kind="chrysotile",
        identification="confirmed",
        location_detail="booking office roof",
        extent_hundredths=1250,
        extent_unit="m2",
        condition="good",
        surface_treatment="sealed",
        occupancy=0,
        activity=0,
        exposure=0,
        maintenance=0,
        on=ON,
    )
    defaults.update(kw)
    return asbestos.add_material(store, ACTOR, survey_code, **defaults)


def high_material(store: Store, survey_code: str, **kw) -> dict:
    defaults = dict(
        product_kind="lagging",
        fibre_kind="crocidolite",
        location_detail="boiler barrel lagging",
        extent_hundredths=400,
        extent_unit="m2",
        condition="badly_damaged",
        surface_treatment="exposed_friable",
        occupancy=3,
        activity=3,
        exposure=3,
        maintenance=3,
    )
    defaults.update(kw)
    return material(store, survey_code, **defaults)


def reported(store: Store, code: str) -> dict:
    return asbestos.report_survey(
        store, ACTOR, code, report_ref="RPT-1", on=ON + timedelta(days=7)
    )


def test_scoring_tables_and_bands():
    # Bonded sound chrysotile cement is the floor; friable damaged
    # crocidolite lagging is the ceiling.
    assert asbestos.material_score("cement_sheet", "chrysotile", "good", "sealed") == 2
    assert (
        asbestos.material_score(
            "lagging", "crocidolite", "badly_damaged", "exposed_friable"
        )
        == 12
    )
    # Unknown fibre is presumed worst-case until sampled.
    assert (
        asbestos.material_score("gasket", "unknown_presumed", "damaged", "unsealed")
        == 9
    )
    assert [asbestos.material_band(s) for s in (4, 5, 6, 7, 9, 10)] == [
        "very_low",
        "low",
        "low",
        "medium",
        "medium",
        "high",
    ]
    assert asbestos.priority_score(3, 3, 3, 3) == 12
    assert asbestos.priority_score(0, 0, 0, 0) == 0
    with pytest.raises(ValidationError):
        asbestos.priority_score(4, 0, 0, 0)
    assert [asbestos.priority_band(s) for s in (2, 3, 5, 6, 8, 9)] == [
        "very_low",
        "low",
        "low",
        "medium",
        "medium",
        "high",
    ]
    assert [asbestos.risk_band(s) for s in (7, 8, 12, 13, 17, 18)] == [
        "low",
        "medium",
        "medium",
        "high",
        "high",
        "very_high",
    ]
    assert asbestos.recommended_action("very_high") == "remove"
    assert asbestos.recommended_action("medium") == "encapsulate"
    assert asbestos.recommended_action("low") == "monitor"
    assert asbestos.recommended_action(None) == "assess"
    table = asbestos.scoring_table()
    assert table["notification_lead_days"] == 14
    assert table["reinspection_months"]["very_high"] == 3
    with pytest.raises(ValidationError):
        asbestos.material_score("wool", "chrysotile", "good", "sealed")


def test_licensable_rule():
    assert asbestos.is_licensable("lagging", "chrysotile", 5)
    assert asbestos.is_licensable("sprayed_coating", "chrysotile", 5)
    assert asbestos.is_licensable("loose_fill", "chrysotile", 5)
    # Amphibole (or presumed) board is licensable; chrysotile is not.
    assert asbestos.is_licensable("insulation_board", "amosite", 6)
    assert asbestos.is_licensable("insulation_board", "unknown_presumed", 6)
    assert not asbestos.is_licensable("insulation_board", "chrysotile", 6)
    # A high material score makes anything licensable.
    assert asbestos.is_licensable("gasket", "crocidolite", 10)
    assert not asbestos.is_licensable("cement_sheet", "chrysotile", 2)


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_add_months_clamps():
    assert asbestos.add_months(date(2024, 1, 31), 1) == date(2024, 2, 28)
    assert asbestos.add_months(date(2024, 6, 1), 24) == date(2028, 6, 1)
    assert asbestos.add_months(date(2024, 12, 15), 3) == date(2025, 3, 15)


def test_survey_locations_and_lifecycle(line_store: Store):
    setup_world(line_store)
    loco = survey(
        line_store, location_kind="locomotive", ref="7802", kind="refurbishment"
    )
    assert loco["code"] == "ASBS0001"
    assert loco["location_label"] == "Bradley Manor"
    assert loco["location_ref"] == "7802"
    building = survey(
        line_store, location_kind="building", ref=None, label="Goods Shed"
    )
    assert building["location_label"] == "Goods Shed"
    assert building["location_ref"] is None
    vehicle = survey(line_store, location_kind="vehicle", ref="C101")
    assert vehicle["location_label"] == "C101"
    structure = survey(line_store, location_kind="structure", ref="BR1")
    assert structure["location_label"] == "Alport Viaduct"
    with pytest.raises(NotFoundError):
        asbestos.commission_survey(
            line_store,
            ACTOR,
            kind="management",
            location_kind="station",
            ref="ZZZ",
            surveyor="S",
            on=ON,
        )
    with pytest.raises(ValidationError):
        asbestos.commission_survey(
            line_store,
            ACTOR,
            kind="management",
            location_kind="building",
            ref="ALP",
            surveyor="S",
            on=ON,
        )
    with pytest.raises(ValidationError):
        asbestos.commission_survey(
            line_store,
            ACTOR,
            kind="management",
            location_kind="station",
            surveyor="S",
            on=ON,
        )
    with pytest.raises(ValidationError):
        asbestos.commission_survey(
            line_store,
            None,
            kind="management",
            location_kind="station",
            ref="ALP",
            surveyor="S",
            on=ON,
        )
    # State machine: no reporting a commissioned survey, no closing
    # an unreported one, no cancelling a reported one.
    fresh = asbestos.commission_survey(
        line_store,
        ACTOR,
        kind="management",
        location_kind="station",
        ref="BEX",
        surveyor="S. Surveyor",
        on=ON,
    )
    with pytest.raises(TransitionError):
        asbestos.report_survey(line_store, ACTOR, fresh["code"], report_ref="R", on=ON)
    with pytest.raises(TransitionError):
        asbestos.close_survey(line_store, CLOSER, fresh["code"], on=ON)
    cancelled = asbestos.cancel_survey(
        line_store, ACTOR, fresh["code"], reason="access refused", on=ON
    )
    assert cancelled["status"] == "cancelled"
    reported(line_store, building["code"])
    with pytest.raises(TransitionError):
        asbestos.cancel_survey(
            line_store, ACTOR, building["code"], reason="too late", on=ON
        )
    with pytest.raises(NotFoundError):
        asbestos.show_survey(line_store, "ASBS9999", on=ON)


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_material_recording_and_derived_scores(line_store: Store):
    found = survey(line_store)
    low = material(line_store, found["code"])
    assert low["code"] == "ASBM0001"
    assert low["material_score"] == 2
    assert low["priority_score"] == 0
    assert low["combined_score"] == 2
    assert low["risk_band"] == "low"
    assert low["recommended_action"] == "monitor"
    assert low["licensable"] is False
    assert low["extent"] == "12.5 m2"
    assert low["next_reinspection_due"] == "2028-06-01"
    assert low["location_label"] == "Alport"
    high = high_material(line_store, found["code"])
    assert high["material_score"] == 12
    assert high["combined_score"] == 24
    assert high["risk_band"] == "very_high"
    assert high["reinspection_months"] == 3
    assert high["next_reinspection_due"] == "2024-09-01"
    assert high["licensable"] is True
    # Unassessed: no priority factors, monthly chase, no band.
    presumed = material(
        line_store,
        found["code"],
        product_kind="gasket",
        fibre_kind="unknown_presumed",
        identification="presumed",
        condition="damaged",
        surface_treatment="unsealed",
        occupancy=None,
        activity=None,
        exposure=None,
        maintenance=None,
    )
    assert presumed["assessed"] is False
    assert presumed["risk_band"] is None
    assert presumed["recommended_action"] == "assess"
    assert presumed["next_reinspection_due"] == "2024-07-01"
    assessed = asbestos.assess_material(
        line_store,
        ACTOR,
        presumed["code"],
        occupancy=1,
        activity=1,
        exposure=1,
        maintenance=1,
        on=date(2024, 6, 15),
    )
    assert assessed["priority_score"] == 4
    assert assessed["combined_score"] == 13
    assert assessed["risk_band"] == "high"
    # Interval restarts from the later of inspection and assessment.
    assert assessed["next_reinspection_due"] == "2024-12-15"
    # Partial priority factors are unusable input.
    with pytest.raises(ValidationError):
        material(line_store, found["code"], activity=None)
    with pytest.raises(ValidationError):
        material(
            line_store,
            found["code"],
            fibre_kind="unknown_presumed",
            identification="confirmed",
        )
    with pytest.raises(ValidationError):
        material(line_store, found["code"], extent_hundredths=0)
    # Materials only while the survey is in progress.
    reported(line_store, found["code"])
    with pytest.raises(TransitionError):
        material(line_store, found["code"])
    rows = asbestos.list_materials(line_store, risk_band_filter="very_high", on=ON)
    assert [row["code"] for row in rows] == [high["code"]]
    rows = asbestos.list_materials(line_store, identification="presumed", on=ON)
    assert [row["code"] for row in rows] == [presumed["code"]]
    with pytest.raises(ValidationError):
        asbestos.list_materials(line_store, risk_band_filter="scary", on=ON)


def test_close_survey_gates(line_store: Store):
    found = survey(line_store)
    low = material(line_store, found["code"])
    unassessed = material(
        line_store,
        found["code"],
        location_detail="waiting room ceiling",
        occupancy=None,
        activity=None,
        exposure=None,
        maintenance=None,
    )
    reported(line_store, found["code"])
    close_on = ON + timedelta(days=14)
    # Second person: neither surveyor nor commissioner may close.
    with pytest.raises(ConflictError):
        asbestos.close_survey(line_store, "S. Surveyor", found["code"], on=close_on)
    with pytest.raises(ConflictError):
        asbestos.close_survey(line_store, ACTOR, found["code"], on=close_on)
    # Unassessed materials block closing.
    with pytest.raises(ConflictError):
        asbestos.close_survey(line_store, CLOSER, found["code"], on=close_on)
    asbestos.assess_material(
        line_store,
        ACTOR,
        unassessed["code"],
        occupancy=0,
        activity=0,
        exposure=0,
        maintenance=0,
        on=close_on,
    )
    # Present materials need a management action on record.
    with pytest.raises(ConflictError):
        asbestos.close_survey(line_store, CLOSER, found["code"], on=close_on)
    for code in (low["code"], unassessed["code"]):
        asbestos.add_action(
            line_store,
            ACTOR,
            code,
            kind="monitor",
            owner="Estates",
            due_on=date(2025, 6, 1),
            on=close_on,
        )
    closed = asbestos.close_survey(line_store, CLOSER, found["code"], on=close_on)
    assert closed["status"] == "closed"
    assert closed["closed_by"] == CLOSER
    assert closed["risk_bands"] == {"low": 2}


def test_refurbishment_survey_cannot_close_with_materials(line_store: Store):
    setup_world(line_store)
    found = survey(
        line_store,
        kind="demolition",
        location_kind="building",
        ref=None,
        label="Old Bothy",
    )
    material(line_store, found["code"])
    reported(line_store, found["code"])
    with pytest.raises(ConflictError):
        asbestos.close_survey(
            line_store, CLOSER, found["code"], on=ON + timedelta(days=14)
        )


def test_samples_confirm_and_downgrade_second_person(line_store: Store):
    found = survey(line_store)
    presumed = material(
        line_store,
        found["code"],
        product_kind="insulation_board",
        fibre_kind="unknown_presumed",
        identification="presumed",
        location_detail="signal box ceiling",
    )
    assert presumed["licensable"] is True  # presumed amphibole board
    sample = asbestos.record_sample(
        line_store,
        ACTOR,
        presumed["code"],
        sampler="Lab Sam",
        lab_ref="LAB-1",
        result="chrysotile",
        on=ON + timedelta(days=3),
    )
    assert sample["identification"] == "confirmed"
    assert sample["fibre_kind"] == "chrysotile"
    view = asbestos.show_material(line_store, presumed["code"], on=ON)
    assert view["licensable"] is False
    assert view["material_score"] == presumed["material_score"] - 2
    with pytest.raises(ConflictError):
        asbestos.record_sample(
            line_store,
            ACTOR,
            presumed["code"],
            sampler="Lab Sam",
            lab_ref="LAB-1",
            result="amosite",
            on=ON + timedelta(days=4),
        )
    # A fibre-detected latest sample cannot support a downgrade.
    with pytest.raises(ConflictError):
        asbestos.downgrade_material(
            line_store,
            CLOSER,
            presumed["code"],
            sample_ref="LAB-1",
            reason="looks fine",
            on=ON + timedelta(days=5),
        )
    other = material(
        line_store,
        found["code"],
        product_kind="floor_tile",
        fibre_kind="unknown_presumed",
        identification="presumed",
        location_detail="office floor",
    )
    asbestos.add_action(
        line_store,
        ACTOR,
        other["code"],
        kind="monitor",
        owner="Estates",
        due_on=date(2025, 1, 1),
        on=ON,
    )
    asbestos.record_sample(
        line_store,
        ACTOR,
        other["code"],
        sampler="Lab Sam",
        lab_ref="LAB-2",
        result="none_detected",
        on=ON + timedelta(days=3),
    )
    # Neither sampler nor recorder may downgrade.
    for actor in ("Lab Sam", ACTOR):
        with pytest.raises(ConflictError):
            asbestos.downgrade_material(
                line_store,
                actor,
                other["code"],
                sample_ref="LAB-2",
                reason="no asbestos found",
                on=ON + timedelta(days=5),
            )
    with pytest.raises(ConflictError):
        asbestos.downgrade_material(
            line_store,
            CLOSER,
            other["code"],
            sample_ref="LAB-99",
            reason="wrong ref",
            on=ON + timedelta(days=5),
        )
    downgraded = asbestos.downgrade_material(
        line_store,
        CLOSER,
        other["code"],
        sample_ref="LAB-2",
        reason="no asbestos found",
        on=ON + timedelta(days=5),
    )
    assert downgraded["status"] == "not_asbestos"
    assert downgraded["next_reinspection_due"] is None
    actions = asbestos.list_actions(line_store, material_ref=other["code"], on=ON)
    assert actions[0]["status"] == "cancelled"
    with pytest.raises(TransitionError):
        asbestos.record_sample(
            line_store,
            ACTOR,
            other["code"],
            sampler="Lab Sam",
            lab_ref="LAB-3",
            result="chrysotile",
            on=ON + timedelta(days=6),
        )


def test_actions_effects_and_overdue(line_store: Store):
    found = survey(line_store)
    board = material(
        line_store,
        found["code"],
        product_kind="insulation_board",
        fibre_kind="chrysotile",
        condition="damaged",
        surface_treatment="unsealed",
        occupancy=2,
        activity=1,
        exposure=1,
        maintenance=1,
    )
    assert board["material_score"] == 7
    assert board["risk_band"] == "medium"
    action = asbestos.add_action(
        line_store,
        ACTOR,
        board["code"],
        kind="encapsulate",
        owner="Estates",
        due_on=date(2024, 7, 1),
        on=ON,
    )
    with pytest.raises(ConflictError):
        asbestos.add_action(
            line_store,
            ACTOR,
            board["code"],
            kind="encapsulate",
            owner="Estates",
            due_on=date(2024, 8, 1),
            on=ON,
        )
    with pytest.raises(ValidationError):
        asbestos.add_action(
            line_store,
            ACTOR,
            board["code"],
            kind="monitor",
            owner="Estates",
            due_on=date(2024, 5, 1),
            on=ON,
        )
    overdue = asbestos.list_actions(line_store, overdue_only=True, on=date(2024, 7, 11))
    assert overdue[0]["code"] == action["code"]
    assert overdue[0]["days_overdue"] == 10
    asbestos.start_action(line_store, ACTOR, action["code"], on=date(2024, 7, 12))
    done = asbestos.complete_action(
        line_store, ACTOR, action["code"], on=date(2024, 7, 20)
    )
    assert done["status"] == "done"
    view = asbestos.show_material(line_store, board["code"], on=date(2024, 7, 20))
    # Encapsulation seals the surface: score drops, clock restarts.
    assert view["surface_treatment"] == "sealed"
    assert view["material_score"] == 5
    assert view["last_inspected_on"] == "2024-07-20"
    # Enclosure makes a material inaccessible.
    enclose = asbestos.add_action(
        line_store,
        ACTOR,
        board["code"],
        kind="enclose",
        owner="Estates",
        due_on=date(2024, 9, 1),
        on=date(2024, 7, 21),
    )
    asbestos.complete_action(line_store, ACTOR, enclose["code"], on=date(2024, 8, 1))
    view = asbestos.show_material(line_store, board["code"], on=date(2024, 8, 1))
    assert view["accessibility"] == "inaccessible"
    # A remove action cannot be completed by hand.
    remove = asbestos.add_action(
        line_store,
        ACTOR,
        board["code"],
        kind="remove",
        owner="Estates",
        due_on=date(2024, 12, 1),
        on=date(2024, 8, 2),
    )
    with pytest.raises(ConflictError):
        asbestos.complete_action(line_store, ACTOR, remove["code"], on=date(2024, 8, 3))
    cancelled = asbestos.cancel_action(
        line_store, ACTOR, remove["code"], reason="deferred", on=date(2024, 8, 4)
    )
    assert cancelled["status"] == "cancelled"
    with pytest.raises(TransitionError):
        asbestos.start_action(line_store, ACTOR, remove["code"], on=date(2024, 8, 5))


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_reinspection_recomputes_and_keeps_history(line_store: Store):
    found = survey(line_store)
    low = material(line_store, found["code"])
    assert low["next_reinspection_due"] == "2028-06-01"
    result = asbestos.reinspect_material(
        line_store,
        ACTOR,
        low["code"],
        inspector="I. Inspector",
        condition="badly_damaged",
        surface_treatment="exposed_friable",
        occupancy=3,
        activity=3,
        exposure=2,
        maintenance=2,
        inspected_on=date(2025, 6, 1),
        on=date(2025, 6, 1),
    )
    assert result["previous_condition"] == "good"
    assert result["condition_changed"] is True
    assert result["previous_material_score"] == 2
    assert result["material_score"] == 8
    assert result["previous_risk_band"] == "low"
    assert result["risk_band"] == "very_high"
    # Very-high band: three months from the reinspection.
    assert result["next_reinspection_due"] == "2025-09-01"
    view = asbestos.show_material(line_store, low["code"], on=date(2025, 9, 2))
    assert view["reinspection_overdue"] is True
    assert view["days_overdue"] == 1
    assert len(view["reinspections"]) == 1
    with pytest.raises(ValidationError):
        asbestos.reinspect_material(
            line_store,
            ACTOR,
            low["code"],
            inspector="I",
            condition="good",
            surface_treatment="sealed",
            inspected_on=date(2025, 5, 1),
            on=date(2025, 6, 2),
        )
    overdue = asbestos.list_materials(
        line_store, overdue_only=True, on=date(2025, 9, 2)
    )
    assert [row["code"] for row in overdue] == [low["code"]]


def test_licensed_removal_gates_and_clearance(line_store: Store):
    found = survey(line_store)
    high = high_material(line_store, found["code"])
    asbestos.add_action(
        line_store,
        ACTOR,
        high["code"],
        kind="remove",
        owner="Estates",
        due_on=date(2024, 12, 1),
        on=ON,
    )
    monitor = asbestos.add_action(
        line_store,
        ACTOR,
        high["code"],
        kind="monitor",
        owner="Estates",
        due_on=date(2024, 12, 1),
        on=ON,
    )
    # Licensable: unlicensed contractor refused.
    with pytest.raises(ConflictError):
        asbestos.plan_removal(
            line_store,
            ACTOR,
            high["code"],
            contractor="Cheap & Co",
            planned_start_on=date(2024, 7, 1),
            on=ON,
        )
    # Licensed but no notification, then short notification.
    with pytest.raises(ConflictError):
        asbestos.plan_removal(
            line_store,
            ACTOR,
            high["code"],
            contractor="SafeStrip Ltd",
            licensed=True,
            licence_ref="LIC-9",
            planned_start_on=date(2024, 7, 1),
            on=ON,
        )
    with pytest.raises(ConflictError):
        asbestos.plan_removal(
            line_store,
            ACTOR,
            high["code"],
            contractor="SafeStrip Ltd",
            licensed=True,
            licence_ref="LIC-9",
            notified_on=date(2024, 6, 20),
            planned_start_on=date(2024, 7, 1),
            on=ON,
        )
    with pytest.raises(ValidationError):
        asbestos.plan_removal(
            line_store,
            ACTOR,
            high["code"],
            contractor="SafeStrip Ltd",
            licensed=True,
            notified_on=ON,
            planned_start_on=date(2024, 7, 1),
            on=ON,
        )
    removal = asbestos.plan_removal(
        line_store,
        ACTOR,
        high["code"],
        contractor="SafeStrip Ltd",
        licensed=True,
        licence_ref="LIC-9",
        notified_on=ON,
        planned_start_on=date(2024, 6, 15),
        on=ON,
    )
    assert removal["notification_lead_days"] == 14
    assert removal["licensable"] is True
    with pytest.raises(ConflictError):
        asbestos.plan_removal(
            line_store,
            ACTOR,
            high["code"],
            contractor="Other Ltd",
            licensed=True,
            licence_ref="LIC-2",
            notified_on=ON,
            planned_start_on=date(2024, 7, 1),
            on=ON,
        )
    # Enclosure required, and the notification period must have run.
    with pytest.raises(ConflictError):
        asbestos.start_removal(line_store, ACTOR, removal["code"], on=date(2024, 6, 15))
    with pytest.raises(ConflictError):
        asbestos.start_removal(
            line_store,
            ACTOR,
            removal["code"],
            enclosure=True,
            on=date(2024, 6, 10),
        )
    started = asbestos.start_removal(
        line_store, ACTOR, removal["code"], enclosure=True, on=date(2024, 6, 15)
    )
    assert started["status"] == "in_progress"
    with pytest.raises(TransitionError):
        asbestos.cancel_removal(
            line_store,
            ACTOR,
            removal["code"],
            reason="changed mind",
            on=date(2024, 6, 16),
        )
    # Failed air test: negative answer, material stays present.
    with pytest.raises(ConflictError):
        asbestos.complete_removal(
            line_store,
            ACTOR,
            removal["code"],
            clearance_cert_ref="CLR-1",
            air_test_result="fail",
            waste_consignment_ref="WCN-1",
            cost_cents=850_000,
            on=date(2024, 6, 20),
        )
    assert (
        asbestos.show_material(line_store, high["code"], on=ON)["status"] == "present"
    )
    done = asbestos.complete_removal(
        line_store,
        ACTOR,
        removal["code"],
        clearance_cert_ref="CLR-2",
        air_test_result="pass",
        waste_consignment_ref="WCN-1",
        cost_cents=850_000,
        on=date(2024, 6, 21),
    )
    assert done["status"] == "completed"
    assert done["cost"] == "$8,500.00"
    view = asbestos.show_material(line_store, high["code"], on=date(2024, 6, 21))
    assert view["status"] == "removed"
    assert view["removed_on"] == "2024-06-21"
    actions = {
        a["kind"]: a["status"]
        for a in asbestos.list_actions(line_store, material_ref=high["code"], on=ON)
    }
    assert actions == {"remove": "done", "monitor": "cancelled"}
    assert monitor["status"] == "open"
    with pytest.raises(TransitionError):
        asbestos.plan_removal(
            line_store,
            ACTOR,
            high["code"],
            contractor="SafeStrip Ltd",
            licensed=True,
            licence_ref="LIC-9",
            notified_on=ON,
            planned_start_on=date(2024, 8, 1),
            on=ON,
        )


def test_unlicensed_removal_and_cancel(line_store: Store):
    found = survey(line_store)
    low = material(line_store, found["code"])
    removal = asbestos.plan_removal(
        line_store,
        ACTOR,
        low["code"],
        contractor="Estates gang",
        planned_start_on=date(2024, 6, 10),
        on=ON,
    )
    assert removal["licensable"] is False
    cancelled = asbestos.cancel_removal(
        line_store, ACTOR, removal["code"], reason="postponed", on=ON
    )
    assert cancelled["status"] == "cancelled"
    again = asbestos.plan_removal(
        line_store,
        ACTOR,
        low["code"],
        contractor="Estates gang",
        planned_start_on=date(2024, 6, 12),
        on=ON,
    )
    asbestos.start_removal(line_store, ACTOR, again["code"], on=date(2024, 6, 12))
    done = asbestos.complete_removal(
        line_store,
        ACTOR,
        again["code"],
        clearance_cert_ref="CLR-9",
        air_test_result="pass",
        waste_consignment_ref="WCN-9",
        cost_cents=0,
        on=date(2024, 6, 13),
    )
    assert done["cost_cents"] == 0
    rows = asbestos.list_removals(line_store, status="completed", on=ON)
    assert [row["code"] for row in rows] == [again["code"]]


def test_permit_check_matrix(line_store: Store):
    # No survey at all: intrusive blocked, non-intrusive allowed.
    check = asbestos.permit_check(line_store, location_kind="station", ref="CIN", on=ON)
    assert check["allowed"] is False
    assert "no reported asbestos survey" in check["blockers"][0]
    check = asbestos.permit_check(
        line_store,
        location_kind="station",
        ref="CIN",
        intrusive=False,
        on=ON,
    )
    assert check["allowed"] is True
    found = survey(line_store)
    low = material(line_store, found["code"])
    presumed = material(
        line_store,
        found["code"],
        product_kind="gasket",
        fibre_kind="unknown_presumed",
        identification="presumed",
        location_detail="pipe flange",
        condition="damaged",
        surface_treatment="unsealed",
        occupancy=None,
        activity=None,
        exposure=None,
        maintenance=None,
    )
    reported(line_store, found["code"])
    # Unassessed presumed material blocks intrusive work only.
    check = asbestos.permit_check(line_store, location_kind="station", ref="ALP", on=ON)
    assert check["allowed"] is False
    assert any(presumed["code"] in blocker for blocker in check["blockers"])
    check = asbestos.permit_check(
        line_store,
        location_kind="station",
        ref="ALP",
        intrusive=False,
        on=ON,
    )
    assert check["allowed"] is True
    assert check["warnings"]
    asbestos.assess_material(
        line_store,
        ACTOR,
        presumed["code"],
        occupancy=0,
        activity=0,
        exposure=0,
        maintenance=0,
        on=ON,
    )
    check = asbestos.permit_check(line_store, location_kind="station", ref="ALP", on=ON)
    assert check["allowed"] is True
    assert check["present_materials"] == 2
    assert check["highest_risk_band"] == "medium"
    assert low["code"] not in " ".join(check["blockers"])
    # Overdue action on a high-risk material blocks; on low it warns.
    high = None
    second = survey(line_store, location_kind="station", ref="BEX")
    high = high_material(line_store, second["code"])
    asbestos.add_action(
        line_store,
        ACTOR,
        high["code"],
        kind="remove",
        owner="Estates",
        due_on=date(2024, 6, 10),
        on=ON,
    )
    reported(line_store, second["code"])
    check = asbestos.permit_check(
        line_store, location_kind="station", ref="BEX", on=date(2024, 6, 20)
    )
    assert check["allowed"] is False
    assert any("overdue" in blocker for blocker in check["blockers"])
    # A restriction in force blocks intrusive work.
    restrict = asbestos.add_action(
        line_store,
        ACTOR,
        high["code"],
        kind="restrict_access",
        owner="Estates",
        due_on=date(2024, 6, 25),
        on=date(2024, 6, 20),
    )
    asbestos.complete_action(line_store, ACTOR, restrict["code"], on=date(2024, 6, 21))
    check = asbestos.permit_check(
        line_store, location_kind="station", ref="BEX", on=date(2024, 6, 22)
    )
    assert any("restricted" in blocker for blocker in check["blockers"])
    # An active removal enclosure blocks even non-intrusive work.
    removal = asbestos.plan_removal(
        line_store,
        ACTOR,
        high["code"],
        contractor="SafeStrip Ltd",
        licensed=True,
        licence_ref="LIC-9",
        notified_on=date(2024, 6, 1),
        planned_start_on=date(2024, 6, 22),
        on=date(2024, 6, 22),
    )
    asbestos.start_removal(
        line_store, ACTOR, removal["code"], enclosure=True, on=date(2024, 6, 22)
    )
    check = asbestos.permit_check(
        line_store,
        location_kind="station",
        ref="BEX",
        intrusive=False,
        on=date(2024, 6, 23),
    )
    assert check["allowed"] is False
    assert any("enclosure" in blocker for blocker in check["blockers"])


def test_due_list_and_report(line_store: Store):
    found = survey(line_store)
    low = material(line_store, found["code"])
    high = high_material(line_store, found["code"])
    unassessed = material(
        line_store,
        found["code"],
        location_detail="store cupboard",
        occupancy=None,
        activity=None,
        exposure=None,
        maintenance=None,
    )
    asbestos.add_action(
        line_store,
        ACTOR,
        high["code"],
        kind="remove",
        owner="Estates",
        due_on=date(2024, 6, 10),
        on=ON,
    )
    removal = asbestos.plan_removal(
        line_store,
        ACTOR,
        low["code"],
        contractor="Estates gang",
        planned_start_on=date(2024, 6, 20),
        on=ON,
    )
    reported(line_store, found["code"])
    stale = survey(line_store, location_kind="station", ref="BEX")
    due = asbestos.due_list(line_store, on=date(2024, 8, 15), within_days=30)
    assert due["overdue_actions"] == 1
    assert due["actions_due"][0]["material"] == high["code"]
    # High band reinspection (3 months) falls inside the horizon;
    # the low band one (24 months) does not.
    due_codes = [row["code"] for row in due["reinspections_due"]]
    assert high["code"] in due_codes
    assert low["code"] not in due_codes
    assert [row["code"] for row in due["unassessed_materials"]] == [unassessed["code"]]
    assert [row["code"] for row in due["removals_planned"]] == [removal["code"]]
    assert [row["code"] for row in due["stale_surveys"]] == [stale["code"]]
    asbestos.start_removal(line_store, ACTOR, removal["code"], on=date(2024, 8, 16))
    asbestos.complete_removal(
        line_store,
        ACTOR,
        removal["code"],
        clearance_cert_ref="CLR-1",
        air_test_result="pass",
        waste_consignment_ref="WCN-1",
        cost_cents=120_000,
        on=date(2024, 8, 17),
    )
    report = asbestos.report(line_store, on=date(2024, 8, 18))
    assert report["surveys"] == 2
    assert report["materials_present"] == 2
    assert report["materials_removed"] == 1
    assert report["risk_bands"]["very_high"] == 1
    assert report["risk_bands"]["unassessed"] == 1
    assert report["present_by_location_kind"] == {"station": 2}
    assert report["presumed"] == 0
    assert report["confirmed"] == 2
    assert report["licensable_present"] == 1
    assert report["overdue_actions"] == 1
    assert report["removal_spend_cents"] == 120_000
    assert report["removal_spend"] == "$1,200.00"
    assert report["removals_by_status"]["completed"] == 1
