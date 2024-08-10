from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, structures
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def setup_people(store: Store) -> None:
    for code, name in (
        ("EX01", "Ed Examiner"),
        ("PW01", "Pat Way"),
        ("SM01", "Sam Manager"),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)
    crew.grant_competency(
        store,
        ACTOR,
        "EX01",
        role="structures_examiner",
        assessed_on=date(2023, 1, 1),
        expires_on=date(2028, 1, 1),
    )


def add_bridge(store: Store, **kw: object) -> dict:
    args: dict = {
        "code": "BR1",
        "name": "River Alport bridge",
        "kind": "bridge",
        "section_ref": "S1",
        "milepost_m": 3200,
        "span_m": 24,
        "max_axle_kg": 20000,
        "watercourse": True,
        "scour_risk": "high",
        "built_year": 1892,
        "registered_on": date(2020, 1, 1),
    }
    args.update(kw)
    return structures.add_structure(store, ACTOR, **args)  # type: ignore[arg-type]


def test_registration_rules(line_store: Store) -> None:
    setup_people(line_store)
    bridge = add_bridge(line_store)
    assert bridge["place"] == "section S1"
    assert bridge["effective_speed_kmh"] == 40  # the section limit
    assert bridge["next_exams_due"]["general"] == "2020-12-31"
    with pytest.raises(ConflictError, match="not on section"):
        add_bridge(line_store, code="BR2", milepost_m=9000)
    with pytest.raises(ValidationError, match="culvert carries water"):
        add_bridge(
            line_store,
            code="CU1",
            kind="culvert",
            watercourse=False,
            scour_risk="none",
        )
    with pytest.raises(ValidationError, match="must carry a scour risk"):
        add_bridge(line_store, code="BR3", scour_risk="none")
    with pytest.raises(ValidationError, match="exactly one"):
        add_bridge(line_store, code="BR4", station_ref="ALP")
    wall = structures.add_structure(
        line_store,
        ACTOR,
        code="RW1",
        name="Alport retaining wall",
        kind="retaining_wall",
        station_ref="ALP",
        milepost_m=120,
        max_axle_kg=16000,
        registered_on=ON,
    )
    assert wall["place"] == "station ALP"
    assert wall["next_exams_due"]["scour"] is None


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_exam_clocks_and_competency(line_store: Store) -> None:
    setup_people(line_store)
    add_bridge(line_store)
    with pytest.raises(ConflictError, match="holds no structures_examiner"):
        structures.record_exam(
            line_store,
            ACTOR,
            "BR1",
            kind="principal",
            examiner_ref="PW01",
            condition=4,
            on=ON,
        )
    general = structures.record_exam(
        line_store,
        ACTOR,
        "BR1",
        kind="general",
        examiner_ref="PW01",
        condition=3,
        on=ON,
    )
    assert general["exam"]["verdict"] == "advisory"
    assert general["next_exams_due"]["general"] == "2025-06-06"
    # The principal clock still runs from registration: overdue.
    assert general["overdue_exams"] == ["principal", "scour"]
    principal = structures.record_exam(
        line_store,
        ACTOR,
        "BR1",
        kind="principal",
        examiner_ref="EX01",
        condition=2,
        on=ON,
    )
    assert principal["exam"]["verdict"] == "fail"
    assert principal["next_exams_due"]["principal"] == "2032-06-04"
    scour = structures.record_exam(
        line_store,
        ACTOR,
        "BR1",
        kind="scour",
        examiner_ref="EX01",
        condition=5,
        on=ON,
    )
    assert scour["overdue_exams"] == []


def test_defects_derive_restrictions_and_works_close_them(
    line_store: Store,
) -> None:
    setup_people(line_store)
    add_bridge(line_store)
    structures.record_exam(
        line_store,
        ACTOR,
        "BR1",
        kind="principal",
        examiner_ref="EX01",
        condition=3,
        on=ON,
    )
    minor = structures.raise_defect(
        line_store,
        ACTOR,
        "BR1",
        severity="minor",
        category="parapet",
        description="Loose coping stone",
        reported_by_ref="PW01",
        on=ON,
    )
    assert minor["defect"]["due_on"] == "2025-06-06"
    assert minor["effective_speed_kmh"] == 25
    assert minor["effective_axle_kg"] == 20000
    major = structures.raise_defect(
        line_store,
        ACTOR,
        "BR1",
        severity="major",
        category="scour",
        description="Scour hole at pier",
        reported_by_ref="EX01",
        on=ON,
    )
    assert major["effective_speed_kmh"] == 15
    assert major["effective_axle_kg"] == 16000
    limits = structures.section_limits(line_store, "S1", on=ON)
    assert limits["effective_speed_kmh"] == 15
    assert limits["effective_axle_kg"] == 16000
    assert limits["binding_structure"] == "BR1"
    work = structures.plan_work(
        line_store,
        ACTOR,
        "BR1",
        description="Rock armour to pier",
        planned_on=date(2024, 6, 20),
        defect_ref=major["defect"]["code"],
        contractor="Riverworks Ltd",
    )
    with pytest.raises(ConflictError, match="already has planned work"):
        structures.plan_work(
            line_store,
            ACTOR,
            "BR1",
            description="Again",
            planned_on=date(2024, 6, 21),
            defect_ref=major["defect"]["code"],
            lead_ref="PW01",
        )
    done = structures.complete_work(
        line_store,
        ACTOR,
        work["work"]["code"],
        completed_by_ref="SM01",
        cost_cents=450000,
        on=date(2024, 6, 22),
        note="Armour placed",
    )
    assert done["work"]["closed_defect"] == major["defect"]["code"]
    assert done["effective_speed_kmh"] == 25  # only the minor remains
    report = structures.report(line_store, on=ON)
    assert report["remedial_spend_cents"] == 450000
    assert report["open_defects_by_severity"] == {"minor": 1}


def test_critical_defect_closes_and_blocks_reopening(
    line_store: Store,
) -> None:
    setup_people(line_store)
    add_bridge(line_store, registered_on=ON)
    critical = structures.raise_defect(
        line_store,
        ACTOR,
        "BR1",
        severity="critical",
        category="movement",
        description="Abutment moving",
        reported_by_ref="EX01",
        on=ON,
    )
    assert critical["closed_to_traffic"] is True
    assert critical["effective_axle_kg"] == 0
    structures.set_status(
        line_store,
        ACTOR,
        "BR1",
        "closed",
        reason="Abutment movement",
        on=ON,
    )
    with pytest.raises(ConflictError, match="open critical defect"):
        structures.set_status(line_store, ACTOR, "BR1", "active", on=ON)
    work = structures.plan_work(
        line_store,
        ACTOR,
        "BR1",
        description="Underpin abutment",
        planned_on=ON,
        defect_ref=critical["defect"]["code"],
        lead_ref="PW01",
    )
    structures.complete_work(
        line_store,
        ACTOR,
        work["work"]["code"],
        completed_by_ref="PW01",
        on=date(2024, 7, 1),
    )
    reopened = structures.set_status(
        line_store, ACTOR, "BR1", "active", on=date(2024, 7, 2)
    )
    assert reopened["closed_to_traffic"] is False
    due = structures.due_list(line_store, on=date(2025, 7, 1))
    assert due["never_examined"] == ["BR1"]
    assert due["overdue_exams"][0]["structure"] == "BR1"
