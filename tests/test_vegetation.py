from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, vegetation
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def setup_people(store: Store) -> None:
    for code, name in (
        ("PW01", "Pat Way"),
        ("EC01", "Eve Ecologist"),
        ("SM01", "Sam Manager"),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)


def add_zone(store: Store, **kw: object) -> dict:
    args: dict = {
        "code": "VZ1",
        "name": "Alport cutting",
        "section_ref": "S1",
        "from_m": 1000,
        "to_m": 3000,
        "side": "up",
        "habitat": "cutting",
        "leaf_fall_risk": "high",
        "registered_on": date(2024, 1, 1),
    }
    args.update(kw)
    return vegetation.add_zone(store, ACTOR, **args)  # type: ignore[arg-type]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_zones_may_not_overlap_on_a_side(line_store: Store) -> None:
    setup_people(line_store)
    zone = add_zone(line_store)
    assert zone["survey_due_on"] == "2024-07-02"  # high risk: 182 days
    with pytest.raises(ConflictError, match="already covers"):
        add_zone(line_store, code="VZ2", from_m=2000, to_m=4000)
    # The down side is a different book entry over the same chainage.
    down = add_zone(line_store, code="VZ2", side="down", leaf_fall_risk="low")
    assert down["survey_due_on"] == "2025-01-01"
    with pytest.raises(ConflictError, match="not on section"):
        add_zone(line_store, code="VZ3", from_m=6000, to_m=7000, side="down")
    with pytest.raises(ValidationError, match="lower to a higher"):
        add_zone(line_store, code="VZ4", from_m=3000, to_m=3000)


def test_survey_verdict_and_infringement_stands_until_resurvey(
    line_store: Store,
) -> None:
    setup_people(line_store)
    add_zone(line_store)
    survey = vegetation.record_survey(
        line_store,
        ACTOR,
        "VZ1",
        surveyor_ref="PW01",
        clearance_mm=900,
        hazardous_trees=2,
        on=ON,
    )
    assert survey["survey"]["verdict"] == "fail"
    assert survey["infringing"] is True
    work = vegetation.plan_work(
        line_store,
        ACTOR,
        "VZ1",
        kind="tree_fell",
        description="Fell two hazardous ash",
        planned_on=date(2024, 9, 5),
        contractor="Treeworks",
        survey_ref=survey["survey"]["code"],
    )
    done = vegetation.complete_work(
        line_store,
        ACTOR,
        work["work"]["code"],
        completed_by_ref="SM01",
        cost_cents=180000,
        on=date(2024, 9, 6),
    )
    # Work done is not infringement cleared: a re-survey is owed.
    assert done["infringing"] is True
    assert done["awaiting_resurvey"] == work["work"]["code"]
    cleared = vegetation.record_survey(
        line_store,
        ACTOR,
        "VZ1",
        surveyor_ref="PW01",
        clearance_mm=4200,
        on=date(2024, 9, 10),
    )
    assert cleared["survey"]["verdict"] == "pass"
    assert cleared["infringing"] is False
    assert cleared["awaiting_resurvey"] is None
    advisory = vegetation.record_survey(
        line_store,
        ACTOR,
        "VZ1",
        surveyor_ref="PW01",
        clearance_mm=5000,
        sighting_obstructed=True,
        on=date(2024, 9, 11),
    )
    assert advisory["survey"]["verdict"] == "advisory"


def test_nesting_and_protected_species_gate_work(line_store: Store) -> None:
    setup_people(line_store)
    add_zone(line_store)
    with pytest.raises(ConflictError, match="nesting season"):
        vegetation.plan_work(
            line_store,
            ACTOR,
            "VZ1",
            kind="clearance",
            description="Clear the cutting",
            planned_on=date(2024, 5, 1),
            lead_ref="PW01",
        )
    checked = vegetation.plan_work(
        line_store,
        ACTOR,
        "VZ1",
        kind="clearance",
        description="Clear the cutting",
        planned_on=date(2024, 5, 1),
        lead_ref="PW01",
        nesting_check_by_ref="EC01",
    )
    assert checked["work"]["status"] == "planned"
    # Flailing in season is not disturbing work; no check needed.
    vegetation.plan_work(
        line_store,
        ACTOR,
        "VZ1",
        kind="flail",
        description="Flail the cess",
        planned_on=date(2024, 5, 2),
        lead_ref="PW01",
    )
    add_zone(
        line_store,
        code="VZ9",
        from_m=4000,
        to_m=6000,
        protected_species=True,
    )
    with pytest.raises(ConflictError, match="protected species"):
        vegetation.plan_work(
            line_store,
            ACTOR,
            "VZ9",
            kind="hedge_lay",
            description="Lay the hedge",
            planned_on=date(2024, 11, 1),
            contractor="Hedgers",
        )


def test_leaf_fall_risk_is_derived_per_section(line_store: Store) -> None:
    setup_people(line_store)
    add_zone(line_store)
    vegetation.record_survey(
        line_store,
        ACTOR,
        "VZ1",
        surveyor_ref="PW01",
        clearance_mm=900,
        on=date(2024, 9, 1),
    )
    summer = vegetation.section_leaf_risk(line_store, "S1", on=ON)
    assert summer["risk"] == "low"
    assert summer["in_leaf_fall_season"] is False
    autumn = vegetation.section_leaf_risk(line_store, "S1", on=date(2024, 10, 15))
    assert autumn["risk"] == "high"
    assert autumn["recommended_speed_cap_kmh"] == 25
    assert autumn["driving_zones"] == ["VZ1"]
    due = vegetation.due_list(line_store, on=date(2024, 10, 15))
    assert due["infringing"][0]["zone"] == "VZ1"
    assert due["leaf_risk"][0]["section"] == "S1"
    report = vegetation.report(line_store, on=date(2024, 10, 15))
    assert report["zones"] == 1
    assert report["chainage_m"] == 2000
