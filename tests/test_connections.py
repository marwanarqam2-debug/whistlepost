from datetime import date

import pytest
from conftest import ACTOR
from test_trains import plan, ready_passenger

from whistlepost import actuals, connections, disruption, tickets, trains
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def junction_services(store: Store) -> None:
    ready_passenger(store)
    plan(
        store,
        "2B01",
        to_station="BEX",
        depart_min=9 * 60,
        arrive_min=9 * 60 + 20,
    )
    plan(
        store,
        "2B02",
        from_station="BEX",
        to_station="CIN",
        depart_min=9 * 60 + 35,
        arrive_min=9 * 60 + 55,
    )


def protect(store: Store) -> dict:
    return connections.protect(
        store,
        ACTOR,
        inbound_ref="2B01",
        outbound_ref="2B02",
        on=ON,
        min_change_minutes=5,
        hold_max_minutes=10,
    )


def test_protect_and_safe_verdict(line_store: Store) -> None:
    junction_services(line_store)
    view = protect(line_store)
    assert view["code"] == "CON0001"
    assert view["station"] == "BEX"
    assert view["timetabled_slack_minutes"] == 15
    assert view["verdict"] == "safe"
    assert view["basis"] == "timetable"
    assert view["needed_hold_minutes"] == 0
    with pytest.raises(ConflictError, match="already protects"):
        protect(line_store)
    with pytest.raises(ConflictError, match="safe on the evidence"):
        connections.close(line_store, ACTOR, "CON0001", status="missed")
    view = connections.close(line_store, ACTOR, "CON0001", status="released")
    assert view["status"] == "released"
    assert connections.list_protections(line_store, on=ON)[0]["code"] == "CON0001"
    assert connections.list_protections(line_store, status="held") == []


def test_protect_validation(line_store: Store) -> None:
    junction_services(line_store)
    plan(
        line_store,
        "2B03",
        from_station="CIN",
        to_station="ALP",
        depart_min=11 * 60,
        arrive_min=11 * 60 + 35,
        kind="empty",
    )
    with pytest.raises(ValidationError):  # same service twice
        connections.protect(
            line_store, ACTOR, inbound_ref="2B01", outbound_ref="2B01", on=ON
        )
    with pytest.raises(ConflictError, match="one station"):
        connections.protect(
            line_store, ACTOR, inbound_ref="2B02", outbound_ref="2B01", on=ON
        )
    with pytest.raises(ConflictError, match="under the"):
        connections.protect(
            line_store,
            ACTOR,
            inbound_ref="2B01",
            outbound_ref="2B02",
            on=ON,
            min_change_minutes=20,
        )
    with pytest.raises(ConflictError, match="passenger services"):
        connections.protect(
            line_store, ACTOR, inbound_ref="2B03", outbound_ref="2B01", on=ON
        )
    with pytest.raises(ValidationError):
        connections.protect(
            line_store,
            ACTOR,
            inbound_ref="2B01",
            outbound_ref="2B02",
            on=ON,
            hold_max_minutes=45,
        )
    with pytest.raises(NotFoundError):
        connections.show(line_store, "CON9999")
    with pytest.raises(ValidationError):
        connections.list_protections(line_store, status="banana")


def delay_inbound(store: Store, minutes: int) -> None:
    disruption.declare(
        store,
        ACTOR,
        kind="locomotive_failure",
        on=ON,
        starts_min=8 * 60 + 30,
        summary="Injector trouble on the climb",
        section_ref="S1",
        expected_clear_min=12 * 60,
    )
    disruption.assess(
        store,
        ACTOR,
        "DIS0001",
        service_ref="2B01",
        impact="delayed",
        delay_minutes=minutes,
    )


def test_tight_connection_held(line_store: Store) -> None:
    junction_services(line_store)
    tickets.add_fare(
        line_store,
        ACTOR,
        code="ADT",
        name="Adult single",
        category="adult",
        journey="single",
        price_cents=1200,
    )
    tickets.create_booking(
        line_store,
        ACTOR,
        service_ref="2B01",
        fare_ref="ADT",
        customer_name="R. Walker",
        party_size=4,
        on=ON,
    )
    protect(line_store)
    delay_inbound(line_store, 12)
    view = connections.show(line_store, "CON0001")
    assert view["verdict"] == "tight"
    assert view["basis"] == "disruption"
    assert view["expected_arrival"] == "09:32"
    assert view["needed_hold_minutes"] == 2
    assert view["passengers_at_stake"] == 4
    with pytest.raises(ConflictError, match="does not save"):
        connections.hold(line_store, ACTOR, "CON0001", minutes=1)
    with pytest.raises(ConflictError, match="exceeds the"):
        connections.hold(line_store, ACTOR, "CON0001", minutes=11)
    view = connections.hold(
        line_store, ACTOR, "CON0001", minutes=5, note="Guard agreed"
    )
    assert view["status"] == "held"
    assert view["effective_departure"] == "09:40"
    view = connections.close(line_store, ACTOR, "CON0001", status="released")
    assert view["held_minutes"] == 5  # the hold stays on the record
    report = connections.connection_report(line_store, from_date=ON, to_date=ON)
    assert report["held_minutes_total"] == 5
    assert report["released"] == 1
    assert report["passengers_at_stake"] == 4


def test_broken_connection_missed(line_store: Store) -> None:
    junction_services(line_store)
    protect(line_store)
    delay_inbound(line_store, 30)
    view = connections.show(line_store, "CON0001")
    assert view["verdict"] == "broken"
    assert view["needed_hold_minutes"] == 20
    with pytest.raises(ConflictError, match="broken, not made"):
        connections.close(line_store, ACTOR, "CON0001", status="released")
    view = connections.close(
        line_store,
        ACTOR,
        "CON0001",
        status="missed",
        note="Passengers on the 11:00",
    )
    assert view["status"] == "missed"
    report = connections.connection_report(line_store, from_date=ON, to_date=ON)
    assert report["missed"] == 1
    assert report["by_verdict"] == [{"verdict": "broken", "connections": 1}]
    with pytest.raises(ValidationError):
        connections.connection_report(
            line_store, from_date=date(2024, 6, 7), to_date=ON
        )


def test_actual_running_beats_the_plan(line_store: Store) -> None:
    junction_services(line_store)
    protect(line_store)
    trains.set_service_status(line_store, ACTOR, "2B01", "confirmed", on=ON)
    actuals.record_actual(
        line_store,
        ACTOR,
        "2B01",
        on=ON,
        outcome="ran",
        actual_depart_min=9 * 60 + 4,
        actual_arrive_min=9 * 60 + 33,
    )
    view = connections.show(line_store, "CON0001")
    assert view["basis"] == "actual"
    assert view["verdict"] == "tight"
    assert view["needed_hold_minutes"] == 3
    assert any("13min late" in r for r in view["reasons"])


def test_cancelled_inbound_breaks_it(line_store: Store) -> None:
    junction_services(line_store)
    protect(line_store)
    trains.set_service_status(line_store, ACTOR, "2B01", "cancelled", on=ON)
    view = connections.show(line_store, "CON0001")
    assert view["verdict"] == "broken"
    assert view["expected_arrival"] is None
    with pytest.raises(ConflictError, match="broken beyond holding"):
        connections.hold(line_store, ACTOR, "CON0001", minutes=5)
