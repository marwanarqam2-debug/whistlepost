from datetime import date

import pytest
from conftest import ACTOR
from test_trains import ready_passenger

from whistlepost import crew, feeders, trains
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2026, 6, 1)
TRIP_DAY = date(2026, 6, 6)
PAPERS = date(2027, 6, 1)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="DRV01", name="Dana Driver", kind="staff")
    crew.add_person(store, ACTOR, code="DRV02", name="Dev Driver")
    feeders.add_route(
        store,
        ACTOR,
        code="F1",
        name="Milltown link",
        station_ref="ALP",
        terminus_town="Milltown",
        distance_m=12_000,
        scheduled_minutes=30,
        kind="mainline_link",
        on=ON,
    )
    feeders.add_stop(
        store,
        ACTOR,
        "F1",
        name="Milltown market square",
        offset_minutes=0,
        interchange=True,
        on=ON,
    )
    feeders.add_stop(store, ACTOR, "F1", name="Lower Field", offset_minutes=12, on=ON)
    feeders.add_stop(
        store,
        ACTOR,
        "F1",
        name="Alport station",
        offset_minutes=30,
        at_station=True,
        on=ON,
    )
    feeders.add_bus(
        store,
        ACTOR,
        registration="AB12 CDE",
        seats=20,
        wheelchair_spaces=2,
        step_free=True,
        test_expires_on=PAPERS,
        insurance_expires_on=PAPERS,
        name="Heritage double decker",
        on=ON,
    )
    feeders.add_bus(
        store,
        ACTOR,
        registration="XY99 ZZZ",
        seats=12,
        wheelchair_spaces=1,
        has_lift=True,
        test_expires_on=PAPERS,
        insurance_expires_on=PAPERS,
        on=ON,
    )
    feeders.add_driver(
        store,
        ACTOR,
        "DRV01",
        licence_category="D",
        licence_expires_on=PAPERS,
        medical_expires_on=PAPERS,
        on=ON,
    )
    feeders.add_driver(
        store,
        ACTOR,
        "DRV02",
        licence_category="D1",
        licence_expires_on=PAPERS,
        medical_expires_on=PAPERS,
        on=ON,
    )


def schedule(store: Store, **kw) -> dict:
    defaults = dict(
        trip_date=TRIP_DAY,
        depart_min=540,
        direction="to_station",
        bus_ref="AB12 CDE",
        driver_ref="FDR0001",
        on=ON,
    )
    defaults.update(kw)
    return feeders.schedule_trip(store, ACTOR, "F1", **defaults)


def test_fare_bands_and_classes():
    # Town link base 250 covers the first 5km.
    assert feeders.fare_cents("town_link", 5_000) == 250
    assert feeders.fare_cents("town_link", 5_001) == 300
    assert feeders.fare_cents("town_link", 15_000) == 350
    # Mainline link 12km: 400 + two started bands.
    assert feeders.fare_cents("mainline_link", 12_000) == 500
    assert feeders.fare_cents("mainline_link", 12_000, "child") == 250
    # Concession two thirds of 500 = 333.33, rounded up to 335.
    assert feeders.fare_cents("mainline_link", 12_000, "concession") == 335
    assert feeders.fare_cents("park_and_ride", 3_000) == 200
    assert feeders.fare_cents("event_shuttle", 3_000) == 500
    with pytest.raises(ValidationError, match="route kind"):
        feeders.fare_cents("hovercraft", 3_000)
    with pytest.raises(ValidationError, match="fare_class"):
        feeders.fare_cents("town_link", 3_000, "pensioner-plus")
    with pytest.raises(ValidationError, match="distance_m"):
        feeders.fare_cents("town_link", 50)


def test_route_and_stop_rules(line_store: Store):
    setup_world(line_store)
    view = feeders.show_route(line_store, "F1", on=ON)
    assert view["ready"] is True
    assert view["home_station"] == "ALP"
    assert view["adult_fare_cents"] == 500
    assert view["average_speed_kmh"] == 24.0
    assert [s["offset_minutes"] for s in view["stops"]] == [0, 12, 30]
    assert view["stops"][0]["interchange"] is True
    with pytest.raises(ConflictError, match="already exists"):
        feeders.add_route(
            line_store,
            ACTOR,
            code="F1",
            name="Again",
            station_ref="ALP",
            terminus_town="Milltown",
            distance_m=12_000,
            scheduled_minutes=30,
            on=ON,
        )
    with pytest.raises(ValidationError, match="average speed"):
        feeders.add_route(
            line_store,
            ACTOR,
            code="FAST",
            name="Too fast",
            station_ref="ALP",
            terminus_town="Faraway",
            distance_m=60_000,
            scheduled_minutes=30,
            on=ON,
        )
    with pytest.raises(NotFoundError):
        feeders.add_route(
            line_store,
            ACTOR,
            code="F9",
            name="Nowhere",
            station_ref="ZZZ",
            terminus_town="Nowhere",
            distance_m=5_000,
            scheduled_minutes=15,
            on=ON,
        )
    # A fresh route is not ready until terminus and station stops exist,
    # and a mainline link also needs an interchange stop.
    feeders.add_route(
        line_store,
        ACTOR,
        code="F2",
        name="Bexhill link",
        station_ref="BEX",
        terminus_town="Bexhill",
        distance_m=8_000,
        scheduled_minutes=20,
        kind="mainline_link",
        on=ON,
    )
    view = feeders.show_route(line_store, "F2", on=ON)
    assert view["ready"] is False
    assert "no terminus stop at offset 0" in view["ready_problems"]
    with pytest.raises(ValidationError, match="first stop"):
        feeders.add_stop(
            line_store, ACTOR, "F2", name="Midway", offset_minutes=5, on=ON
        )
    feeders.add_stop(
        line_store, ACTOR, "F2", name="Bexhill pier", offset_minutes=0, on=ON
    )
    with pytest.raises(ValidationError, match="strictly increase"):
        feeders.add_stop(
            line_store, ACTOR, "F2", name="Backwards", offset_minutes=0, on=ON
        )
    with pytest.raises(ConflictError, match="already has a stop"):
        feeders.add_stop(
            line_store, ACTOR, "F2", name="bexhill pier", offset_minutes=5, on=ON
        )
    with pytest.raises(ValidationError, match="beyond the scheduled"):
        feeders.add_stop(
            line_store, ACTOR, "F2", name="Too far", offset_minutes=21, on=ON
        )
    with pytest.raises(ValidationError, match="full scheduled offset"):
        feeders.add_stop(
            line_store,
            ACTOR,
            "F2",
            name="Nearly",
            offset_minutes=19,
            at_station=True,
            on=ON,
        )
    with pytest.raises(ValidationError, match="mark it at_station"):
        feeders.add_stop(
            line_store, ACTOR, "F2", name="Station-ish", offset_minutes=20, on=ON
        )
    feeders.add_stop(
        line_store,
        ACTOR,
        "F2",
        name="Bexhill Road station",
        offset_minutes=20,
        at_station=True,
        on=ON,
    )
    view = feeders.show_route(line_store, "F2", on=ON)
    assert view["ready_problems"] == ["mainline link has no interchange stop"]
    with pytest.raises(ConflictError, match="not ready"):
        feeders.schedule_trip(
            line_store, ACTOR, "F2", trip_date=TRIP_DAY, depart_min=540, on=ON
        )
    # Removing the last stop un-readies the route again.
    view = feeders.remove_last_stop(line_store, ACTOR, "F2", on=ON)
    assert view["stop_count"] == 1
    assert "no station stop" in view["ready_problems"]


def test_route_status_gates(line_store: Store):
    setup_world(line_store)
    trip = schedule(line_store)
    with pytest.raises(ConflictError, match="future trips"):
        feeders.set_route_status(
            line_store, ACTOR, "F1", "retired", reason="done", on=ON
        )
    with pytest.raises(ConflictError, match="future trips"):
        feeders.remove_last_stop(line_store, ACTOR, "F1", on=ON)
    # Suspended routes keep existing trips but take no new ones.
    feeders.set_route_status(
        line_store, ACTOR, "F1", "suspended", reason="roadworks", on=ON
    )
    with pytest.raises(ConflictError, match="suspended"):
        schedule(line_store, depart_min=700)
    assert feeders.show_trip(line_store, trip["code"])["status"] == "scheduled"
    with pytest.raises(TransitionError, match="already suspended"):
        feeders.set_route_status(
            line_store, ACTOR, "F1", "suspended", reason="again", on=ON
        )
    feeders.set_route_status(
        line_store, ACTOR, "F1", "active", reason="road reopened", on=ON
    )
    feeders.cancel_trip(line_store, ACTOR, trip["code"], reason="no demand")
    view = feeders.set_route_status(
        line_store, ACTOR, "F1", "retired", reason="contract ended", on=ON
    )
    assert view["status"] == "retired"
    with pytest.raises(ConflictError, match="retired"):
        feeders.add_stop(line_store, ACTOR, "F1", name="Late", offset_minutes=31, on=ON)
    rows = feeders.list_routes(line_store, status="retired", on=ON)
    assert [r["code"] for r in rows] == ["F1"]
    with pytest.raises(ValidationError, match="route status"):
        feeders.list_routes(line_store, status="dormant", on=ON)


def test_bus_rules(line_store: Store):
    setup_world(line_store)
    view = feeders.show_bus(line_store, "ab12 cde", on=ON)
    assert view["code"] == "FBS0001"
    assert view["accessible"] is True
    assert view["documents_valid"] is True
    with pytest.raises(ConflictError, match="already exists"):
        feeders.add_bus(
            line_store,
            ACTOR,
            registration="AB12  CDE",
            seats=10,
            test_expires_on=PAPERS,
            insurance_expires_on=PAPERS,
            on=ON,
        )
    with pytest.raises(ValidationError, match="registration"):
        feeders.add_bus(
            line_store,
            ACTOR,
            registration="!!",
            seats=10,
            test_expires_on=PAPERS,
            insurance_expires_on=PAPERS,
            on=ON,
        )
    with pytest.raises(ValidationError, match="step-free or carry a lift"):
        feeders.add_bus(
            line_store,
            ACTOR,
            registration="OLD1",
            seats=10,
            wheelchair_spaces=1,
            test_expires_on=PAPERS,
            insurance_expires_on=PAPERS,
            on=ON,
        )
    with pytest.raises(ValidationError, match="fewer than the seats"):
        feeders.add_bus(
            line_store,
            ACTOR,
            registration="OLD2",
            seats=4,
            wheelchair_spaces=4,
            step_free=True,
            test_expires_on=PAPERS,
            insurance_expires_on=PAPERS,
            on=ON,
        )
    # Renewals extend, never shorten.
    view = feeders.renew_bus_documents(
        line_store, ACTOR, "FBS0001", test_expires_on=date(2028, 6, 1), on=ON
    )
    assert view["test_expires_on"] == "2028-06-01"
    with pytest.raises(ValidationError, match="does not extend"):
        feeders.renew_bus_documents(
            line_store,
            ACTOR,
            "FBS0001",
            test_expires_on=date(2028, 1, 1),
            on=ON,
        )
    with pytest.raises(ValidationError, match="give a new"):
        feeders.renew_bus_documents(line_store, ACTOR, "FBS0001", on=ON)
    rows = feeders.list_buses(line_store, accessible_only=True, on=ON)
    assert len(rows) == 2
    # Off the road is refused while future trips are booked on it.
    schedule(line_store)
    with pytest.raises(ConflictError, match="future trips"):
        feeders.set_bus_status(
            line_store, ACTOR, "FBS0001", "off_road", reason="gearbox", on=ON
        )
    view = feeders.set_bus_status(
        line_store, ACTOR, "FBS0002", "off_road", reason="gearbox", on=ON
    )
    assert view["status"] == "off_road"
    with pytest.raises(TransitionError):
        feeders.set_bus_status(
            line_store, ACTOR, "FBS0002", "off_road", reason="again", on=ON
        )


def test_driver_rules(line_store: Store):
    setup_world(line_store)
    view = feeders.show_driver(line_store, "DRV01", on=ON)
    assert view["code"] == "FDR0001"
    assert view["name"] == "Dana Driver"
    assert view["max_driving_minutes"] == 540
    with pytest.raises(ConflictError, match="already a feeder driver"):
        feeders.add_driver(
            line_store,
            ACTOR,
            "DRV01",
            licence_category="D",
            licence_expires_on=PAPERS,
            medical_expires_on=PAPERS,
            on=ON,
        )
    crew.add_person(line_store, ACTOR, code="LEFT1", name="Left Early")
    crew.set_person_status(line_store, ACTOR, "LEFT1", "left")
    with pytest.raises(ConflictError, match="not active"):
        feeders.add_driver(
            line_store,
            ACTOR,
            "LEFT1",
            licence_category="D",
            licence_expires_on=PAPERS,
            medical_expires_on=PAPERS,
            on=ON,
        )
    with pytest.raises(ValidationError, match="licence_category"):
        feeders.add_driver(
            line_store,
            ACTOR,
            "DRV02",
            licence_category="B",
            licence_expires_on=PAPERS,
            medical_expires_on=PAPERS,
            on=ON,
        )
    # D1 upgrades to D; D never downgrades.
    view = feeders.renew_driver_documents(
        line_store, ACTOR, "FDR0002", licence_category="D", on=ON
    )
    assert view["licence_category"] == "D"
    with pytest.raises(ValidationError, match="downgraded"):
        feeders.renew_driver_documents(
            line_store, ACTOR, "FDR0002", licence_category="D1", on=ON
        )
    view = feeders.renew_driver_documents(
        line_store, ACTOR, "FDR0001", medical_expires_on=date(2028, 1, 1), on=ON
    )
    assert view["medical_expires_on"] == "2028-01-01"
    # Suspension is refused with future trips booked.
    schedule(line_store)
    with pytest.raises(ConflictError, match="future trips"):
        feeders.set_driver_status(
            line_store, ACTOR, "FDR0001", "suspended", reason="rest", on=ON
        )
    view = feeders.set_driver_status(
        line_store, ACTOR, "FDR0002", "suspended", reason="holiday", on=ON
    )
    assert view["status"] == "suspended"
    rows = feeders.list_drivers(line_store, status="active", on=ON)
    assert [r["code"] for r in rows] == ["FDR0001"]


def test_assignment_gates(line_store: Store):
    setup_world(line_store)
    trip = schedule(line_store)
    assert trip["arrive_min"] == 570
    assert trip["origin"] == "Milltown"
    assert trip["destination"] == "ALP"
    # Same bus overlapping, then inside the turnaround.
    with pytest.raises(ConflictError, match="already on trip"):
        schedule(line_store, depart_min=560, driver_ref="FDR0002")
    with pytest.raises(ConflictError, match="turnaround"):
        schedule(line_store, depart_min=575, driver_ref="FDR0002")
    # Same driver overlapping on the other bus, then inside their rest.
    with pytest.raises(ConflictError, match="already on trip"):
        schedule(line_store, depart_min=560, bus_ref="XY99 ZZZ")
    with pytest.raises(ConflictError, match="minutes rest"):
        schedule(line_store, depart_min=590, bus_ref="XY99 ZZZ")
    # D1 driver (FDR0002, before any upgrade here) cannot take 20 seats.
    with pytest.raises(ConflictError, match="D1"):
        schedule(line_store, depart_min=700, driver_ref="FDR0002")
    ok = schedule(line_store, depart_min=700, bus_ref="XY99 ZZZ", driver_ref="FDR0002")
    assert ok["bus_registration"] == "XY99 ZZZ"
    # Past trips and after-midnight arrivals are refused.
    with pytest.raises(ValidationError, match="scheduled ahead"):
        schedule(line_store, trip_date=date(2026, 5, 1))
    with pytest.raises(ValidationError, match="after midnight"):
        schedule(line_store, depart_min=1420, bus_ref=None, driver_ref=None)
    # Unassigned trips schedule fine but cannot board or take bookings.
    bare = schedule(line_store, depart_min=800, bus_ref=None, driver_ref=None)
    with pytest.raises(ConflictError, match="no bus assigned"):
        feeders.book_passengers(line_store, ACTOR, bare["code"], passenger_name="Early")
    with pytest.raises(ConflictError, match="needs a bus and a driver"):
        feeders.start_boarding(line_store, ACTOR, bare["code"])
    with pytest.raises(ValidationError, match="give a bus"):
        feeders.assign_trip(line_store, ACTOR, bare["code"])
    view = feeders.assign_trip(
        line_store,
        ACTOR,
        bare["code"],
        bus_ref="AB12 CDE",
        driver_ref="FDR0001",
    )
    assert view["driver"] == "FDR0001"


def test_expired_papers_block_assignment(line_store: Store):
    setup_world(line_store)
    feeders.add_bus(
        line_store,
        ACTOR,
        registration="EXP1",
        seats=10,
        test_expires_on=date(2026, 6, 5),
        insurance_expires_on=PAPERS,
        on=ON,
    )
    with pytest.raises(ConflictError, match="test expired"):
        schedule(line_store, bus_ref="EXP1")
    # Expiry on the trip date itself is still valid.
    feeders.renew_bus_documents(
        line_store, ACTOR, "EXP1", test_expires_on=TRIP_DAY, on=ON
    )
    assert schedule(line_store, bus_ref="EXP1")["status"] == "scheduled"
    feeders.add_bus(
        line_store,
        ACTOR,
        registration="EXP2",
        seats=10,
        test_expires_on=PAPERS,
        insurance_expires_on=date(2026, 6, 1),
        on=ON,
    )
    with pytest.raises(ConflictError, match="insurance expired"):
        schedule(line_store, depart_min=700, bus_ref="EXP2")
    crew.add_person(line_store, ACTOR, code="DRV03", name="Old Licence")
    feeders.add_driver(
        line_store,
        ACTOR,
        "DRV03",
        licence_category="D",
        licence_expires_on=date(2026, 6, 1),
        medical_expires_on=PAPERS,
        on=ON,
    )
    with pytest.raises(ConflictError, match="licence expired"):
        schedule(line_store, depart_min=800, driver_ref="FDR0003")
    crew.add_person(line_store, ACTOR, code="DRV04", name="Old Medical")
    feeders.add_driver(
        line_store,
        ACTOR,
        "DRV04",
        licence_category="D",
        licence_expires_on=PAPERS,
        medical_expires_on=date(2026, 6, 1),
        on=ON,
    )
    with pytest.raises(ConflictError, match="medical expired"):
        schedule(line_store, depart_min=800, driver_ref="FDR0004")
    # Off-road bus and suspended driver are refused too.
    feeders.set_bus_status(
        line_store, ACTOR, "XY99 ZZZ", "off_road", reason="brakes", on=ON
    )
    with pytest.raises(ConflictError, match="off_road"):
        schedule(line_store, depart_min=900, bus_ref="XY99 ZZZ")
    feeders.set_driver_status(
        line_store, ACTOR, "FDR0002", "suspended", reason="rest", on=ON
    )
    with pytest.raises(ConflictError, match="suspended"):
        schedule(line_store, depart_min=900, bus_ref=None, driver_ref="FDR0002")


def test_driver_hours_cap_and_day(line_store: Store):
    setup_world(line_store)
    crew.add_person(line_store, ACTOR, code="DRV09", name="Part Timer")
    feeders.add_driver(
        line_store,
        ACTOR,
        "DRV09",
        licence_category="D",
        licence_expires_on=PAPERS,
        medical_expires_on=PAPERS,
        max_driving_minutes=60,
        min_rest_minutes=15,
        on=ON,
    )
    schedule(line_store, depart_min=540, driver_ref="FDR0003")
    schedule(line_store, depart_min=600, driver_ref="FDR0003")
    with pytest.raises(ConflictError, match="daily cap"):
        schedule(line_store, depart_min=660, driver_ref="FDR0003")
    day = feeders.driver_day(line_store, "FDR0003", on_date=TRIP_DAY)
    assert day["driving_minutes"] == 60
    assert day["driving_headroom_minutes"] == 0
    assert day["rest_gaps_minutes"] == [30]
    assert day["shortest_rest_minutes"] == 30
    assert day["trip_count"] == 2


def test_train_connections(line_store: Store):
    setup_world(line_store)
    ready_passenger(line_store)
    trains.plan_service(
        line_store,
        ACTOR,
        code="2A01",
        service_date=TRIP_DAY,
        formation_ref="SET-A",
        from_station="ALP",
        to_station="CIN",
        depart_min=585,
        arrive_min=645,
    )
    # Bus arrives 570, train leaves 585: a 15 minute connection.
    trip = schedule(line_store, service_ref="2A01")
    assert trip["service"] == "2A01"
    assert trip["connection_minutes"] == 15
    assert trip["connection_status"] == "ok"
    # Five minutes is not a connection.
    with pytest.raises(ConflictError, match="at least 10"):
        schedule(
            line_store,
            depart_min=550,
            bus_ref=None,
            driver_ref=None,
            service_ref="2A01",
        )
    # Three hours is not an advertised connection either.
    with pytest.raises(ConflictError, match="maximum"):
        schedule(
            line_store,
            depart_min=360,
            bus_ref=None,
            driver_ref=None,
            service_ref="2A01",
        )
    # Wrong side of the journey: this train departs ALP, so a
    # from_station bus cannot connect out of it.
    with pytest.raises(ConflictError, match="does not arrive"):
        schedule(
            line_store,
            depart_min=620,
            direction="from_station",
            bus_ref=None,
            driver_ref=None,
            service_ref="2A01",
        )
    # The return working arrives ALP 12:00; bus out at 12:15 connects.
    trains.plan_service(
        line_store,
        ACTOR,
        code="2A02",
        service_date=TRIP_DAY,
        formation_ref="SET-A",
        from_station="CIN",
        to_station="ALP",
        depart_min=660,
        arrive_min=720,
    )
    out = schedule(
        line_store,
        depart_min=735,
        direction="from_station",
        bus_ref=None,
        driver_ref=None,
        service_ref="2A02",
    )
    assert out["connection_minutes"] == 15
    assert out["origin"] == "ALP"
    assert out["destination"] == "Milltown"
    # A service on another date does not resolve for this trip date.
    with pytest.raises(NotFoundError):
        schedule(
            line_store,
            depart_min=900,
            bus_ref=None,
            driver_ref=None,
            service_ref="2A01",
            trip_date=date(2026, 6, 7),
        )


def test_trip_lifecycle_and_delay(line_store: Store):
    setup_world(line_store)
    trip = schedule(line_store)
    with pytest.raises(TransitionError, match="cannot go from scheduled"):
        feeders.depart_trip(line_store, ACTOR, trip["code"])
    with pytest.raises(TransitionError):
        feeders.arrive_trip(line_store, ACTOR, trip["code"])
    with pytest.raises(ValidationError, match="boarding cannot start after"):
        feeders.start_boarding(line_store, ACTOR, trip["code"], at_min=545)
    view = feeders.start_boarding(line_store, ACTOR, trip["code"], at_min=530)
    assert view["status"] == "boarding"
    with pytest.raises(ValidationError, match="before boarding started"):
        feeders.depart_trip(line_store, ACTOR, trip["code"], at_min=525)
    view = feeders.depart_trip(line_store, ACTOR, trip["code"], at_min=548)
    assert view["departure_delay_minutes"] == 8
    with pytest.raises(TransitionError):
        feeders.cancel_trip(line_store, ACTOR, trip["code"], reason="late")
    with pytest.raises(ValidationError, match="before the actual departure"):
        feeders.arrive_trip(line_store, ACTOR, trip["code"], at_min=540)
    view = feeders.arrive_trip(line_store, ACTOR, trip["code"], at_min=583)
    assert view["status"] == "arrived"
    assert view["arrival_delay_minutes"] == 13
    with pytest.raises(TransitionError):
        feeders.start_boarding(line_store, ACTOR, trip["code"])


def test_bookings_capacity_and_fares(line_store: Store):
    setup_world(line_store)
    trip = schedule(line_store)
    booking = feeders.book_passengers(
        line_store,
        ACTOR,
        trip["code"],
        passenger_name="The Hart family",
        party_size=4,
        wheelchair_spaces=1,
        paid=True,
        payment_method="card",
    )
    assert booking["fare_per_passenger_cents"] == 500
    assert booking["fare_cents"] == 2000
    assert booking["fare"] == "$20.00"
    child = feeders.book_passengers(
        line_store,
        ACTOR,
        trip["code"],
        passenger_name="Young Hart",
        fare_class="child",
    )
    assert child["fare_cents"] == 250
    assert child["paid"] is False
    view = feeders.show_trip(line_store, trip["code"])
    assert view["booked_passengers"] == 5
    assert view["free_seats"] == 15
    assert view["load_factor_percent"] == 25.0
    assert view["revenue_cents"] == 2000
    assert view["unpaid_cents"] == 250
    # Wheelchair spaces are their own capacity.
    with pytest.raises(ConflictError, match="wheelchair spaces"):
        feeders.book_passengers(
            line_store,
            ACTOR,
            trip["code"],
            passenger_name="Group",
            party_size=3,
            wheelchair_spaces=2,
        )
    with pytest.raises(ValidationError, match="exceed the party size"):
        feeders.book_passengers(
            line_store,
            ACTOR,
            trip["code"],
            passenger_name="Odd",
            party_size=1,
            wheelchair_spaces=2,
        )
    # Fill the bus exactly, then one more does not fit.
    feeders.book_passengers(
        line_store,
        ACTOR,
        trip["code"],
        passenger_name="School party",
        party_size=15,
    )
    with pytest.raises(ConflictError, match="free seats"):
        feeders.book_passengers(
            line_store, ACTOR, trip["code"], passenger_name="One more"
        )
    # Cancelling frees capacity again.
    feeders.cancel_booking(line_store, ACTOR, child["code"], reason="changed plans")
    view = feeders.show_trip(line_store, trip["code"])
    assert view["free_seats"] == 1
    assert (
        feeders.book_passengers(
            line_store, ACTOR, trip["code"], passenger_name="One more"
        )["status"]
        == "booked"
    )
    # Payment rules.
    with pytest.raises(ValidationError, match="payment_method"):
        feeders.book_passengers(
            line_store, ACTOR, trip["code"], passenger_name="X", paid=True
        )
    with pytest.raises(ValidationError, match="unpaid booking"):
        feeders.book_passengers(
            line_store,
            ACTOR,
            trip["code"],
            passenger_name="X",
            payment_method="cash",
        )
    unpaid = feeders.list_bookings(line_store, unpaid_only=True)
    assert unpaid and all(not b["paid"] for b in unpaid)
    paid = feeders.pay_booking(
        line_store, ACTOR, unpaid[0]["code"], payment_method="cash"
    )
    assert paid["paid"] is True
    with pytest.raises(ConflictError, match="already paid"):
        feeders.pay_booking(line_store, ACTOR, unpaid[0]["code"], payment_method="cash")


def test_booking_checkin_noshow_and_trip_cancel(line_store: Store):
    setup_world(line_store)
    trip = schedule(line_store)
    first = feeders.book_passengers(
        line_store,
        ACTOR,
        trip["code"],
        passenger_name="Present",
        party_size=2,
        paid=True,
        payment_method="card",
    )
    second = feeders.book_passengers(
        line_store,
        ACTOR,
        trip["code"],
        passenger_name="Absent",
        party_size=3,
        paid=True,
        payment_method="cash",
    )
    with pytest.raises(ConflictError, match="while boarding"):
        feeders.check_in_booking(line_store, ACTOR, first["code"])
    with pytest.raises(ConflictError, match="after departure"):
        feeders.mark_no_show(line_store, ACTOR, second["code"])
    feeders.start_boarding(line_store, ACTOR, trip["code"], at_min=530)
    feeders.check_in_booking(line_store, ACTOR, first["code"])
    view = feeders.show_trip(line_store, trip["code"])
    assert view["checked_in_passengers"] == 2
    assert view["booked_passengers"] == 5
    feeders.depart_trip(line_store, ACTOR, trip["code"], at_min=541)
    with pytest.raises(ConflictError, match="bookings close"):
        feeders.book_passengers(
            line_store, ACTOR, trip["code"], passenger_name="Too late"
        )
    with pytest.raises(ConflictError, match="after departure"):
        feeders.cancel_booking(line_store, ACTOR, second["code"])
    feeders.mark_no_show(line_store, ACTOR, second["code"])
    view = feeders.show_trip(line_store, trip["code"])
    assert view["no_show_passengers"] == 3
    assert view["booked_passengers"] == 2
    feeders.arrive_trip(line_store, ACTOR, trip["code"], at_min=572)
    # Cancelling a trip cancels live bookings; paid money is refund due.
    other = schedule(line_store, depart_min=700)
    feeders.book_passengers(
        line_store,
        ACTOR,
        other["code"],
        passenger_name="Refunded",
        party_size=2,
        paid=True,
        payment_method="card",
    )
    feeders.book_passengers(line_store, ACTOR, other["code"], passenger_name="Unpaid")
    view = feeders.cancel_trip(line_store, ACTOR, other["code"], reason="bus failed")
    assert view["status"] == "cancelled"
    assert view["refunds_due_cents"] == 1000
    rows = feeders.list_bookings(line_store, trip_ref=other["code"])
    assert {r["status"] for r in rows} == {"cancelled"}
    assert rows[0]["refund_due_cents"] == 1000


def test_disruption_and_swap(line_store: Store):
    setup_world(line_store)
    trip = schedule(line_store)
    feeders.book_passengers(
        line_store,
        ACTOR,
        trip["code"],
        passenger_name="Party",
        party_size=15,
        wheelchair_spaces=2,
    )
    with pytest.raises(ConflictError, match="not disrupted"):
        feeders.swap_bus(line_store, ACTOR, trip["code"], "XY99 ZZZ", reason="swap")
    view = feeders.mark_disrupted(
        line_store, ACTOR, trip["code"], reason="engine fault"
    )
    assert view["disrupted"] is True
    with pytest.raises(ConflictError, match="already disrupted"):
        feeders.mark_disrupted(line_store, ACTOR, trip["code"], reason="again")
    # The 12-seat spare cannot take 15 booked passengers.
    with pytest.raises(ConflictError, match="already booked"):
        feeders.swap_bus(
            line_store, ACTOR, trip["code"], "XY99 ZZZ", reason="spare bus"
        )
    with pytest.raises(ConflictError, match="already on trip"):
        feeders.swap_bus(line_store, ACTOR, trip["code"], "AB12 CDE", reason="same bus")
    feeders.add_bus(
        line_store,
        ACTOR,
        registration="BIG1",
        seats=30,
        wheelchair_spaces=2,
        step_free=True,
        test_expires_on=PAPERS,
        insurance_expires_on=PAPERS,
        on=ON,
    )
    view = feeders.swap_bus(line_store, ACTOR, trip["code"], "BIG1", reason="spare bus")
    assert view["bus_registration"] == "BIG1"
    assert view["replacement_count"] == 1
    assert view["free_seats"] == 15
    view = feeders.clear_disruption(line_store, ACTOR, trip["code"])
    assert view["disrupted"] is False
    with pytest.raises(ConflictError, match="not disrupted"):
        feeders.clear_disruption(line_store, ACTOR, trip["code"])
    rows = feeders.list_trips(line_store, disrupted_only=True)
    assert rows == []


def test_revenue_expiring_and_report(line_store: Store):
    setup_world(line_store)
    trip = schedule(line_store)
    feeders.book_passengers(
        line_store,
        ACTOR,
        trip["code"],
        passenger_name="Paid party",
        party_size=10,
        paid=True,
        payment_method="card",
    )
    feeders.book_passengers(
        line_store,
        ACTOR,
        trip["code"],
        passenger_name="Unpaid",
        party_size=2,
    )
    later = schedule(
        line_store, depart_min=700, bus_ref="XY99 ZZZ", driver_ref="FDR0002"
    )
    feeders.book_passengers(
        line_store,
        ACTOR,
        later["code"],
        passenger_name="Minibus party",
        party_size=6,
        paid=True,
        payment_method="cash",
    )
    summary = feeders.revenue_summary(line_store, from_date=TRIP_DAY, to_date=TRIP_DAY)
    assert len(summary["rows"]) == 1
    row = summary["rows"][0]
    assert row["trips"] == 2
    assert row["seats_offered"] == 32
    assert row["booked_passengers"] == 18
    assert row["load_factor_percent"] == 56.2
    assert row["revenue_cents"] == 10 * 500 + 6 * 500
    assert row["unpaid_cents"] == 1000
    assert summary["totals"]["revenue"] == "$80.00"
    with pytest.raises(ValidationError, match="before from_date"):
        feeders.revenue_summary(line_store, from_date=TRIP_DAY, to_date=ON)
    # Papers due inside the window, overdue first by date.
    feeders.add_bus(
        line_store,
        ACTOR,
        registration="DUE1",
        seats=10,
        test_expires_on=date(2026, 6, 20),
        insurance_expires_on=date(2026, 5, 1),
        on=ON,
    )
    docs = feeders.expiring_documents(line_store, on=ON, within_days=30)
    assert docs[0]["document"] == "bus_insurance"
    assert docs[0]["overdue"] is True
    assert any(d["document"] == "bus_test" for d in docs)
    report = feeders.report(line_store, on=TRIP_DAY)
    assert report["routes"] == 1
    assert report["trips_today"] == 2
    assert report["booked_passengers_today"] == 18
    assert report["revenue_today_cents"] == 8000
    assert report["documents_overdue"] >= 1
    assert report["unassigned_upcoming"] == []
    bare = schedule(line_store, depart_min=900, bus_ref=None, driver_ref=None)
    report = feeders.report(line_store, on=TRIP_DAY)
    assert report["unassigned_upcoming"] == [bare["code"]]


def test_actor_required_and_unknown_refs(line_store: Store):
    setup_world(line_store)
    with pytest.raises(ValidationError, match="actor"):
        feeders.add_route(
            line_store,
            None,
            code="F7",
            name="X",
            station_ref="ALP",
            terminus_town="Y",
            distance_m=5_000,
            scheduled_minutes=15,
            on=ON,
        )
    with pytest.raises(NotFoundError, match="feeder route"):
        feeders.show_route(line_store, "NOPE", on=ON)
    with pytest.raises(NotFoundError, match="feeder bus"):
        feeders.show_bus(line_store, "NOPE", on=ON)
    with pytest.raises(NotFoundError, match="feeder trip"):
        feeders.show_trip(line_store, "FTP9999")
    with pytest.raises(ValidationError, match="trip status"):
        feeders.list_trips(line_store, status="flying")
