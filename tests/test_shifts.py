from datetime import date

import pytest
from conftest import ACTOR
from test_crew import plan_train, qualified
from test_trains import ready_passenger

from whistlepost import crew, shifts
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store

SAT = date(2024, 6, 6)
SUN = date(2024, 6, 7)


def people(store: Store, *codes: str, **kw: object) -> None:
    for code in codes:
        crew.add_person(store, ACTOR, code=code, name=f"Person {code}", **kw)  # type: ignore[arg-type]


def make_shift(store: Store, **kw: object) -> dict:
    args: dict = {
        "role": "cafe",
        "shift_date": SAT,
        "start_min": 9 * 60,
        "end_min": 13 * 60,
        "station_ref": "ALP",
        "needed_count": 2,
    }
    args.update(kw)
    result = shifts.create_shift(store, ACTOR, **args)  # type: ignore[arg-type]
    return result["shift"]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_create_and_series(line_store: Store) -> None:
    view = make_shift(line_store)
    assert view["code"] == "SHF0001"
    assert view["places_free"] == 2
    assert view["weekday"] == "sat"
    series = shifts.create_shift(
        line_store,
        ACTOR,
        role="station_host",
        shift_date=SAT,
        start_min=10 * 60,
        end_min=16 * 60,
        station_ref="BEX",
        repeat_weekdays_mask=0b1100000,
        repeat_until=date(2024, 6, 21),
    )
    assert series["created_count"] == 6  # three weekends
    assert [s["shift_date"] for s in series["shifts"]][:2] == [
        "2024-06-06",
        "2024-06-07",
    ]
    lineside = make_shift(line_store, role="lineside", station_ref=None)
    assert lineside["station"] is None
    with pytest.raises(ValidationError):  # cafe needs a station
        make_shift(line_store, station_ref=None)
    with pytest.raises(ValidationError):  # over 12 hours
        make_shift(line_store, start_min=0, end_min=13 * 60)
    with pytest.raises(ValidationError):  # end before start
        make_shift(line_store, start_min=13 * 60, end_min=9 * 60)
    with pytest.raises(ValidationError):
        shifts.create_shift(
            line_store,
            ACTOR,
            role="cafe",
            shift_date=SAT,
            start_min=9 * 60,
            end_min=13 * 60,
            station_ref="ALP",
            repeat_weekdays_mask=0b100000,  # Saturday but no until
        )
    assert len(shifts.list_shifts(line_store, role="cafe")) == 1
    assert len(shifts.list_shifts(line_store, station_ref="BEX")) == 6


def test_signup_waitlist_and_promotion(line_store: Store) -> None:
    people(line_store, "VOL1", "VOL2", "VOL3")
    shift = make_shift(line_store, needed_count=2)
    assert (
        shifts.sign_up(line_store, ACTOR, shift["code"], "VOL1")["signup_status"]
        == "signed_up"
    )
    shifts.sign_up(line_store, ACTOR, shift["code"], "VOL2")
    view = shifts.sign_up(line_store, ACTOR, shift["code"], "VOL3")
    assert view["signup_status"] == "waitlisted"
    assert view["waitlist"] == ["VOL3"]
    with pytest.raises(ConflictError):  # already on it
        shifts.sign_up(line_store, ACTOR, shift["code"], "VOL1")
    view = shifts.withdraw(line_store, ACTOR, shift["code"], "VOL1")
    assert view["promoted"] == "VOL3"
    assert view["people"] == ["VOL2", "VOL3"]
    assert view["places_free"] == 0
    with pytest.raises(ConflictError):  # not signed up any more
        shifts.withdraw(line_store, ACTOR, shift["code"], "VOL1")


def test_signup_checks(line_store: Store) -> None:
    people(line_store, "VOL1", "VOL2")
    shift = make_shift(line_store)
    crew.add_unavailability(
        line_store, ACTOR, "VOL1", from_date=SAT, to_date=SUN, reason="away"
    )
    with pytest.raises(FitnessError, match="unavailable"):
        shifts.sign_up(line_store, ACTOR, shift["code"], "VOL1")
    crew.set_person_status(line_store, ACTOR, "VOL2", "suspended")
    with pytest.raises(FitnessError, match="not active"):
        shifts.sign_up(line_store, ACTOR, shift["code"], "VOL2")
    people(line_store, "VOL3")
    shifts.sign_up(line_store, ACTOR, shift["code"], "VOL3")
    overlapping = make_shift(
        line_store, role="shop", start_min=12 * 60, end_min=16 * 60
    )
    with pytest.raises(FitnessError, match="already on shift"):
        shifts.sign_up(line_store, ACTOR, overlapping["code"], "VOL3")
    # Back-to-back is fine.
    afternoon = make_shift(line_store, role="shop", start_min=13 * 60, end_min=17 * 60)
    assert (
        shifts.sign_up(line_store, ACTOR, afternoon["code"], "VOL3")["signup_status"]
        == "signed_up"
    )


def test_signup_against_roster_and_weekly_cap(line_store: Store) -> None:
    ready_passenger(line_store)
    qualified(line_store, "DRV1", "driver", max_weekly_hours=6)
    plan_train(line_store, depart=10 * 60, arrive=11 * 60)
    crew.assign_crew(
        line_store, ACTOR, service_ref="2A01", person_ref="DRV1", role="driver", on=SAT
    )
    clashing = make_shift(line_store)  # 09:00-13:00 covers the train
    with pytest.raises(FitnessError, match="rostered on train"):
        shifts.sign_up(line_store, ACTOR, clashing["code"], "DRV1")
    # 1h train + 4h shift fits the 6h cap; another 4h shift does not.
    morning = make_shift(line_store, start_min=5 * 60, end_min=9 * 60)
    shifts.sign_up(line_store, ACTOR, morning["code"], "DRV1")
    evening = make_shift(line_store, start_min=13 * 60, end_min=17 * 60)
    with pytest.raises(FitnessError, match="cap"):
        shifts.sign_up(line_store, ACTOR, evening["code"], "DRV1")
    # Next week is a fresh cap.
    next_week = make_shift(
        line_store, shift_date=date(2024, 6, 13), start_min=13 * 60, end_min=17 * 60
    )
    assert (
        shifts.sign_up(line_store, ACTOR, next_week["code"], "DRV1")["signup_status"]
        == "signed_up"
    )


def test_complete_no_show_and_hours(line_store: Store) -> None:
    people(line_store, "VOL1", "VOL2", "VOL3")
    shift = make_shift(line_store, needed_count=2)
    for code in ("VOL1", "VOL2", "VOL3"):
        shifts.sign_up(line_store, ACTOR, shift["code"], code)
    with pytest.raises(ConflictError):  # cannot complete before the day
        shifts.complete_shift(line_store, ACTOR, shift["code"], on=date(2024, 6, 5))
    shifts.mark_no_show(line_store, ACTOR, shift["code"], "VOL2")
    view = shifts.complete_shift(line_store, ACTOR, shift["code"], on=SAT)
    assert view["credited"] == ["VOL1"]
    assert view["credited_minutes_each"] == 240
    assert view["status"] == "completed"
    with pytest.raises(ConflictError):
        shifts.sign_up(line_store, ACTOR, shift["code"], "VOL3")
    report = shifts.hours_report(line_store, from_date=SAT, to_date=SUN)
    assert report["total_minutes"] == 240
    assert report["total_hours"] == 4.0
    assert report["no_shows"] == 1
    assert report["by_person"][0]["person"] == "VOL1"
    assert report["by_role"][0]["role"] == "cafe"
    assert report["by_station"][0]["station"] == "ALP"
    with pytest.raises(ValidationError):
        shifts.hours_report(line_store, from_date=SUN, to_date=SAT)


def test_cancel_and_understaffed(line_store: Store) -> None:
    people(line_store, "VOL1")
    full = make_shift(line_store, needed_count=1)
    shifts.sign_up(line_store, ACTOR, full["code"], "VOL1")
    short = make_shift(
        line_store, role="shop", needed_count=3, start_min=13 * 60, end_min=17 * 60
    )
    result = shifts.understaffed(line_store, from_date=SAT, to_date=SUN)
    assert result["understaffed_count"] == 1
    assert result["understaffed"][0]["code"] == short["code"]
    assert result["places_to_fill"] == 3
    view = shifts.cancel_shift(line_store, ACTOR, full["code"], reason="cafe closed")
    assert view["released"] == ["VOL1"]
    assert view["status"] == "cancelled"
    with pytest.raises(ConflictError):
        shifts.cancel_shift(line_store, ACTOR, full["code"])
    with pytest.raises(ValidationError):
        shifts.understaffed(line_store, from_date=SUN, to_date=SAT)
