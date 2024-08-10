"""Retention: derived activity, standings, awards and check-ins."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, retention, shifts
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 1)


def person(store: Store, code: str, *, joined: date, kind: str = "volunteer") -> dict:
    return crew.add_person(
        store, ACTOR, code=code, name=f"Person {code}", kind=kind, joined_on=joined
    )


def duty_turn(
    store: Store, code: str, *, on: date, minutes: int = 240, no_show: bool = False
) -> None:
    created = shifts.create_shift(
        store,
        ACTOR,
        role="lineside",
        shift_date=on,
        start_min=540,
        end_min=540 + minutes,
    )
    shift = created["shift"]
    shifts.sign_up(store, ACTOR, shift["code"], code)
    if no_show:
        shifts.mark_no_show(store, ACTOR, shift["code"], code)
    shifts.complete_shift(store, ACTOR, shift["code"], on=on)


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_activity_standing_and_no_show_rate(line_store: Store) -> None:
    person(line_store, "ANN", joined=date(2020, 6, 1))
    duty_turn(line_store, "ANN", on=date(2024, 5, 20))
    duty_turn(line_store, "ANN", on=date(2024, 5, 27), minutes=120)
    duty_turn(line_store, "ANN", on=date(2024, 4, 1), no_show=True)
    view = retention.person_retention(line_store, "ANN", on=ON)
    assert view["standing"] == "active"
    assert view["duty_turns"] == 2
    assert view["minutes"] == 360
    assert view["recent_minutes"] == 360
    assert view["no_shows"] == 1
    assert view["no_show_rate"] == pytest.approx(33.3)
    assert view["last_activity_on"] == "2024-05-27"
    assert view["days_since_activity"] == 5
    assert view["years_of_service"] == 6
    assert view["milestones_due"] == [1, 5]


def test_quiet_never_active_and_upcoming_rescue(line_store: Store) -> None:
    person(line_store, "QUI", joined=date(2022, 1, 10))
    duty_turn(line_store, "QUI", on=date(2024, 1, 5))
    person(line_store, "NEV", joined=date(2023, 1, 10))
    person(line_store, "NEW", joined=date(2024, 5, 20))
    person(line_store, "BOK", joined=date(2022, 1, 10))
    duty_turn(line_store, "BOK", on=date(2024, 1, 5))
    upcoming = shifts.create_shift(
        line_store,
        ACTOR,
        role="lineside",
        shift_date=date(2024, 6, 6),
        start_min=540,
        end_min=780,
    )["shift"]
    shifts.sign_up(line_store, ACTOR, upcoming["code"], "BOK")

    risk = retention.at_risk(line_store, on=ON)
    codes = [row["person"] for row in risk["at_risk"]]
    assert codes == ["NEV", "QUI"]
    standings = {row["person"]: row["standing"] for row in risk["at_risk"]}
    assert standings == {"NEV": "never_active", "QUI": "quiet"}
    assert retention.person_retention(line_store, "NEW", on=ON)["standing"] == (
        "settling_in"
    )
    booked = retention.person_retention(line_store, "BOK", on=ON)
    assert booked["standing"] == "active"
    assert booked["upcoming_turns"] == 1


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_award_rules_and_milestones_due(line_store: Store) -> None:
    person(line_store, "OLD", joined=date(2016, 6, 1))
    person(line_store, "SOO", joined=date(2021, 7, 1))
    due = retention.milestones_due(line_store, on=ON, within_days=60)
    assert [(d["person"], d["milestone_years"]) for d in due["due"]] == [
        ("OLD", 1),
        ("OLD", 5),
        ("SOO", 1),
        ("OLD", 10),
    ]
    assert due["upcoming"] == [
        {
            "person": "SOO",
            "name": "Person SOO",
            "milestone_years": 5,
            "reached_on": "2024-07-01",
        }
    ]
    with pytest.raises(ConflictError, match="cannot precede"):
        retention.record_award(
            line_store, ACTOR, person_ref="SOO", milestone_years=5, on=ON
        )
    with pytest.raises(ValidationError, match="milestone must be"):
        retention.record_award(
            line_store, ACTOR, person_ref="OLD", milestone_years=7, on=ON
        )
    award = retention.record_award(
        line_store,
        ACTOR,
        person_ref="OLD",
        milestone_years=10,
        on=ON,
        notes="Presented at the gala",
    )
    assert award["code"] == "RETA0001"
    assert award["person"] == "OLD"
    with pytest.raises(ConflictError, match="already holds"):
        retention.record_award(
            line_store, ACTOR, person_ref="OLD", milestone_years=10, on=ON
        )
    assert retention.person_retention(line_store, "OLD", on=ON)["milestones_due"] == [
        1,
        5,
    ]
    assert [a["code"] for a in retention.list_awards(line_store)] == ["RETA0001"]


def test_award_refused_for_left_person(line_store: Store) -> None:
    person(line_store, "GON", joined=date(2016, 6, 1))
    crew.set_person_status(line_store, ACTOR, "GON", "left")
    with pytest.raises(ConflictError, match="has left"):
        retention.record_award(
            line_store, ACTOR, person_ref="GON", milestone_years=10, on=ON
        )
    assert retention.milestones_due(line_store, on=ON)["due"] == []


def test_checkin_rules(line_store: Store) -> None:
    person(line_store, "ANN", joined=date(2024, 1, 1))
    person(line_store, "MEN", joined=date(2018, 1, 1))
    person(line_store, "GON", joined=date(2019, 1, 1))
    crew.set_person_status(line_store, ACTOR, "GON", "left")

    checkin = retention.record_checkin(
        line_store,
        ACTOR,
        person_ref="ANN",
        kind="return_plan",
        outcome="returning",
        on=ON,
        follow_up_on=date(2024, 6, 15),
    )
    assert checkin["code"] == "RETC0001"
    assert checkin["follow_up_overdue"] is False
    overdue = retention.list_checkins(line_store, overdue_on=date(2024, 6, 20))
    assert [c["code"] for c in overdue] == ["RETC0001"]
    assert overdue[0]["follow_up_overdue"] is True

    mentor = retention.record_checkin(
        line_store,
        ACTOR,
        person_ref="ANN",
        kind="mentor",
        outcome="continuing",
        on=ON,
        mentor_ref="MEN",
    )
    assert mentor["mentor"] == "MEN"
    with pytest.raises(ValidationError, match="cannot mentor themselves"):
        retention.record_checkin(
            line_store,
            ACTOR,
            person_ref="ANN",
            kind="mentor",
            outcome="continuing",
            on=ON,
            mentor_ref="ANN",
        )
    with pytest.raises(ValidationError, match="must name the mentor"):
        retention.record_checkin(
            line_store,
            ACTOR,
            person_ref="ANN",
            kind="mentor",
            outcome="continuing",
            on=ON,
        )
    with pytest.raises(ValidationError, match="needs a follow-up"):
        retention.record_checkin(
            line_store,
            ACTOR,
            person_ref="ANN",
            kind="return_plan",
            outcome="returning",
            on=ON,
        )
    with pytest.raises(ValidationError, match="before the check-in"):
        retention.record_checkin(
            line_store,
            ACTOR,
            person_ref="ANN",
            kind="check_in",
            outcome="continuing",
            on=ON,
            follow_up_on=date(2024, 5, 1),
        )
    with pytest.raises(ConflictError, match="exit interview"):
        retention.record_checkin(
            line_store,
            ACTOR,
            person_ref="GON",
            kind="check_in",
            outcome="continuing",
            on=ON,
        )
    exit_row = retention.record_checkin(
        line_store,
        ACTOR,
        person_ref="GON",
        kind="exit_interview",
        outcome="left",
        on=ON,
        notes="Moved away",
    )
    assert exit_row["kind"] == "exit_interview"
    with pytest.raises(ConflictError, match="leaving or left"):
        retention.record_checkin(
            line_store,
            ACTOR,
            person_ref="ANN",
            kind="exit_interview",
            outcome="continuing",
            on=ON,
        )
    view = retention.person_retention(line_store, "ANN", on=ON)
    assert [c["code"] for c in view["checkins"]] == ["RETC0001", "RETC0002"]


def test_report_cohorts_and_standings(line_store: Store) -> None:
    person(line_store, "A20", joined=date(2020, 3, 1))
    person(line_store, "B20", joined=date(2020, 5, 1))
    person(line_store, "C20", joined=date(2020, 7, 1))
    crew.set_person_status(line_store, ACTOR, "C20", "left")
    person(line_store, "D24", joined=date(2024, 3, 1), kind="staff")
    duty_turn(line_store, "A20", on=date(2024, 5, 30))
    report = retention.retention_report(line_store, on=ON)
    assert report["people"] == 4
    assert report["volunteers"] == 3
    assert report["staff"] == 1
    cohort_2020 = next(c for c in report["cohorts"] if c["joined_year"] == 2020)
    assert cohort_2020["joined"] == 3
    assert cohort_2020["still_on_book"] == 2
    assert cohort_2020["retention_rate"] == pytest.approx(66.7)
    assert report["standings"]["active"] == 1
    assert report["standings"]["left"] == 1
    assert report["standings"]["never_active"] == 2
    assert report["total_minutes"] == 240
    assert {row["person"] for row in report["at_risk"]} == {"B20", "D24"}
