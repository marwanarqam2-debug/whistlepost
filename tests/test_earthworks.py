from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, earthworks
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def setup_people(store: Store) -> None:
    for code, name in (("PW01", "Pat Way"), ("SE01", "Sue Examiner")):
        crew.add_person(store, ACTOR, code=code, name=name)
    crew.grant_competency(
        store,
        ACTOR,
        "SE01",
        role="structures_examiner",
        assessed_on=date(2023, 1, 1),
        expires_on=date(2028, 1, 1),
    )


def add_slopes(store: Store) -> None:
    earthworks.add_slope(
        store,
        ACTOR,
        code="S1-EMB",
        name="Alport embankment",
        kind="embankment",
        section_ref="S1",
        from_m=500,
        to_m=1800,
        side="up",
        height_cm=650,
        angle_deg=33,
        material="clay",
        registered_on=date(2024, 1, 1),
    )
    earthworks.add_slope(
        store,
        ACTOR,
        code="S1-CUT",
        name="Bexhill cutting",
        kind="cutting",
        section_ref="S1",
        from_m=4200,
        to_m=5100,
        side="down",
        height_cm=1200,
        angle_deg=42,
        material="sand",
        drainage="poor",
        registered_on=date(2024, 1, 1),
    )
    earthworks.add_slope(
        store,
        ACTOR,
        code="S2-ROCK",
        name="Cinderford rock face",
        kind="rock_face",
        section_ref="S2",
        from_m=8000,
        to_m=8600,
        side="up",
        height_cm=900,
        angle_deg=70,
        material="rock",
        registered_on=date(2024, 1, 1),
    )


def test_registration_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_slopes(line_store)
    view = earthworks.show_slope(line_store, "S1-EMB", on=ON)
    assert view["length_m"] == 1300
    assert view["inspection_interval_days"] == 365
    assert view["sound"] is False  # never inspected
    # Tall and badly drained ground is on the half-yearly clock.
    assert (
        earthworks.show_slope(line_store, "S1-CUT", on=ON)["inspection_interval_days"]
        == 182
    )
    with pytest.raises(ConflictError, match="already"):
        earthworks.add_slope(
            line_store,
            ACTOR,
            code="S1-NEW",
            name="Overlap",
            kind="embankment",
            section_ref="S1",
            from_m=1000,
            to_m=2000,
            side="up",
            height_cm=400,
            angle_deg=30,
            material="ash",
        )
    # The opposite side of the same stretch is different ground.
    earthworks.add_slope(
        line_store,
        ACTOR,
        code="S1-DN",
        name="Down side bank",
        kind="embankment",
        section_ref="S1",
        from_m=500,
        to_m=1800,
        side="down",
        height_cm=400,
        angle_deg=30,
        material="ash",
        registered_on=date(2024, 1, 1),
    )
    with pytest.raises(ConflictError, match="not on section"):
        earthworks.add_slope(
            line_store,
            ACTOR,
            code="S1-FAR",
            name="Too far",
            kind="cutting",
            section_ref="S1",
            from_m=6000,
            to_m=7000,
            side="up",
            height_cm=400,
            angle_deg=30,
            material="chalk",
        )
    with pytest.raises(ValidationError, match="45 degrees or steeper"):
        earthworks.add_slope(
            line_store,
            ACTOR,
            code="S2-R2",
            name="Gentle rock",
            kind="rock_face",
            section_ref="S2",
            from_m=9000,
            to_m=9500,
            side="up",
            height_cm=400,
            angle_deg=30,
            material="rock",
        )
    with pytest.raises(ValidationError, match="is a wall"):
        earthworks.add_slope(
            line_store,
            ACTOR,
            code="S2-E2",
            name="Steep bank",
            kind="embankment",
            section_ref="S2",
            from_m=9000,
            to_m=9500,
            side="up",
            height_cm=400,
            angle_deg=60,
            material="clay",
        )
    with pytest.raises(ValidationError, match="made of rock"):
        earthworks.add_slope(
            line_store,
            ACTOR,
            code="S2-R3",
            name="Clay face",
            kind="rock_face",
            section_ref="S2",
            from_m=9000,
            to_m=9500,
            side="up",
            height_cm=400,
            angle_deg=60,
            material="clay",
        )


def test_inspection_verdicts_and_defect_on_failure(line_store: Store) -> None:
    setup_people(line_store)
    add_slopes(line_store)
    passed = earthworks.record_inspection(
        line_store,
        ACTOR,
        "S1-EMB",
        inspector_ref="PW01",
        movement_mm=2,
        on=date(2024, 3, 1),
    )
    assert passed["inspection"]["verdict"] == "pass"
    assert passed["sound"] is True
    advisory = earthworks.record_inspection(
        line_store,
        ACTOR,
        "S1-CUT",
        inspector_ref="PW01",
        movement_mm=12,
        waterlogged=True,
        burrows=7,
        on=date(2024, 3, 2),
    )
    assert advisory["inspection"]["verdict"] == "advisory"
    assert advisory["open_defects"] == []
    # A principal inspection is an examiner's work.
    with pytest.raises(ConflictError, match="structures_examiner"):
        earthworks.record_inspection(
            line_store,
            ACTOR,
            "S1-CUT",
            inspector_ref="PW01",
            kind="principal",
            on=date(2024, 3, 3),
        )
    failed = earthworks.record_inspection(
        line_store,
        ACTOR,
        "S1-CUT",
        inspector_ref="SE01",
        kind="principal",
        movement_mm=260,
        cracking=True,
        on=date(2024, 3, 4),
        note="Crest crack opened after rain",
    )
    assert failed["inspection"]["verdict"] == "fail"
    assert failed["status"] == "monitored"
    assert failed["closes_section"] is True
    defect = failed["open_defects"][0]
    assert defect["severity"] == "critical"
    assert defect["due_on"] == "2024-03-06"
    risk = earthworks.section_risk(line_store, "S1", on=ON)
    assert risk["closed"] is True
    assert risk["restricted_by"][0]["slope"] == "S1-CUT"


def test_defects_works_and_reinspection(line_store: Store) -> None:
    setup_people(line_store)
    add_slopes(line_store)
    earthworks.record_inspection(
        line_store,
        ACTOR,
        "S2-ROCK",
        inspector_ref="PW01",
        on=date(2024, 2, 1),
    )
    view = earthworks.report_defect(
        line_store,
        ACTOR,
        "S2-ROCK",
        kind="rockfall",
        severity="major",
        description="Blocks on the cess",
        reported_by_ref="PW01",
        on=date(2024, 5, 1),
    )
    assert view["speed_cap_kmh"] == 15
    assert view["open_defects"][0]["due_on"] == "2024-05-31"
    defect_code = view["defect"]["code"]
    with pytest.raises(ValidationError, match="exactly one"):
        earthworks.plan_work(
            line_store,
            ACTOR,
            defect_code,
            kind="netting",
            description="Net the face",
            planned_on=date(2024, 5, 10),
            lead_ref="PW01",
            contractor="RockCo",
        )
    planned = earthworks.plan_work(
        line_store,
        ACTOR,
        defect_code,
        kind="netting",
        description="Net the face",
        planned_on=date(2024, 6, 15),
        contractor="RockCo",
    )
    assert planned["work"]["planned_late"] is True
    work_code = planned["work"]["code"]
    done = earthworks.complete_work(
        line_store,
        ACTOR,
        work_code,
        completed_by_ref="PW01",
        cost_cents=480_000,
        outcome_note="Netting pinned and tensioned",
        on=date(2024, 6, 16),
    )
    assert done["open_defects"] == []
    assert done["owes_reinspection"] is True
    due = earthworks.due_list(line_store, on=ON)
    assert due["owes_reinspection"] == ["S2-ROCK"]
    assert "S1-EMB" in due["never_inspected"]
    again = earthworks.record_inspection(
        line_store,
        ACTOR,
        "S2-ROCK",
        inspector_ref="SE01",
        kind="principal",
        on=date(2024, 6, 20),
    )
    assert again["owes_reinspection"] is False
    report = earthworks.report(line_store, on=date(2024, 6, 21))
    assert report["slopes"] == 3
    assert report["works_cost_cents"] == 480_000
    assert report["by_kind"]["rock_face"] == 1


def test_status_and_kind_fit_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_slopes(line_store)
    with pytest.raises(ConflictError, match="rock face"):
        earthworks.report_defect(
            line_store,
            ACTOR,
            "S1-EMB",
            kind="rockfall",
            severity="minor",
            description="Stones",
            reported_by_ref="PW01",
            on=ON,
        )
    with pytest.raises(ConflictError, match="burrow"):
        earthworks.report_defect(
            line_store,
            ACTOR,
            "S2-ROCK",
            kind="burrow",
            severity="minor",
            description="Holes",
            reported_by_ref="PW01",
            on=ON,
        )
    view = earthworks.report_defect(
        line_store,
        ACTOR,
        "S1-EMB",
        kind="burrow",
        severity="minor",
        description="Rabbit warren in the toe",
        reported_by_ref="PW01",
        on=ON,
    )
    with pytest.raises(ConflictError, match="open defect"):
        earthworks.set_status(
            line_store, ACTOR, "S1-EMB", "closed", reason="Done", on=ON
        )
    planned = earthworks.plan_work(
        line_store,
        ACTOR,
        view["defect"]["code"],
        kind="burrow_fill",
        description="Fill and mesh",
        planned_on=date(2024, 7, 1),
        lead_ref="PW01",
    )
    cancelled = earthworks.cancel_work(
        line_store,
        ACTOR,
        planned["work"]["code"],
        reason="Mesh on order",
        on=date(2024, 7, 2),
    )
    assert cancelled["work"]["status"] == "cancelled"
    assert cancelled["open_defects"]  # cancelling work leaves the defect
    monitored = earthworks.set_status(
        line_store, ACTOR, "S1-EMB", "monitored", reason="Watch it", on=ON
    )
    assert monitored["inspection_interval_days"] == 182
    with pytest.raises(ConflictError, match="passed"):
        earthworks.set_status(line_store, ACTOR, "S1-EMB", "active", on=ON)
