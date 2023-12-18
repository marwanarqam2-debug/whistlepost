from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, fencing
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_people(store: Store) -> None:
    crew.add_person(store, ACTOR, code="PW01", name="Pat Way")


def add_runs(store: Store) -> None:
    fencing.add_run(
        store,
        ACTOR,
        code="S1-UP",
        name="Meadow boundary",
        kind="stock_fence",
        section_ref="S1",
        from_m=0,
        to_m=3200,
        side="up",
        has_gate=True,
        livestock_adjacent=True,
        registered_on=date(2026, 1, 1),
    )
    fencing.add_run(
        store,
        ACTOR,
        code="S1-DN",
        name="Footpath boundary",
        kind="post_and_wire",
        section_ref="S1",
        from_m=0,
        to_m=6400,
        side="down",
        public_footpath=True,
        registered_on=date(2026, 1, 1),
    )
    fencing.add_run(
        store,
        ACTOR,
        code="ALP-HEDGE",
        name="Station hedge",
        kind="hedge",
        station_ref="ALP",
        length_m=180,
        registered_on=date(2026, 1, 1),
    )


def test_registration_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_runs(line_store)
    view = fencing.show_run(line_store, "S1-UP", on=ON)
    assert view["length_m"] == 3200
    assert view["inspection_interval_days"] == 90
    assert view["secure"] is False  # never inspected
    assert (
        fencing.show_run(line_store, "ALP-HEDGE", on=ON)["inspection_interval_days"]
        == 365
    )
    with pytest.raises(ConflictError, match="already"):
        fencing.add_run(
            line_store,
            ACTOR,
            code="S1-X",
            name="Overlap",
            kind="wall",
            section_ref="S1",
            from_m=3000,
            to_m=4000,
            side="up",
        )
    with pytest.raises(ValidationError, match="stock fence"):
        fencing.add_run(
            line_store,
            ACTOR,
            code="S2-UP",
            name="Pointless stock fence",
            kind="stock_fence",
            section_ref="S2",
            from_m=6400,
            to_m=9000,
            side="up",
        )
    with pytest.raises(ValidationError, match="exactly one"):
        fencing.add_run(
            line_store,
            ACTOR,
            code="XX",
            name="Nowhere",
            kind="wall",
            section_ref="S1",
            station_ref="ALP",
            from_m=0,
            to_m=10,
            side="up",
            length_m=10,
        )


def test_inspection_verdict_depends_on_what_is_beyond(
    line_store: Store,
) -> None:
    setup_people(line_store)
    add_runs(line_store)
    # One gap beside an empty footpath side: advisory, no breach.
    advisory = fencing.record_inspection(
        line_store,
        ACTOR,
        "S1-DN",
        inspector_ref="PW01",
        gaps=1,
        on=date(2026, 3, 1),
    )
    assert advisory["inspection"]["verdict"] == "advisory"
    assert advisory["open_breaches"] == []
    # The same single gap beside livestock fails and raises a breach.
    failed = fencing.record_inspection(
        line_store,
        ACTOR,
        "S1-UP",
        inspector_ref="PW01",
        gaps=1,
        on=date(2026, 3, 1),
        note="Gap by the field gate",
    )
    assert failed["inspection"]["verdict"] == "fail"
    breach = failed["open_breaches"][0]
    assert breach["severity"] == "critical"
    assert breach["due_on"] == "2026-03-02"
    integrity = fencing.section_integrity(line_store, "S1", on=ON)
    assert integrity["secure"] is False
    assert integrity["boundary_length_m"] == 9600


def test_breach_two_stage_repair(line_store: Store) -> None:
    setup_people(line_store)
    add_runs(line_store)
    fencing.record_inspection(
        line_store, ACTOR, "S1-UP", inspector_ref="PW01", on=date(2026, 5, 1)
    )
    view = fencing.report_breach(
        line_store,
        ACTOR,
        "S1-UP",
        kind="livestock_escape",
        severity="critical",
        description="Sheep on the line at 1.2km",
        reported_by_ref="PW01",
        on=date(2026, 5, 20),
    )
    code = view["breach"]["code"]
    assert view["secure"] is False
    temporary = fencing.temporary_repair(
        line_store,
        ACTOR,
        code,
        repaired_by_ref="PW01",
        note="Hurdles wired across the gap",
        on=date(2026, 5, 20),
    )
    # A temporary fix is not a closed breach.
    assert temporary["open_breaches"][0]["status"] == "temporarily_repaired"
    assert temporary["secure"] is False
    due = fencing.due_list(line_store, on=ON)
    assert due["awaiting_permanent_repair"][0]["code"] == code
    repaired = fencing.permanent_repair(
        line_store,
        ACTOR,
        code,
        repaired_by_ref="PW01",
        cost_cents=36_000,
        note="New posts and stock netting",
        on=date(2026, 6, 2),
    )
    assert repaired["open_breaches"] == []
    assert repaired["breach"]["days_open"] == 13
    assert repaired["secure"] is True
    with pytest.raises(ConflictError, match="no livestock"):
        fencing.report_breach(
            line_store,
            ACTOR,
            "S1-DN",
            kind="livestock_escape",
            severity="major",
            description="Sheep",
            reported_by_ref="PW01",
            on=ON,
        )
    with pytest.raises(ConflictError, match="no gate"):
        fencing.report_breach(
            line_store,
            ACTOR,
            "S1-DN",
            kind="gate_open",
            severity="minor",
            description="Gate",
            reported_by_ref="PW01",
            on=ON,
        )


def test_renewal_by_the_metre(line_store: Store) -> None:
    setup_people(line_store)
    add_runs(line_store)
    with pytest.raises(ConflictError, match="cannot be renewed"):
        fencing.plan_renewal(
            line_store,
            ACTOR,
            "ALP-HEDGE",
            kind="hedge_laying",
            metres=200,
            description="Too much hedge",
            planned_on=date(2026, 11, 1),
            lead_ref="PW01",
        )
    with pytest.raises(ConflictError, match="not a hedge"):
        fencing.plan_renewal(
            line_store,
            ACTOR,
            "S1-UP",
            kind="hedge_laying",
            metres=100,
            description="Lay the wire",
            planned_on=date(2026, 11, 1),
            lead_ref="PW01",
        )
    planned = fencing.plan_renewal(
        line_store,
        ACTOR,
        "S1-UP",
        kind="renewal",
        metres=800,
        description="Renew the meadow length",
        planned_on=date(2026, 7, 1),
        contractor="FenceCo",
    )
    done = fencing.complete_renewal(
        line_store,
        ACTOR,
        planned["renewal"]["code"],
        completed_by_ref="PW01",
        cost_cents=960_000,
        outcome_note="800m stock fence renewed",
        on=date(2026, 7, 20),
    )
    assert done["renewal"]["cost_per_metre_cents"] == 1200
    assert done["last_renewed_on"] == "2026-07-20"
    report = fencing.report(line_store, on=date(2026, 7, 21))
    assert report["runs"] == 3
    assert report["cost_per_metre_cents"] == 1200
    assert report["livestock_runs"] == ["S1-UP"]
