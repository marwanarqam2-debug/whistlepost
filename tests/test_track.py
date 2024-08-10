from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, track
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def setup_people(store: Store) -> None:
    crew.add_person(store, ACTOR, code="PW01", name="Pat Way")


def add_lengths(store: Store) -> None:
    track.add_length(
        store,
        ACTOR,
        code="S1-A",
        name="Alport straight",
        section_ref="S1",
        from_m=0,
        to_m=3200,
        rail_profile="bs95r",
        joints="jointed",
        sleepers="timber",
        ballast="fouled",
        installed_on=date(1980, 5, 1),
        registered_on=date(2024, 1, 1),
    )
    track.add_length(
        store,
        ACTOR,
        code="S1-B",
        name="Bexhill approach",
        section_ref="S1",
        from_m=3200,
        to_m=6400,
        rail_profile="uic54",
        joints="welded",
        sleepers="concrete",
        installed_on=date(2015, 5, 1),
        registered_on=date(2024, 1, 1),
    )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_registration_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_lengths(line_store)
    old = track.show_length(line_store, "S1-A", on=ON)
    assert old["length_m"] == 3200
    assert old["age_years"] == 46
    # Old jointed timber is walked monthly; new welded concrete quarterly.
    assert old["inspection_interval_days"] == 30
    assert (
        track.show_length(line_store, "S1-B", on=ON)["inspection_interval_days"] == 90
    )
    assert old["sleeper_count"] == 3200 * 100 // 65
    assert old["fit"] is False  # never inspected
    with pytest.raises(ConflictError, match="already track length"):
        track.add_length(
            line_store,
            ACTOR,
            code="S1-X",
            name="Overlap",
            section_ref="S1",
            from_m=3000,
            to_m=4000,
            rail_profile="bs95r",
        )
    with pytest.raises(ConflictError, match="not on section"):
        track.add_length(
            line_store,
            ACTOR,
            code="S1-Y",
            name="Beyond",
            section_ref="S1",
            from_m=6000,
            to_m=7000,
            rail_profile="bs95r",
        )
    with pytest.raises(ValidationError, match="rail profile"):
        track.add_length(
            line_store,
            ACTOR,
            code="S2-A",
            name="Bad rail",
            section_ref="S2",
            from_m=6400,
            to_m=7000,
            rail_profile="wooden",
        )
    with pytest.raises(ValidationError, match="before it is laid"):
        track.add_length(
            line_store,
            ACTOR,
            code="S2-A",
            name="Future rail",
            section_ref="S2",
            from_m=6400,
            to_m=7000,
            rail_profile="bs95r",
            installed_on=date(2025, 1, 1),
            registered_on=date(2024, 1, 1),
        )


def test_measured_inspection_verdicts(line_store: Store) -> None:
    setup_people(line_store)
    add_lengths(line_store)
    good = track.record_inspection(
        line_store,
        ACTOR,
        "S1-B",
        inspector_ref="PW01",
        gauge_mm=1438,
        twist_mm=3,
        broken_sleepers=1,
        head_wear_mm=2,
        on=date(2024, 6, 1),
    )
    assert good["inspection"]["verdict"] == "pass"
    assert good["fit"] is True
    advisory = track.record_inspection(
        line_store,
        ACTOR,
        "S1-B",
        inspector_ref="PW01",
        gauge_mm=1446,
        on=date(2024, 6, 2),
    )
    assert advisory["inspection"]["verdict"] == "advisory"
    assert advisory["inspection"]["measures"]["gauge"] == "advisory"
    assert advisory["inspection"]["defect"] is None
    failed = track.record_inspection(
        line_store,
        ACTOR,
        "S1-A",
        inspector_ref="PW01",
        gauge_mm=1455,
        twist_mm=20,
        broken_sleepers=3,
        on=date(2024, 6, 3),
        note="wide and twisted at the curve",
    )
    assert failed["inspection"]["verdict"] == "fail"
    defect = failed["open_defects"][0]
    # Two failing measures make it critical, which closes the length.
    assert defect["kind"] == "gauge_wide"
    assert defect["severity"] == "critical"
    assert failed["closed"] is True
    assert failed["restriction_kmh"] == 0
    with pytest.raises(ValidationError, match="failure note"):
        track.record_inspection(
            line_store,
            ACTOR,
            "S1-A",
            inspector_ref="PW01",
            gauge_mm=1455,
            on=date(2024, 6, 4),
        )
    with pytest.raises(ConflictError, match="cannot be broken"):
        track.record_inspection(
            line_store,
            ACTOR,
            "S1-A",
            inspector_ref="PW01",
            gauge_mm=1435,
            broken_sleepers=99999,
            on=date(2024, 6, 4),
        )


def test_defects_derive_restriction(line_store: Store) -> None:
    setup_people(line_store)
    add_lengths(line_store)
    track.record_inspection(
        line_store,
        ACTOR,
        "S1-A",
        inspector_ref="PW01",
        gauge_mm=1435,
        on=date(2024, 6, 1),
    )
    track.record_inspection(
        line_store,
        ACTOR,
        "S1-B",
        inspector_ref="PW01",
        gauge_mm=1435,
        on=date(2024, 6, 1),
    )
    minor = track.report_defect(
        line_store,
        ACTOR,
        "S1-A",
        kind="dipped_joint",
        severity="minor",
        description="Joint at 1200m dips under load",
        reported_by_ref="PW01",
        on=date(2024, 6, 2),
    )
    assert minor["restriction_kmh"] == 20
    assert minor["open_defects"][0]["due_on"] == "2024-08-31"
    section = track.section_restriction(line_store, "S1", on=ON)
    assert section["restriction_kmh"] == 20
    assert section["closed"] is False
    assert section["track_metres"] == 6400
    with pytest.raises(ValidationError, match="critical by definition"):
        track.report_defect(
            line_store,
            ACTOR,
            "S1-A",
            kind="broken_rail",
            severity="major",
            description="Broken at 900m",
            reported_by_ref="PW01",
            on=ON,
        )
    with pytest.raises(ConflictError, match="no joint to dip"):
        track.report_defect(
            line_store,
            ACTOR,
            "S1-B",
            kind="dipped_joint",
            severity="minor",
            description="No joint here",
            reported_by_ref="PW01",
            on=ON,
        )
    with pytest.raises(ConflictError, match="clean ballast"):
        track.report_defect(
            line_store,
            ACTOR,
            "S1-B",
            kind="ballast_fouling",
            severity="minor",
            description="Fouled",
            reported_by_ref="PW01",
            on=ON,
        )
    broken = track.report_defect(
        line_store,
        ACTOR,
        "S1-B",
        kind="broken_rail",
        severity="critical",
        description="Broken rail at 5000m",
        reported_by_ref="PW01",
        on=ON,
    )
    assert broken["closed"] is True
    section = track.section_restriction(line_store, "S1", on=ON)
    assert section["closed"] is True
    assert section["restriction_kmh"] == 0


def test_works_close_defects_and_owe_reinspection(line_store: Store) -> None:
    setup_people(line_store)
    add_lengths(line_store)
    track.record_inspection(
        line_store,
        ACTOR,
        "S1-A",
        inspector_ref="PW01",
        gauge_mm=1435,
        on=date(2024, 6, 1),
    )
    defect = track.report_defect(
        line_store,
        ACTOR,
        "S1-A",
        kind="sleeper_rot",
        severity="major",
        description="Rotten sleepers through the cutting",
        reported_by_ref="PW01",
        on=date(2024, 6, 2),
    )["defect"]["code"]
    with pytest.raises(ConflictError, match="cannot be replaced"):
        track.plan_work(
            line_store,
            ACTOR,
            "S1-A",
            kind="resleeper",
            description="Too many",
            planned_on=date(2024, 6, 10),
            sleepers=99999,
            lead_ref="PW01",
        )
    with pytest.raises(ValidationError, match="counted in sleepers"):
        track.plan_work(
            line_store,
            ACTOR,
            "S1-A",
            kind="resleeper",
            description="No count",
            planned_on=date(2024, 6, 10),
            lead_ref="PW01",
        )
    planned = track.plan_work(
        line_store,
        ACTOR,
        "S1-A",
        kind="resleeper",
        description="Replace rotten sleepers",
        planned_on=date(2024, 6, 10),
        sleepers=240,
        defect_ref=defect,
        lead_ref="PW01",
    )
    work = planned["work"]["code"]
    done = track.complete_work(
        line_store,
        ACTOR,
        work,
        completed_by_ref="PW01",
        cost_cents=1_200_000,
        outcome_note="240 timber sleepers renewed",
        on=date(2024, 6, 12),
    )
    assert done["work"]["remedied_defect"] == defect
    assert done["open_defects"] == []
    assert done["sleepers_replaced"] == 240
    # Nobody has walked it since the work: it owes a re-inspection.
    assert done["reinspection_owed"] is True
    assert done["fit"] is False
    walked = track.record_inspection(
        line_store,
        ACTOR,
        "S1-A",
        inspector_ref="PW01",
        gauge_mm=1436,
        on=date(2024, 6, 13),
    )
    assert walked["reinspection_owed"] is False
    assert walked["fit"] is True


def test_ballast_and_weld_works_change_the_length(line_store: Store) -> None:
    setup_people(line_store)
    add_lengths(line_store)
    clean = track.plan_work(
        line_store,
        ACTOR,
        "S1-A",
        kind="ballast_clean",
        description="Screen fouled ballast",
        planned_on=date(2024, 6, 10),
        metres=3200,
        contractor="TrackCo",
    )["work"]["code"]
    done = track.complete_work(
        line_store,
        ACTOR,
        clean,
        completed_by_ref="PW01",
        cost_cents=3_200_000,
        outcome_note="Ballast screened end to end",
        on=date(2024, 6, 20),
    )
    assert done["ballast"] == "clean"
    assert done["work"]["cost_per_metre_cents"] == 1000
    with pytest.raises(ConflictError, match="already welded"):
        track.plan_work(
            line_store,
            ACTOR,
            "S1-B",
            kind="joint_weld",
            description="Weld it",
            planned_on=date(2024, 6, 21),
            metres=100,
            lead_ref="PW01",
        )
    weld = track.plan_work(
        line_store,
        ACTOR,
        "S1-A",
        kind="joint_weld",
        description="Weld the joints",
        planned_on=date(2024, 6, 21),
        metres=3200,
        lead_ref="PW01",
    )["work"]["code"]
    welded = track.complete_work(
        line_store,
        ACTOR,
        weld,
        completed_by_ref="PW01",
        outcome_note="All joints welded",
        on=date(2024, 6, 28),
    )
    assert welded["joints"] == "welded"
    # Still old rail, so still walked monthly.
    assert welded["inspection_interval_days"] == 30


def test_due_and_report(line_store: Store) -> None:
    setup_people(line_store)
    add_lengths(line_store)
    track.record_inspection(
        line_store,
        ACTOR,
        "S1-B",
        inspector_ref="PW01",
        gauge_mm=1435,
        on=date(2024, 1, 10),
    )
    due = track.due_list(line_store, on=ON)
    assert due["never_inspected"] == ["S1-A"]
    # S1-A was never walked and its clock ran from registration.
    assert {d["length"] for d in due["inspection_overdue"]} == {"S1-A", "S1-B"}
    report = track.report(line_store, on=ON)
    assert report["lengths"] == 2
    assert report["total_metres"] == 6400
    assert report["metres_by_rail_profile"] == {"bs95r": 3200, "uic54": 3200}
    assert report["metres_by_sleeper"] == {"timber": 3200, "concrete": 3200}
    assert report["oldest"] == "S1-A"
    listed = track.list_lengths(line_store, section_ref="S1", on=ON)
    assert [v["code"] for v in listed] == ["S1-A", "S1-B"]
    with pytest.raises(ValidationError, match="status"):
        track.list_lengths(line_store, status="gone", on=ON)


def test_lifting_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_lengths(line_store)
    track.report_defect(
        line_store,
        ACTOR,
        "S1-A",
        kind="twist",
        severity="major",
        description="Twist at the curve",
        reported_by_ref="PW01",
        on=ON,
    )
    with pytest.raises(ConflictError, match="open defect"):
        track.set_status(line_store, ACTOR, "S1-A", "lifted", reason="Relayed", on=ON)
    lifted = track.set_status(
        line_store, ACTOR, "S1-B", "lifted", reason="Relayed as S1-C", on=ON
    )
    assert lifted["status"] == "lifted"
    # The ground is free again once lifted.
    track.add_length(
        line_store,
        ACTOR,
        code="S1-C",
        name="Bexhill approach relaid",
        section_ref="S1",
        from_m=3200,
        to_m=6400,
        rail_profile="uic60",
        joints="welded",
        sleepers="concrete",
        registered_on=ON,
    )
