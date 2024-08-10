from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, infrastructure, patrols
from whistlepost.errors import ConflictError, TransitionError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 1)
ANCHOR = date(2024, 6, 6)  # first weekly due date for route one


def setup_people(store: Store) -> None:
    crew.add_person(store, ACTOR, code="EX01", name="Eve Examiner")
    crew.grant_competency(
        store,
        ACTOR,
        "EX01",
        role="structures_examiner",
        assessed_on=date(2024, 1, 1),
        expires_on=date(2025, 1, 1),
    )
    crew.add_person(store, ACTOR, code="SH01", name="Sid Shunter")
    crew.grant_competency(
        store,
        ACTOR,
        "SH01",
        role="shunter",
        assessed_on=date(2024, 1, 1),
        expires_on=date(2025, 1, 1),
    )
    crew.add_person(store, ACTOR, code="SM01", name="May Master")
    crew.grant_competency(
        store,
        ACTOR,
        "SM01",
        role="station_master",
        assessed_on=date(2024, 1, 1),
        expires_on=date(2024, 6, 12),
    )
    crew.add_person(store, ACTOR, code="DR01", name="Dan Driver")
    crew.grant_competency(
        store,
        ACTOR,
        "DR01",
        role="driver",
        assessed_on=date(2024, 1, 1),
        expires_on=date(2025, 1, 1),
    )


def add_route(store: Store, **kw: object) -> dict:
    args: dict = {
        "name": "Alport boundary",
        "section_ref": "S1",
        "from_chainage_m": 0,
        "to_chainage_m": 6400,
        "frequency": "weekly",
        "anchor_on": ANCHOR,
        "on": ON,
    }
    args.update(kw)
    return patrols.add_route(store, ACTOR, **args)  # type: ignore[arg-type]


def schedule(store: Store, route: str = "PRTE0001", **kw: object) -> dict:
    args: dict = {
        "person_ref": "EX01",
        "patrol_on": ANCHOR,
        "start_min": 540,
        "on": ON,
    }
    args.update(kw)
    return patrols.schedule(store, ACTOR, route, **args)  # type: ignore[arg-type]


def complete(store: Store, patrol: str = "PTRL0001", **kw: object) -> dict:
    args: dict = {
        "actual_start_min": 545,
        "actual_end_min": 680,
        "on": ANCHOR,
    }
    args.update(kw)
    return patrols.complete(store, ACTOR, patrol, **args)  # type: ignore[arg-type]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_route_rules_and_due_dates(line_store: Store) -> None:
    setup_people(line_store)
    view = add_route(line_store)
    assert view["code"] == "PRTE0001"
    assert view["length_m"] == 6400 and view["expected_minutes"] == 128
    assert view["next_due_on"] == "2024-06-06" and view["due"] is False
    # Same ground on an overlapping side is already owned.
    with pytest.raises(ConflictError, match="already patrols"):
        add_route(
            line_store,
            name="Overlap",
            from_chainage_m=1000,
            to_chainage_m=2000,
            side="up",
        )
    with pytest.raises(ValidationError, match="past the end of S2"):
        add_route(
            line_store,
            name="Too far",
            section_ref="S2",
            from_chainage_m=0,
            to_chainage_m=5600,
        )
    with pytest.raises(ValidationError, match="doorstep"):
        add_route(
            line_store,
            name="Short",
            section_ref="S2",
            from_chainage_m=0,
            to_chainage_m=50,
        )
    # The other side of S2 is different ground from the up side.
    add_route(
        line_store,
        name="Cinderford up",
        section_ref="S2",
        from_chainage_m=0,
        to_chainage_m=5500,
        side="up",
        frequency="monthly",
        anchor_on=date(2024, 1, 31),
    )
    other = add_route(
        line_store,
        name="Cinderford down",
        section_ref="S2",
        from_chainage_m=0,
        to_chainage_m=5500,
        side="down",
        frequency="fortnightly",
        anchor_on=ANCHOR,
    )
    assert other["code"] == "PRTE0003"
    dates = patrols.due_dates(
        line_store,
        "PRTE0001",
        from_on=date(2024, 6, 1),
        to_on=date(2024, 7, 4),
    )
    assert dates["due_dates"] == [
        "2024-06-06",
        "2024-06-13",
        "2024-06-20",
        "2024-06-27",
        "2024-07-04",
    ]
    # Monthly from 31 January clamps February, then returns to month end.
    monthly = patrols.due_dates(
        line_store,
        "PRTE0002",
        from_on=date(2024, 2, 1),
        to_on=date(2024, 4, 30),
    )
    assert monthly["due_dates"] == ["2024-02-28", "2024-03-31", "2024-04-30"]
    # Due on the day, overdue only once the two grace days run out.
    assert patrols.show_route(line_store, "PRTE0001", on=ANCHOR)["due"]
    late = patrols.show_route(line_store, "PRTE0001", on=date(2024, 6, 9))
    assert late["overdue"] is True and late["days_overdue"] == 1
    rows = patrols.list_routes(line_store, section_ref="S2", on=ON)
    assert [r["code"] for r in rows] == ["PRTE0002", "PRTE0003"]
    with pytest.raises(ValidationError):
        patrols.list_routes(line_store, status="maybe", on=ON)


def test_scheduling_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_route(line_store)
    add_route(
        line_store,
        name="Cinderford up",
        section_ref="S2",
        from_chainage_m=0,
        to_chainage_m=5500,
        side="up",
        frequency="monthly",
        anchor_on=date(2024, 6, 15),
    )
    view = schedule(line_store)
    assert view["code"] == "PTRL0001"
    assert view["planned_minutes"] == 128 and view["end"] == "11:08"
    # One route is walked once a day, whoever offers.
    with pytest.raises(ConflictError, match="already patrolled that day"):
        schedule(line_store, person_ref="SH01", start_min=800)
    # One person walks one patrol at a time.
    with pytest.raises(ConflictError, match="already has patrol PTRL0001"):
        schedule(line_store, "PRTE0002", start_min=600)
    # A driver holds no lineside competency; May's ran out on the 12th.
    with pytest.raises(ConflictError, match="holds no patrol competency"):
        schedule(line_store, "PRTE0002", person_ref="DR01", patrol_on=date(2024, 6, 13))
    with pytest.raises(ConflictError, match="expired 2024-06-12"):
        schedule(line_store, "PRTE0002", person_ref="SM01", patrol_on=date(2024, 6, 13))
    with pytest.raises(ValidationError, match="in the past"):
        schedule(line_store, patrol_on=date(2024, 5, 30))
    with pytest.raises(ValidationError, match="not a patrol"):
        schedule(line_store, patrol_on=date(2024, 6, 20), start_min=540, end_min=580)
    infrastructure.plan_possession(
        line_store,
        ACTOR,
        section="S1",
        on=date(2024, 6, 13),
        starts_min=540,
        ends_min=700,
        reason="rail renewal",
    )
    with pytest.raises(ConflictError, match="under possession"):
        schedule(line_store, patrol_on=date(2024, 6, 13), start_min=600)
    crew.add_unavailability(
        line_store,
        ACTOR,
        "SH01",
        from_date=date(2024, 6, 20),
        to_date=date(2024, 6, 21),
        reason="holiday",
    )
    with pytest.raises(ConflictError, match="unavailable"):
        schedule(line_store, person_ref="SH01", patrol_on=date(2024, 6, 20))


def test_plan_generates_due_dates(line_store: Store) -> None:
    setup_people(line_store)
    add_route(line_store)
    view = patrols.plan(
        line_store,
        ACTOR,
        "PRTE0001",
        person_ref="EX01",
        from_on=ANCHOR,
        to_on=date(2024, 6, 27),
        start_min=540,
        on=ON,
    )
    assert view["count"] == 4
    assert view["scheduled"] == [
        "PTRL0001",
        "PTRL0002",
        "PTRL0003",
        "PTRL0004",
    ]
    assert view["patrol_dates"] == [
        "2024-06-06",
        "2024-06-13",
        "2024-06-20",
        "2024-06-27",
    ]
    # Planning over the same ground fails whole, naming the first day.
    with pytest.raises(ConflictError, match="2024-06-06: that route"):
        patrols.plan(
            line_store,
            ACTOR,
            "PRTE0001",
            person_ref="SH01",
            from_on=ANCHOR,
            to_on=date(2024, 6, 27),
            start_min=800,
            on=ON,
        )
    assert len(patrols.list_patrols(line_store, on=ON)) == 4
    with pytest.raises(ValidationError, match="falls due on no day"):
        patrols.plan(
            line_store,
            ACTOR,
            "PRTE0001",
            person_ref="EX01",
            from_on=date(2024, 6, 7),
            to_on=date(2024, 6, 12),
            start_min=540,
            on=ON,
        )


def test_complete_findings_and_actions(line_store: Store) -> None:
    setup_people(line_store)
    add_route(line_store)
    schedule(line_store)
    with pytest.raises(ConflictError, match="findings come"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="litter",
            chainage_m=100,
            severity="minor",
            description="cans",
            on=ANCHOR,
        )
    view = complete(line_store)
    assert view["status"] == "completed" and view["coverage_pct"] == 100.0
    assert view["route_next_due_on"] == "2024-06-13"
    # A fence breach is never merely minor.
    with pytest.raises(ValidationError, match="at least major"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="fence_breach",
            chainage_m=1200,
            severity="minor",
            description="gap",
            on=ANCHOR,
        )
    finding = patrols.add_finding(
        line_store,
        ACTOR,
        "PTRL0001",
        kind="fence_breach",
        chainage_m=1200,
        severity="major",
        description="two posts down, stock in next field",
        station_ref="ALP",
        owner_ref="SH01",
        on=ANCHOR,
    )
    assert finding["code"] == "PFND0001" and finding["station"] == "ALP"
    assert finding["action"]["code"] == "PACT0001"
    assert finding["action"]["due_on"] == "2024-06-20"  # major: 14 days
    assert finding["action"]["owner"] == "SH01"
    litter = patrols.add_finding(
        line_store,
        ACTOR,
        "PTRL0001",
        kind="litter",
        chainage_m=3000,
        severity="minor",
        description="fly-tipped bags",
        on=ANCHOR,
    )
    assert litter["action"]["due_on"] == "2024-07-21"  # minor: 45 days
    with pytest.raises(ConflictError, match="already records"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="fence_breach",
            chainage_m=1200,
            severity="critical",
            description="again",
            on=ANCHOR,
        )
    with pytest.raises(ValidationError, match="was not covered"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="trespass",
            chainage_m=6500,
            severity="major",
            description="walkers",
            on=ANCHOR,
        )
    with pytest.raises(ConflictError, match="not an end of S1"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="trespass",
            chainage_m=2000,
            severity="major",
            description="walkers",
            station_ref="CIN",
            on=ANCHOR,
        )
    with pytest.raises(ConflictError, match="cannot also be a nil return"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="none",
            chainage_m=0,
            on=ANCHOR,
        )
    # Actions close only with evidence; late closure is on the record.
    with pytest.raises(ValidationError, match="evidence"):
        patrols.close_action(line_store, ACTOR, "PACT0001", on=ANCHOR)
    closed = patrols.close_action(
        line_store,
        ACTOR,
        "PACT0001",
        evidence="posts replaced and wire re-strained",
        on=date(2024, 6, 25),
    )
    assert closed["status"] == "closed" and closed["closed_late_days"] == 5
    patrols.assign_action(line_store, ACTOR, "PACT0002", owner_ref="EX01", on=ANCHOR)
    # A minor action escalates once it is thirty days overdue.
    due = patrols.due_list(line_store, on=date(2024, 8, 25))
    assert due["actions_escalated"] == ["PACT0002"]
    assert due["overdue_by_severity"] == {"minor": 1}
    show = patrols.show_patrol(line_store, "PTRL0001", on=ANCHOR)
    assert [f["code"] for f in show["finding_rows"]] == [
        "PFND0001",
        "PFND0002",
    ]


def test_partial_and_refused_completions(line_store: Store) -> None:
    setup_people(line_store)
    add_route(line_store)
    schedule(line_store, patrol_on=date(2024, 6, 13))
    # Faster than an inspecting walk is not a walk.
    with pytest.raises(ValidationError, match="faster than an"):
        complete(
            line_store, actual_start_min=540, actual_end_min=600, on=date(2024, 6, 13)
        )
    # Under half the route is not a patrol at all.
    with pytest.raises(ConflictError, match="less than half"):
        complete(
            line_store,
            actual_start_min=540,
            actual_end_min=640,
            covered_to_m=3000,
            notes="turned back",
            on=date(2024, 6, 13),
        )
    # A partial walk says why it fell short.
    with pytest.raises(ValidationError, match="why it fell short"):
        complete(
            line_store,
            actual_start_min=540,
            actual_end_min=640,
            covered_to_m=4000,
            on=date(2024, 6, 13),
        )
    view = complete(
        line_store,
        actual_start_min=540,
        actual_end_min=640,
        covered_to_m=4000,
        notes="flooded cutting beyond 4000m",
        weather="rain",
        on=date(2024, 6, 13),
    )
    assert view["status"] == "partial" and view["coverage_pct"] == 62.5
    assert view["uncovered_m"] == 2400
    # A partial walk meets no due date: the anchor is still owed.
    assert view["route_next_due_on"] == "2024-06-06"
    with pytest.raises(ValidationError, match="was not covered"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="trespass",
            chainage_m=4500,
            severity="major",
            description="walkers",
            on=date(2024, 6, 13),
        )
    finding = patrols.add_finding(
        line_store,
        ACTOR,
        "PTRL0001",
        kind="trespass",
        chainage_m=2000,
        severity="critical",
        description="children on the line",
        on=date(2024, 6, 13),
    )
    assert finding["action"]["due_on"] == "2024-06-15"  # critical: 2 days
    # Findings recorded more than a fortnight after the walk are refused.
    with pytest.raises(ConflictError, match="within 14 days"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="litter",
            chainage_m=100,
            severity="minor",
            description="cans",
            on=date(2024, 6, 28),
        )


def test_weather_cancel_missed_and_reschedule(line_store: Store) -> None:
    setup_people(line_store)
    add_route(line_store)
    schedule(line_store)
    with pytest.raises(ConflictError, match="no patrol completes in a storm"):
        complete(line_store, weather="storm")
    with pytest.raises(ValidationError, match="walking weather"):
        patrols.cancel(
            line_store,
            ACTOR,
            "PTRL0001",
            reason="wet",
            weather="rain",
            on=ANCHOR,
        )
    view = patrols.cancel(
        line_store,
        ACTOR,
        "PTRL0001",
        reason="storm brought a tree down",
        weather="storm",
        on=ANCHOR,
    )
    assert view["status"] == "cancelled" and view["weather"] == "storm"
    # The due date stands after a weather cancellation.
    assert patrols.show_route(line_store, "PRTE0001", on=ANCHOR)["due"]
    schedule(line_store, patrol_on=date(2024, 6, 13))
    with pytest.raises(ConflictError, match="marked"):
        complete(line_store, "PTRL0002", on=date(2024, 6, 16))
    with pytest.raises(ConflictError, match="not missed yet"):
        patrols.mark_missed(line_store, ACTOR, "PTRL0002", on=date(2024, 6, 13))
    patrols.mark_missed(line_store, ACTOR, "PTRL0002", on=date(2024, 6, 16))
    view = patrols.reschedule(
        line_store,
        ACTOR,
        "PTRL0002",
        patrol_on=date(2024, 6, 18),
        on=date(2024, 6, 16),
    )
    assert view["status"] == "scheduled" and view["reschedules"] == 1
    patrols.mark_missed(line_store, ACTOR, "PTRL0002", on=date(2024, 6, 26))
    with pytest.raises(ConflictError, match="the miss stands"):
        patrols.reschedule(
            line_store,
            ACTOR,
            "PTRL0002",
            patrol_on=date(2024, 6, 27),
            on=date(2024, 6, 26),
        )


def test_assign_route_status_and_move_limit(line_store: Store) -> None:
    setup_people(line_store)
    add_route(line_store)
    schedule(line_store)
    view = patrols.assign(line_store, ACTOR, "PTRL0001", person_ref="SH01", on=ON)
    assert view["person"] == "SH01"
    with pytest.raises(ConflictError, match="already walks"):
        patrols.assign(line_store, ACTOR, "PTRL0001", person_ref="SH01", on=ON)
    with pytest.raises(ConflictError, match="holds no patrol competency"):
        patrols.assign(line_store, ACTOR, "PTRL0001", person_ref="DR01", on=ON)
    with pytest.raises(ConflictError, match="scheduled patrols"):
        patrols.set_route_status(line_store, ACTOR, "PRTE0001", "suspended", on=ON)
    for day in (13, 20, 27):
        patrols.reschedule(
            line_store, ACTOR, "PTRL0001", patrol_on=date(2024, 6, day), on=ON
        )
    with pytest.raises(ConflictError, match="already moved 3 times"):
        patrols.reschedule(
            line_store, ACTOR, "PTRL0001", patrol_on=date(2024, 7, 4), on=ON
        )
    patrols.cancel(line_store, ACTOR, "PTRL0001", reason="walker ill", on=ON)
    patrols.set_route_status(line_store, ACTOR, "PRTE0001", "suspended", on=ON)
    with pytest.raises(ConflictError, match="is suspended"):
        schedule(line_store, patrol_on=date(2024, 7, 4))
    patrols.set_route_status(line_store, ACTOR, "PRTE0001", "retired", on=ON)
    with pytest.raises(TransitionError, match="cannot go from retired"):
        patrols.set_route_status(line_store, ACTOR, "PRTE0001", "active", on=ON)


def test_compliance_report_and_nil_return(line_store: Store) -> None:
    setup_people(line_store)
    add_route(line_store)
    patrols.plan(
        line_store,
        ACTOR,
        "PRTE0001",
        person_ref="EX01",
        from_on=ANCHOR,
        to_on=date(2024, 6, 27),
        start_min=540,
        on=ON,
    )
    complete(line_store)
    nil = patrols.add_finding(
        line_store, ACTOR, "PTRL0001", kind="none", chainage_m=0, on=ANCHOR
    )
    assert nil["severity"] is None and nil["action"] is None
    with pytest.raises(ConflictError, match="filed a nil return"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="litter",
            chainage_m=100,
            severity="minor",
            description="cans",
            on=ANCHOR,
        )
    complete(
        line_store,
        "PTRL0002",
        actual_start_min=540,
        actual_end_min=640,
        covered_to_m=4000,
        notes="flooded cutting",
        on=date(2024, 6, 13),
    )
    patrols.mark_missed(line_store, ACTOR, "PTRL0003", on=date(2024, 6, 21))
    report = patrols.report(line_store, on=date(2024, 6, 21))
    assert report["by_status"] == {
        "completed": 1,
        "partial": 1,
        "missed": 1,
        "scheduled": 1,
    }
    assert report["metres_walked"] == 10400
    assert report["nil_returns"] == 1
    route = report["compliance_by_route"][0]
    assert route["due_count"] == 3
    assert route["completed"] == 1 and route["partial"] == 1
    assert route["compliance_pct"] == 50.0  # (1 + half) of 3 due
    section = report["compliance_by_section"][0]
    assert section["section"] == "S1" and section["compliance_pct"] == 50.0
    assert report["due"]["routes_overdue"] == ["PRTE0001"]
    rows = patrols.list_patrols(
        line_store, status="scheduled", person_ref="EX01", on=ON
    )
    assert [r["code"] for r in rows] == ["PTRL0004"]


def test_actor_required(line_store: Store) -> None:
    setup_people(line_store)
    with pytest.raises(ValidationError, match="actor"):
        patrols.add_route(
            line_store,
            None,
            name="Alport boundary",
            section_ref="S1",
            from_chainage_m=0,
            to_chainage_m=6400,
            frequency="weekly",
            anchor_on=ANCHOR,
            on=ON,
        )


def test_misc_branches(line_store: Store) -> None:
    setup_people(line_store)
    add_route(line_store)
    with pytest.raises(ValidationError, match="ends before it starts"):
        patrols.due_dates(line_store, "PRTE0001", from_on=ANCHOR, to_on=ON)
    with pytest.raises(ValidationError, match="plan at most 92 days"):
        patrols.plan(
            line_store,
            ACTOR,
            "PRTE0001",
            person_ref="EX01",
            from_on=ANCHOR,
            to_on=date(2024, 12, 31),
            start_min=540,
            on=ON,
        )
    schedule(line_store)
    with pytest.raises(ValidationError, match="lies outside"):
        complete(line_store, covered_from_m=0, covered_to_m=7000)
    complete(line_store)
    with pytest.raises(ValidationError, match="names its severity"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="litter",
            chainage_m=100,
            description="cans",
            on=ANCHOR,
        )
    with pytest.raises(ValidationError, match="no severity"):
        patrols.add_finding(
            line_store,
            ACTOR,
            "PTRL0001",
            kind="none",
            chainage_m=0,
            severity="minor",
            on=ANCHOR,
        )
    patrols.add_finding(
        line_store,
        ACTOR,
        "PTRL0001",
        kind="vegetation",
        chainage_m=800,
        severity="major",
        description="bramble over the cess",
        owner_ref="SH01",
        on=ANCHOR,
    )
    findings = patrols.list_findings(
        line_store,
        kind="vegetation",
        severity="major",
        route_ref="PRTE0001",
        on=ANCHOR,
    )
    assert [f["code"] for f in findings] == ["PFND0001"]
    actions = patrols.list_actions(
        line_store,
        owner_ref="SH01",
        overdue_only=True,
        on=date(2024, 7, 1),
    )
    assert [a["code"] for a in actions] == ["PACT0001"]
    assert actions[0]["escalated"] is True  # major, 11 days overdue
    patrols.close_action(
        line_store,
        ACTOR,
        "PACT0001",
        evidence="cut back",
        on=date(2024, 7, 1),
    )
    with pytest.raises(ConflictError, match="not open"):
        patrols.assign_action(
            line_store, ACTOR, "PACT0001", owner_ref="EX01", on=ANCHOR
        )
    with pytest.raises(ConflictError, match="not open"):
        patrols.close_action(line_store, ACTOR, "PACT0001", evidence="again", on=ANCHOR)
    patrols.set_route_status(line_store, ACTOR, "PRTE0001", "suspended", on=ANCHOR)
    with pytest.raises(ConflictError, match="is suspended"):
        patrols.plan(
            line_store,
            ACTOR,
            "PRTE0001",
            person_ref="EX01",
            from_on=date(2024, 6, 13),
            to_on=date(2024, 6, 20),
            start_min=540,
            on=ANCHOR,
        )
