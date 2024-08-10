from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_tickets import book, setup_train
from test_trains import ON

from whistlepost import assistance, crew
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store


def profile(store: Store, station: str, **kw: object) -> dict:
    args: dict = {"step_free": True, "boarding_ramp": True}
    args.update(kw)
    return assistance.set_station_access(store, ACTOR, station, **args)  # type: ignore[arg-type]


def request(store: Store, booking: dict, **kw: object) -> dict:
    args: dict = {
        "booking_ref": booking["reference"],
        "passenger_name": "Jo Wheels",
        "board_station": "ALP",
        "alight_station": "CIN",
        "need": "wheelchair_space",
        "wheelchair_spaces": 1,
        "requested_on": ON - timedelta(days=7),
    }
    args.update(kw)
    return assistance.request_assistance(store, ACTOR, **args)  # type: ignore[arg-type]


def test_profiles_and_validation(line_store: Store) -> None:
    view = profile(
        line_store,
        "ALP",
        accessible_toilet=True,
        hearing_loop=True,
        staffed_from_min=540,
        staffed_to_min=1020,
    )
    assert view["station"] == "ALP" and view["step_free"] is True
    assert view["staffed_from"] == "09:00" and view["staffed_to"] == "17:00"
    # Replacing a profile updates in place, one row per station.
    profile(line_store, "ALP", hearing_loop=False)
    assert len(assistance.list_station_access(line_store)) == 1
    with pytest.raises(ValidationError, match="step-free"):
        assistance.set_station_access(line_store, ACTOR, "BEX", boarding_ramp=True)
    with pytest.raises(ValidationError, match="both"):
        assistance.set_station_access(line_store, ACTOR, "BEX", staffed_from_min=540)
    with pytest.raises(ValidationError, match="end after"):
        assistance.set_station_access(
            line_store,
            ACTOR,
            "BEX",
            staffed_from_min=1020,
            staffed_to_min=540,
        )
    with pytest.raises(NotFoundError):
        assistance.show_request(line_store, "AST9999")


def test_confirm_needs_step_free_both_ends(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=2)
    profile(line_store, "ALP")
    view = request(line_store, booking)
    assert view["code"] == "AST0001" and view["short_notice"] is False
    check = assistance.check_request(
        line_store,
        booking_ref=booking["reference"],
        board_station="ALP",
        alight_station="CIN",
        need="wheelchair_space",
        wheelchair_spaces=1,
    )
    assert check["confirmable"] is False
    assert any("CIN" in p for p in check["problems"])
    assert check["wheelchair_capacity"] == 4  # two carriages, two each
    with pytest.raises(FitnessError, match="CIN"):
        assistance.decide_request(line_store, ACTOR, view["code"], confirm=True)
    profile(line_store, "CIN")
    confirmed = assistance.decide_request(
        line_store, ACTOR, view["code"], confirm=True, on=ON - timedelta(days=6)
    )
    assert confirmed["status"] == "confirmed"
    done = assistance.close_request(
        line_store, ACTOR, view["code"], outcome="completed", on=ON
    )
    assert done["status"] == "completed"
    with pytest.raises(TransitionError):
        assistance.close_request(
            line_store, ACTOR, view["code"], outcome="cancelled", on=ON
        )


def test_wheelchair_capacity_and_duplicate(line_store: Store) -> None:
    setup_train(line_store)
    profile(line_store, "ALP")
    profile(line_store, "CIN")
    first = book(line_store, party=3, customer="A")
    req = request(line_store, first, wheelchair_spaces=3, companions=1)
    with pytest.raises(ConflictError, match="already has live"):
        request(line_store, first)
    assistance.decide_request(line_store, ACTOR, req["code"], confirm=True)
    second = book(line_store, party=2, customer="B")
    req2 = request(line_store, second, wheelchair_spaces=2)
    with pytest.raises(FitnessError, match="only 1 of 4"):
        assistance.decide_request(line_store, ACTOR, req2["code"], confirm=True)
    declined = assistance.decide_request(
        line_store,
        ACTOR,
        req2["code"],
        confirm=False,
        reason="train full for wheelchairs",
    )
    assert declined["decision_reason"] == "train full for wheelchairs"
    with pytest.raises(ValidationError, match="decline reason"):
        third = book(line_store, party=1, customer="C")
        req3 = request(line_store, third, need="visual", wheelchair_spaces=0)
        assistance.decide_request(line_store, ACTOR, req3["code"], confirm=False)


def test_route_and_booking_rules(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=2)
    with pytest.raises(ValidationError, match="other way"):
        request(
            line_store,
            booking,
            board_station="CIN",
            alight_station="ALP",
        )
    with pytest.raises(ValidationError, match="same"):
        request(line_store, booking, board_station="BEX", alight_station="BEX")
    with pytest.raises(ValidationError, match="companions"):
        request(line_store, booking, companions=2)
    with pytest.raises(ValidationError, match="at least 1"):
        request(line_store, booking, wheelchair_spaces=0)
    with pytest.raises(ValidationError, match="belong on"):
        request(line_store, booking, need="ramp", wheelchair_spaces=1)
    with pytest.raises(ValidationError, match="after travel"):
        request(line_store, booking, requested_on=ON + timedelta(days=1))
    with pytest.raises(ValidationError, match="need must be"):
        request(line_store, booking, need="teleport")
    # Short notice is flagged, not refused.
    late = request(
        line_store,
        booking,
        need="quiet_seat",
        wheelchair_spaces=0,
        requested_on=ON - timedelta(days=1),
    )
    assert late["short_notice"] is True
    due = assistance.due_requests(line_store, on=ON)
    assert [r["code"] for r in due["awaiting_decision"]] == [late["code"]]
    assert [r["code"] for r in due["short_notice"]] == [late["code"]]
    with pytest.raises(ValidationError, match="cannot be completed"):
        assistance.decide_request(line_store, ACTOR, late["code"], confirm=True)
        assistance.close_request(
            line_store,
            ACTOR,
            late["code"],
            outcome="completed",
            on=ON - timedelta(days=1),
        )


def test_escort_and_hearing_rules(line_store: Store) -> None:
    setup_train(line_store)
    booking = book(line_store, party=1)
    escort = request(line_store, booking, need="escort", wheelchair_spaces=0)
    with pytest.raises(FitnessError, match="must name who"):
        assistance.decide_request(line_store, ACTOR, escort["code"], confirm=True)
    qualified(line_store, "SM1", "station_master")
    assigned = assistance.assign_request(line_store, ACTOR, escort["code"], "SM1")
    assert assigned["assigned"] == "SM1"
    assistance.decide_request(line_store, ACTOR, escort["code"], confirm=True)
    no_show = assistance.close_request(
        line_store, ACTOR, escort["code"], outcome="no_show", on=ON
    )
    assert no_show["status"] == "no_show"
    crew.add_person(line_store, ACTOR, code="OFF1", name="Left")
    crew.set_person_status(line_store, ACTOR, "OFF1", "left")
    hearing = request(line_store, booking, need="hearing", wheelchair_spaces=0)
    with pytest.raises(FitnessError, match="hearing loop"):
        assistance.decide_request(line_store, ACTOR, hearing["code"], confirm=True)
    with pytest.raises(ConflictError, match="left"):
        assistance.assign_request(line_store, ACTOR, hearing["code"], "OFF1")
    cancelled = assistance.close_request(
        line_store, ACTOR, hearing["code"], outcome="cancelled", on=ON
    )
    assert cancelled["status"] == "cancelled"
    with pytest.raises(ConflictError, match="nobody to assign"):
        assistance.assign_request(line_store, ACTOR, hearing["code"], "SM1")


def test_report(line_store: Store) -> None:
    setup_train(line_store)
    profile(line_store, "ALP")
    profile(line_store, "CIN")
    booking = book(line_store, party=2)
    req = request(line_store, booking)
    assistance.decide_request(line_store, ACTOR, req["code"], confirm=True)
    assistance.close_request(line_store, ACTOR, req["code"], outcome="completed", on=ON)
    report = assistance.assistance_report(
        line_store, from_date=date(2024, 6, 1), to_date=date(2024, 6, 30)
    )
    assert report["requests"] == 1
    assert report["fulfilled"] == 1
    assert report["wheelchair_spaces"] == 1
    assert {r["need"]: r["requests"] for r in report["by_need"]}[
        "wheelchair_space"
    ] == 1
    assert assistance.list_requests(line_store, status="completed")
    with pytest.raises(ValidationError):
        assistance.list_requests(line_store, status="pending")
    with pytest.raises(ValidationError):
        assistance.assistance_report(
            line_store, from_date=date(2024, 7, 1), to_date=date(2024, 6, 1)
        )
