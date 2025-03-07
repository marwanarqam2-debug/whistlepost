from datetime import date
from typing import Any

import pytest
from conftest import ACTOR
from test_crew import plan_train
from test_trains import ready_passenger

from whistlepost import crew, drones, incidents, trains
from whistlepost.errors import ConflictError, TransitionError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)  # a Saturday; plan_train runs 10:00-11:00 ALP->CIN
BEFORE = date(2026, 6, 1)


def setup_people(store: Store) -> None:
    crew.add_person(store, ACTOR, code="DP01", name="Dana Pilot")
    crew.grant_competency(
        store,
        ACTOR,
        "DP01",
        role="drone_pilot",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2027, 6, 1),
    )
    crew.add_person(store, ACTOR, code="DP02", name="Vic Volunteer")
    crew.grant_competency(
        store,
        ACTOR,
        "DP02",
        role="drone_pilot",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2026, 9, 1),
    )
    crew.add_person(store, ACTOR, code="SM01", name="Sue Master")
    crew.grant_competency(
        store,
        ACTOR,
        "SM01",
        role="station_master",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2027, 1, 1),
    )
    crew.add_person(store, ACTOR, code="NP01", name="Ned Plain")


def register_pilots(store: Store) -> None:
    drones.register_pilot(
        store,
        ACTOR,
        "DP01",
        operator_ref="OP-DANA-1",
        commercial=True,
        insurance_ref="INS-1",
        insurance_expires_on=date(2026, 12, 31),
        on=BEFORE,
    )
    drones.register_pilot(store, ACTOR, "DP02", operator_ref="OP-VIC-1", on=BEFORE)


def request(store: Store, **overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "pilot_ref": "DRP0001",
        "purpose": "filming",
        "flight_date": ON,
        "start_min": 7 * 60,
        "end_min": 8 * 60,
        "max_altitude_m": 80,
        "min_distance_m": 40,
        "station_ref": "ALP",
        "fee_cents": 25000,
        "on": BEFORE,
    }
    args.update(overrides)
    return drones.request_flight(store, ACTOR, **args)


def test_registration_rules(line_store: Store) -> None:
    setup_people(line_store)
    with pytest.raises(ConflictError, match="competency"):
        drones.register_pilot(
            line_store, ACTOR, "NP01", operator_ref="OP-NED", on=BEFORE
        )
    with pytest.raises(ValidationError, match="insurance"):
        drones.register_pilot(
            line_store,
            ACTOR,
            "DP01",
            operator_ref="OP-DANA-1",
            commercial=True,
            on=BEFORE,
        )
    with pytest.raises(ValidationError, match="actor"):
        drones.register_pilot(line_store, None, "DP01", operator_ref="X")
    register_pilots(line_store)
    view = drones.show_pilot(line_store, "DP01", on=ON)  # by person code
    assert view["code"] == "DRP0001"
    assert view["commercial"] is True and view["insurance_valid"] is True
    assert view["competency_expires_on"] == "2027-06-01"
    with pytest.raises(ConflictError, match="already registered"):
        register_pilots(line_store)
    with pytest.raises(ValidationError, match="extend"):
        drones.renew_insurance(
            line_store,
            ACTOR,
            "DRP0001",
            insurance_ref="INS-2",
            expires_on=date(2026, 12, 31),
            on=ON,
        )
    view = drones.renew_insurance(
        line_store,
        ACTOR,
        "DRP0001",
        insurance_ref="INS-2",
        expires_on=date(2027, 12, 31),
        on=ON,
    )
    assert view["insurance_expires_on"] == "2027-12-31"
    assert [p["code"] for p in drones.list_pilots(line_store, on=ON)] == [
        "DRP0001",
        "DRP0002",
    ]


def test_flight_lifecycle_and_envelope(line_store: Store) -> None:
    setup_people(line_store)
    register_pilots(line_store)
    with pytest.raises(ValidationError, match="no higher than 60"):
        request(line_store, purpose="inspection", fee_cents=0)
    with pytest.raises(ValidationError, match="at least 30m"):
        request(line_store, min_distance_m=10)
    with pytest.raises(ValidationError, match="consent"):
        request(line_store, over_neighbouring_land=True)
    with pytest.raises(ValidationError, match="station or on a section"):
        request(line_store, section_ref="S1")
    with pytest.raises(ValidationError, match="operating hours"):
        request(line_store, start_min=5 * 60, end_min=6 * 60)
    with pytest.raises(ValidationError, match="carries a fee"):
        request(line_store, fee_cents=0)
    with pytest.raises(ValidationError, match="only a commercial"):
        request(line_store, pilot_ref="DRP0002")
    # Insurance and competency are checked against the flight date.
    with pytest.raises(ConflictError, match="insurance does not cover"):
        request(line_store, flight_date=date(2027, 1, 5))
    with pytest.raises(ConflictError, match="competency expired"):
        request(
            line_store,
            pilot_ref="DRP0002",
            purpose="survey",
            flight_date=date(2026, 9, 2),
            fee_cents=0,
        )
    view = request(
        line_store,
        over_neighbouring_land=True,
        landowner_consent=True,
        consent_ref="FARM-9",
    )
    assert view["code"] == "DRF0001" and view["status"] == "requested"
    assert view["station"] == "ALP" and view["minutes"] == 60
    with pytest.raises(ConflictError, match="own flight"):
        drones.approve_flight(
            line_store, ACTOR, "DRF0001", approver_ref="DP01", on=BEFORE
        )
    with pytest.raises(ConflictError, match="station_master competency"):
        drones.approve_flight(
            line_store, ACTOR, "DRF0001", approver_ref="NP01", on=BEFORE
        )
    view = drones.approve_flight(
        line_store, ACTOR, "DRF0001", approver_ref="SM01", on=BEFORE
    )
    assert view["status"] == "approved" and view["approver"] == "SM01"
    with pytest.raises(ValidationError, match="not due"):
        drones.complete_flight(
            line_store,
            ACTOR,
            "DRF0001",
            outcome_note="done",
            on=date(2026, 6, 5),
        )
    incident = incidents.report_incident(
        line_store,
        ACTOR,
        kind="near_miss",
        severity="minor",
        occurred_on=ON,
        occurred_min=7 * 60 + 30,
        station="ALP",
        title="Drone startled a horse in the yard",
        on=ON,
    )
    view = drones.complete_flight(
        line_store,
        ACTOR,
        "DRF0001",
        outcome_note="footage delivered",
        incident_ref=incident["code"],
        on=ON,
    )
    assert view["status"] == "flown" and view["incident"] == incident["code"]
    report = drones.report(line_store, on=ON)
    assert report["pilots"] == 2 and report["commercial_pilots"] == 1
    assert report["by_status"] == {"flown": 1}
    assert report["fees_flown_cents"] == 25000
    assert report["flown_minutes"] == 60 and report["incidents_linked"] == 1


def test_timetable_and_airspace_clashes(line_store: Store) -> None:
    setup_people(line_store)
    register_pilots(line_store)
    ready_passenger(line_store)
    plan_train(line_store)  # 2A01 ALP->CIN 10:00-11:00, over S1 and S2
    with pytest.raises(ConflictError, match="service 2A01"):
        request(
            line_store,
            purpose="inspection",
            station_ref=None,
            section_ref="S1",
            start_min=9 * 60 + 30,
            end_min=10 * 60 + 10,
            max_altitude_m=40,
            min_distance_m=10,
            fee_cents=0,
        )
    # The fifteen-minute buffer refuses a 09:50 finish at ALP too.
    with pytest.raises(ConflictError, match="within 15 minutes"):
        request(line_store, start_min=8 * 60 + 50, end_min=9 * 60 + 50)
    view = request(line_store, start_min=8 * 60, end_min=9 * 60 + 30)
    assert view["code"] == "DRF0001"
    with pytest.raises(ConflictError, match="already has flight"):
        request(
            line_store,
            station_ref="CIN",
            start_min=9 * 60,
            end_min=10 * 60 - 30,
        )
    with pytest.raises(ConflictError, match="airspace"):
        request(
            line_store,
            pilot_ref="DRP0002",
            purpose="survey",
            start_min=9 * 60,
            end_min=9 * 60 + 45,
            fee_cents=0,
        )
    # A train planned after the request blocks approval.
    view = request(
        line_store,
        pilot_ref="DRP0002",
        purpose="inspection",
        station_ref="BEX",
        start_min=12 * 60,
        end_min=12 * 60 + 40,
        max_altitude_m=40,
        min_distance_m=10,
        fee_cents=0,
    )
    ready_passenger(line_store, code="SET-B", loco="7803")
    trains.plan_service(
        line_store,
        ACTOR,
        code="2A02",
        service_date=ON,
        formation_ref="SET-B",
        from_station="ALP",
        to_station="CIN",
        depart_min=12 * 60 + 10,
        arrive_min=13 * 60 + 10,
    )
    with pytest.raises(ConflictError, match="service 2A02"):
        drones.approve_flight(
            line_store, ACTOR, view["code"], approver_ref="SM01", on=BEFORE
        )
    drones.cancel_flight(
        line_store, ACTOR, view["code"], reason="train in the way", on=BEFORE
    )
    view = request(
        line_store,
        pilot_ref="DRP0002",
        purpose="survey",
        station_ref=None,
        section_ref="S2",
        start_min=14 * 60,
        end_min=15 * 60,
        min_distance_m=20,
        fee_cents=0,
    )
    view = drones.reject_flight(
        line_store,
        ACTOR,
        view["code"],
        approver_ref="SM01",
        reason="nesting kites over the cutting",
        on=BEFORE,
    )
    assert view["status"] == "rejected"
    with pytest.raises(TransitionError):
        drones.cancel_flight(
            line_store, ACTOR, view["code"], reason="changed mind", on=BEFORE
        )


def test_due_list_and_pilot_status(line_store: Store) -> None:
    setup_people(line_store)
    register_pilots(line_store)
    stale = request(line_store, flight_date=date(2026, 6, 7))
    approved = request(line_store, flight_date=date(2026, 6, 8), station_ref="BEX")
    drones.approve_flight(
        line_store, ACTOR, approved["code"], approver_ref="SM01", on=BEFORE
    )
    due = drones.due_list(line_store, on=date(2026, 6, 9))
    assert due["stale_requested"] == [stale["code"]]
    assert due["approved_not_flown"] == [approved["code"]]
    due = drones.due_list(line_store, on=date(2026, 8, 15), within_days=60)
    assert due["competency_expiring"] == [
        {"pilot": "DRP0002", "expires_on": "2026-09-01"}
    ]
    assert due["insurance_expiring"] == []
    due = drones.due_list(line_store, on=date(2026, 11, 15), within_days=60)
    assert due["insurance_expiring"] == [
        {"pilot": "DRP0001", "expires_on": "2026-12-31"}
    ]
    # A pilot with a live flight cannot be suspended out from under it.
    live = request(line_store, flight_date=date(2026, 6, 20))
    with pytest.raises(ConflictError, match="live flights"):
        drones.set_pilot_status(
            line_store,
            ACTOR,
            "DRP0001",
            "suspended",
            reason="under review",
            on=ON,
        )
    drones.cancel_flight(line_store, ACTOR, live["code"], reason="postponed", on=ON)
    drones.cancel_flight(line_store, ACTOR, stale["code"], reason="postponed", on=ON)
    drones.complete_flight(
        line_store,
        ACTOR,
        approved["code"],
        outcome_note="done",
        on=date(2026, 6, 9),
    )
    view = drones.set_pilot_status(
        line_store, ACTOR, "DRP0001", "suspended", reason="under review", on=ON
    )
    assert view["status"] == "suspended"
    with pytest.raises(ConflictError, match="suspended"):
        request(line_store, flight_date=date(2026, 6, 21), on=ON)
    with pytest.raises(ValidationError):
        drones.list_flights(line_store, status="airborne")
