"""Crew fatigue: train turns and duty shifts folded per person."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import plan_train, qualified
from test_trains import ready_passenger

from whistlepost import crew, fatigue, shifts
from whistlepost.errors import ValidationError
from whistlepost.store import Store

FROM = date(2026, 6, 1)
TO = date(2026, 6, 30)


def _driver_week(store: Store) -> None:
    """DR01 drives 10:00-11:00 seven days running, 1-7 June."""
    ready_passenger(store)
    qualified(store, "DR01", "driver")
    for offset in range(7):
        day = FROM + timedelta(days=offset)
        plan_train(store, code=f"2A{offset:02d}", on=day)
        crew.assign_crew(
            store,
            ACTOR,
            service_ref=f"2A{offset:02d}",
            person_ref="DR01",
            role="driver",
            on=day,
        )


def test_report_folds_turns_and_flags_long_run(line_store: Store) -> None:
    _driver_week(line_store)
    report = fatigue.fatigue_report(line_store, from_date=FROM, to_date=TO)
    assert report["people_count"] == 1
    person = report["people"][0]
    assert person["person"] == "DR01"
    assert person["turns"] == 7
    assert person["train_turns"] == 7
    assert person["duty_turns"] == 0
    assert person["minutes"] == 7 * 60
    assert person["days_worked"] == 7
    assert person["longest_consecutive_days"] == 7
    assert person["heaviest_seven_days_minutes"] == 7 * 60
    assert person["earliest_start"] == "10:00"
    assert person["latest_finish"] == "11:00"
    assert person["rest_breaches"] == []
    # Seven consecutive days breaks the six-day default, nothing else.
    assert person["flags"] == ["long_run"]
    assert report["flagged"] == ["DR01"]


def test_duty_shift_can_breach_rest_against_a_train(line_store: Store) -> None:
    _driver_week(line_store)
    # An evening duty shift finishing 23:00 on 8 June, then an early
    # train at 06:00 on 9 June: seven hours' rest, under the twelve
    # the roster book enforces between trains alone.
    shift = shifts.create_shift(
        line_store,
        ACTOR,
        role="booking_office",
        shift_date=date(2026, 6, 8),
        start_min=20 * 60,
        end_min=23 * 60,
        station_ref="ALP",
    )
    shifts.sign_up(line_store, ACTOR, shift["shift"]["code"], "DR01")
    plan_train(line_store, code="2A10", depart=360, arrive=420, on=date(2026, 6, 9))
    crew.assign_crew(
        line_store,
        ACTOR,
        service_ref="2A10",
        person_ref="DR01",
        role="driver",
        on=date(2026, 6, 9),
    )
    report = fatigue.fatigue_report(line_store, from_date=FROM, to_date=TO)
    person = report["people"][0]
    assert person["duty_turns"] == 1
    assert person["night_turns"] == 1  # the 23:00 finish; 06:00 is not night
    assert report["rest_breach_count"] == 1
    breach = person["rest_breaches"][0]
    assert breach["rest_minutes"] == 7 * 60
    assert breach["before"] == "2A10"
    assert "rest_breach" in person["flags"]

    detail = fatigue.person_fatigue(line_store, "DR01", from_date=FROM, to_date=TO)
    last = detail["turns"][-1]
    assert last["ref"] == "2A10"
    assert last["rest_before_minutes"] == 7 * 60
    assert last["rest_breach"] is True
    assert detail["summary"] is not None
    assert detail["summary"]["turns"] == 9


def test_window_and_thresholds_are_checked(line_store: Store) -> None:
    _driver_week(line_store)
    with pytest.raises(ValidationError, match="before it starts"):
        fatigue.fatigue_report(line_store, from_date=TO, to_date=FROM)
    # A tighter week cap flags the same week as heavy.
    report = fatigue.fatigue_report(
        line_store, from_date=FROM, to_date=TO, max_week_minutes=360
    )
    assert "heavy_week" in report["people"][0]["flags"]
    # Nobody worked in July.
    empty = fatigue.fatigue_report(
        line_store, from_date=date(2026, 7, 1), to_date=date(2026, 7, 31)
    )
    assert empty["people"] == []
    assert empty["flagged"] == []
    detail = fatigue.person_fatigue(
        line_store, "DR01", from_date=date(2026, 7, 1), to_date=date(2026, 7, 31)
    )
    assert detail["turns"] == []
    assert detail["summary"] is None
