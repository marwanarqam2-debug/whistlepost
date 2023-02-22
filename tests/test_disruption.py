from datetime import date

import pytest
from conftest import ACTOR
from test_trains import plan, ready_passenger

from whistlepost import disruption, trains
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2026, 6, 6)


def two_services(store: Store) -> None:
    ready_passenger(store)
    plan(store, "2A01")  # ALP-CIN 09:00-09:35 over S1+S2
    plan(
        store,
        "2A02",
        to_station="BEX",
        depart_min=10 * 60,
        arrive_min=10 * 60 + 20,
    )  # ALP-BEX over S1 only
    plan(
        store,
        "2A03",
        from_station="CIN",
        to_station="ALP",
        depart_min=11 * 60,
        arrive_min=11 * 60 + 35,
    )


def declare_tree(store: Store) -> dict:
    return disruption.declare(
        store,
        ACTOR,
        kind="infrastructure",
        on=ON,
        starts_min=8 * 60 + 50,
        summary="Fallen tree across S2 near Cinderford",
        section_ref="S2",
        expected_clear_min=12 * 60,
    )


def test_declare_and_affected_derivation(line_store: Store) -> None:
    two_services(line_store)
    view = declare_tree(line_store)
    assert view["code"] == "DIS0001"
    assert view["place_kind"] == "section"
    assert view["place"] == "S2"
    assert view["status"] == "declared"
    # 2A02 never leaves S1, so only the two through trains are hit.
    assert [a["service"] for a in view["affected_services"]] == ["2A01", "2A03"]
    assert view["undecided"] == 2
    assert disruption.show(line_store, "DIS0001")["summary"].startswith("Fallen")
    assert disruption.list_disruptions(line_store, on=ON)[0]["code"] == "DIS0001"
    assert disruption.list_disruptions(line_store, status="cleared") == []


def test_declare_validation(line_store: Store) -> None:
    base: dict = {
        "kind": "weather",
        "on": ON,
        "starts_min": 600,
        "summary": "Flood water over the rails",
    }
    with pytest.raises(ValidationError):  # no place
        disruption.declare(line_store, ACTOR, **base)
    with pytest.raises(ValidationError):  # both places
        disruption.declare(
            line_store, ACTOR, section_ref="S1", station_ref="ALP", **base
        )
    with pytest.raises(ValidationError):  # bad kind
        disruption.declare(
            line_store, ACTOR, **{**base, "kind": "aliens"}, section_ref="S1"
        )
    with pytest.raises(ValidationError):  # clears before it starts
        disruption.declare(
            line_store, ACTOR, section_ref="S1", expected_clear_min=600, **base
        )
    with pytest.raises(ValidationError):  # no actor
        disruption.declare(line_store, None, section_ref="S1", **base)
    with pytest.raises(NotFoundError):
        disruption.declare(line_store, ACTOR, section_ref="S9", **base)
    with pytest.raises(NotFoundError):
        disruption.show(line_store, "DIS9999")


def test_one_live_disruption_per_place(line_store: Store) -> None:
    declare_tree(line_store)
    with pytest.raises(ConflictError, match="already live"):
        declare_tree(line_store)
    # A different place on the same day is a different incident.
    other = disruption.declare(
        line_store,
        ACTOR,
        kind="points_failure",
        on=ON,
        starts_min=9 * 60,
        summary="Points at Alport will not lock",
        station_ref="ALP",
    )
    assert other["place"] == "ALP"
    disruption.set_status(line_store, ACTOR, other["code"], status="stood_down")
    again = disruption.declare(
        line_store,
        ACTOR,
        kind="points_failure",
        on=ON,
        starts_min=10 * 60,
        summary="Points at Alport failed again",
        station_ref="ALP",
    )
    assert again["code"] != other["code"]


def test_recovery_decisions(line_store: Store) -> None:
    two_services(line_store)
    declare_tree(line_store)
    with pytest.raises(ValidationError):  # delayed without minutes
        disruption.assess(
            line_store, ACTOR, "DIS0001", service_ref="2A01", impact="delayed"
        )
    with pytest.raises(ValidationError):  # minutes on a non-delay
        disruption.assess(
            line_store,
            ACTOR,
            "DIS0001",
            service_ref="2A01",
            impact="retimed",
            delay_minutes=10,
        )
    with pytest.raises(ConflictError):  # 2A02 does not touch S2
        disruption.assess(
            line_store, ACTOR, "DIS0001", service_ref="2A02", impact="cancelled"
        )
    with pytest.raises(ConflictError, match="no loop"):  # CIN cannot turn
        disruption.assess(
            line_store,
            ACTOR,
            "DIS0001",
            service_ref="2A01",
            impact="short_turned",
            turn_station_ref="CIN",
        )
    view = disruption.assess(
        line_store,
        ACTOR,
        "DIS0001",
        service_ref="2A01",
        impact="short_turned",
        turn_station_ref="BEX",
        note="Turn at Bexhill Road loop",
    )
    assert view["status"] == "recovering"  # first decision moves it on
    assert view["assessments"][0]["turn_station"] == "BEX"
    with pytest.raises(ConflictError, match="already has"):
        disruption.assess(
            line_store, ACTOR, "DIS0001", service_ref="2A01", impact="cancelled"
        )
    view = disruption.assess(
        line_store, ACTOR, "DIS0001", service_ref="2A03", impact="cancelled"
    )
    assert trains.show_service(line_store, "2A03", on=ON)["status"] == "cancelled"
    assert view["undecided"] == 0


def test_clearing_needs_a_plan_for_every_train(line_store: Store) -> None:
    two_services(line_store)
    declare_tree(line_store)
    with pytest.raises(ConflictError, match="no recovery decision"):
        disruption.set_status(
            line_store,
            ACTOR,
            "DIS0001",
            status="cleared",
            cleared_min=11 * 60,
        )
    with pytest.raises(ValidationError):  # clearance time required
        disruption.set_status(line_store, ACTOR, "DIS0001", status="cleared")
    disruption.assess(
        line_store,
        ACTOR,
        "DIS0001",
        service_ref="2A01",
        impact="delayed",
        delay_minutes=25,
    )
    disruption.assess(
        line_store,
        ACTOR,
        "DIS0001",
        service_ref="2A03",
        impact="bus_substituted",
    )
    with pytest.raises(ConflictError, match="already changed trains"):
        disruption.set_status(line_store, ACTOR, "DIS0001", status="stood_down")
    view = disruption.set_status(
        line_store, ACTOR, "DIS0001", status="cleared", cleared_min=11 * 60 + 40
    )
    assert view["status"] == "cleared"
    assert view["cleared_at"] == "11:40"
    with pytest.raises(TransitionError):
        disruption.set_status(line_store, ACTOR, "DIS0001", status="recovering")
    with pytest.raises(ConflictError):  # no decisions after clearing
        disruption.assess(
            line_store, ACTOR, "DIS0001", service_ref="2A02", impact="unaffected"
        )


def test_announcements(line_store: Store) -> None:
    declare_tree(line_store)
    with pytest.raises(ValidationError):  # predates the disruption
        disruption.announce(
            line_store,
            ACTOR,
            "DIS0001",
            announced_min=8 * 60,
            channel="website",
            message="Trains are delayed",
        )
    with pytest.raises(ValidationError):  # next update not after this one
        disruption.announce(
            line_store,
            ACTOR,
            "DIS0001",
            announced_min=9 * 60,
            channel="website",
            message="Trains are delayed",
            next_update_min=9 * 60,
        )
    view = disruption.announce(
        line_store,
        ACTOR,
        "DIS0001",
        announced_min=9 * 60,
        channel="station_pa",
        message="The 09:00 to Cinderford will turn at Bexhill Road",
        next_update_min=9 * 60 + 30,
    )
    assert view["announcements"][0]["next_update_at"] == "09:30"
    with pytest.raises(ValidationError, match="order they were made"):
        disruption.announce(
            line_store,
            ACTOR,
            "DIS0001",
            announced_min=8 * 60 + 55,
            channel="website",
            message="Earlier news, logged late",
        )


def test_station_disruption_and_report(line_store: Store) -> None:
    two_services(line_store)
    view = disruption.declare(
        line_store,
        ACTOR,
        kind="crew_shortage",
        on=ON,
        starts_min=8 * 60,
        summary="No guard available at Alport",
        station_ref="ALP",
        expected_clear_min=10 * 60 + 30,
    )
    # Endpoint rule: the 11:00 from Cinderford ends at Alport but
    # outside the expected window, so only the two departures count.
    assert [a["service"] for a in view["affected_services"]] == ["2A01", "2A02"]
    disruption.assess(
        line_store, ACTOR, view["code"], service_ref="2A01", impact="cancelled"
    )
    disruption.assess(
        line_store,
        ACTOR,
        view["code"],
        service_ref="2A02",
        impact="delayed",
        delay_minutes=15,
    )
    disruption.set_status(
        line_store, ACTOR, view["code"], status="cleared", cleared_min=10 * 60
    )
    report = disruption.disruption_report(line_store, from_date=ON, to_date=ON)
    assert report["disruptions"] == 1
    assert report["cleared"] == 1
    assert report["services_cancelled"] == 1
    assert report["delay_minutes_total"] == 15
    assert report["mean_clearance_minutes"] == 120.0
    assert report["by_kind"] == [{"kind": "crew_shortage", "disruptions": 1}]
    with pytest.raises(ValidationError):
        disruption.disruption_report(line_store, from_date=date(2026, 6, 7), to_date=ON)
    with pytest.raises(ValidationError):
        disruption.list_disruptions(line_store, status="banana")
