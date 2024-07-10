"""Heritage bus feeder services: routes, buses, drivers and trips.

Feeder buses connect the railway's stations to the towns and mainline
interchanges its passengers actually come from.  A route runs from a
home station to a terminus town over a fixed distance in a scheduled
number of minutes; its stops are recorded as minute offsets from the
terminus, strictly increasing towards the station, so the timetable
of any trip is derived from one departure time and the stop pattern
rather than asserted stop by stop.  A route is only ready to carry
trips once it has a terminus stop at offset zero and a station stop
at the full scheduled offset (a mainline link also needs an
interchange stop), and it cannot retire while future trips are still
scheduled on it.  A suspended route keeps its existing trips but
takes no new ones.

Buses carry seats and wheelchair spaces, a step-free or lift flag,
and test and insurance expiry dates; a bus whose papers are out of
date on the trip date, or which is off the road, cannot be assigned.
Drivers are people on the crew roster with a bus licence record on
top: licence category and expiry, medical expiry, a daily driving
cap and a minimum rest between trips.  A D1 licence covers minibuses
of up to sixteen seats; anything larger needs a full D.  No bus or
driver may be on two overlapping trips, a bus needs a turnaround
between trips, and a driver's rest and daily driving cap are checked
inside the same transaction as the assignment.

A trip is one dated run in one direction, optionally tied to a train
service it is meant to connect with.  Towards the station the bus
must arrive at least the minimum connection time before the train
leaves the home station; away from the station it must leave at
least that long after the train arrives.  Impossible connections are
refused at scheduling, and the connection state is re-derived at
read time so a later-cancelled train shows up as a broken
connection.  Trips run scheduled, boarding, departed, arrived, or
cancelled with a reason; actual departure and arrival are recorded
and delay is derived, never stored.  A disrupted trip can swap its
bus, but the replacement passes exactly the same gates -- papers,
overlap, turnaround, licence against seats, and room for everyone
already booked.

Passenger bookings freeze their fare at booking time: a base by
route kind, a distance band charge, and a fare-class fraction,
rounded up to the nearest five cents.  Booked passengers may not
exceed the assigned bus's seats, nor wheelchair bookings its spaces,
checked inside the booking transaction; cancelling frees the space.
Check-in happens while boarding, no-shows are only marked once the
bus has actually left, and cancelling a trip cancels its live
bookings and leaves the paid total standing as refunds due.  Load
factors, revenue by route and date, expiring documents and the
summary report are all derived from the same rows.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .trains import get_service
from .values import (
    format_km,
    format_money,
    format_time,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int
ROUTE_KINDS = ("town_link", "mainline_link", "park_and_ride", "event_shuttle")
ROUTE_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": ("active",),
}
BUS_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("off_road", "retired"),
    "off_road": ("active", "retired"),
    "retired": (),
}
DRIVER_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("suspended",),
    "suspended": ("active",),
}
LICENCE_CATEGORIES = ("D", "D1")
D1_MAX_SEATS = 16
DIRECTIONS = ("to_station", "from_station")
TRIP_STATUSES: dict[str, tuple[str, ...]] = {
    "scheduled": ("boarding", "cancelled"),
    "boarding": ("departed", "cancelled"),
    "departed": ("arrived",),
    "arrived": (),
    "cancelled": (),
}
LIVE_TRIP_STATUSES = ("scheduled", "boarding")
BOOKING_STATUSES: dict[str, tuple[str, ...]] = {
    "booked": ("checked_in", "no_show", "cancelled"),
    "checked_in": ("cancelled",),
    "no_show": (),
    "cancelled": (),
}
CAPACITY_BOOKING_STATUSES = ("booked", "checked_in")
FARE_CLASSES = ("adult", "concession", "child")
# Fare class as a fraction of the adult fare: (numerator, denominator).
FARE_FRACTIONS: dict[str, tuple[int, int]] = {
    "adult": (1, 1),
    "concession": (2, 3),
    "child": (1, 2),
}
PAYMENT_METHODS = ("card", "cash", "voucher", "pass")
# Adult base fare in cents by route kind, before distance bands.
BASE_FARE_CENTS: dict[str, int] = {
    "town_link": 250,
    "mainline_link": 400,
    "park_and_ride": 200,
    "event_shuttle": 500,
}
INCLUDED_DISTANCE_M = 5_000
BAND_DISTANCE_M = 5_000
BAND_FARE_CENTS = 50
FARE_ROUNDING_CENTS = 5
MIN_CONNECTION_MINUTES = 10
MAX_CONNECTION_MINUTES = 180
BUS_TURNAROUND_MINUTES = 10
DEFAULT_MAX_DRIVING_MINUTES = 9 * 60
DEFAULT_MIN_REST_MINUTES = 30
MIN_AVG_SPEED_KMH = 8.0
MAX_AVG_SPEED_KMH = 70.0
EXPIRY_WINDOW_DAYS = 30
UPCOMING_WINDOW_DAYS = 7
_REGISTRATION_RE = re.compile(r"^[A-Z0-9][A-Z0-9 -]{1,11}$")


def fare_cents(kind: str, distance_m: int, fare_class: str = "adult") -> int:
    """One passenger's fare: kind base plus distance bands, by class.

    The first five kilometres ride on the base fare; every further
    started five kilometres adds one band charge.  Concessions pay
    two thirds and children half, rounded up to the nearest five
    cents so the till never has to make odd change.
    """
    require_choice(kind, ROUTE_KINDS, "route kind")
    require_choice(fare_class, FARE_CLASSES, "fare_class")
    distance_m = require_int_range(distance_m, what="distance_m", low=100, high=200_000)
    extra = max(0, distance_m - INCLUDED_DISTANCE_M)
    bands = -(-extra // BAND_DISTANCE_M)
    adult = BASE_FARE_CENTS[kind] + bands * BAND_FARE_CENTS
    numerator, denominator = FARE_FRACTIONS[fare_class]
    raw = -(-adult * numerator // denominator)
    return -(-raw // FARE_ROUNDING_CENTS) * FARE_ROUNDING_CENTS


def average_speed_kmh(distance_m: int, scheduled_minutes: int) -> float:
    """Implied average speed of a route, one decimal place."""
    if scheduled_minutes <= 0:
        raise ValidationError("scheduled_minutes must be positive")
    return round(distance_m / 1000.0 / (scheduled_minutes / 60.0), 1)


def normalize_registration(text: str) -> str:
    """Bus registrations compare without case or spacing surprises."""
    value = " ".join(text.strip().upper().split()) if isinstance(text, str) else ""
    if not _REGISTRATION_RE.match(value):
        raise ValidationError(
            f"invalid registration: {text!r} (2-12 letters, digits, spaces, hyphens)"
        )
    return value


def _get(store: Store, table: str, ref: Ref, what: str) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {what}: {ref!r}")
    return row


def get_route(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "feeders_routes", ref, "feeder route")


def get_bus(store: Store, ref: Ref) -> dict[str, Any]:
    """A bus by code, id, or registration plate."""
    if isinstance(ref, str):
        row = store.one(
            "SELECT * FROM feeders_buses WHERE registration = ?",
            (" ".join(ref.strip().upper().split()),),
        )
        if row is not None:
            return row
    return _get(store, "feeders_buses", ref, "feeder bus")


def get_driver(store: Store, ref: Ref) -> dict[str, Any]:
    """A driver by code, id, or the person's crew code."""
    if isinstance(ref, str):
        row = store.one(
            "SELECT d.* FROM feeders_drivers d JOIN people p ON p.id = d.person_id"
            " WHERE p.code = ?",
            (ref.strip().upper(),),
        )
        if row is not None:
            return row
    return _get(store, "feeders_drivers", ref, "feeder driver")


def get_trip(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "feeders_trips", ref, "feeder trip")


def get_booking(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "feeders_bookings", ref, "feeder booking")


def _stops(store: Store, route_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM feeders_stops WHERE route_id = ? ORDER BY sequence",
        (route_id,),
    )


def _route_problems(store: Store, route: dict[str, Any]) -> list[str]:
    """Why a route cannot take trips yet; empty means ready."""
    problems: list[str] = []
    stops = _stops(store, int(route["id"]))
    if not stops or int(stops[0]["offset_minutes"]) != 0:
        problems.append("no terminus stop at offset 0")
    station_stops = [s for s in stops if s["at_station"]]
    if not station_stops:
        problems.append("no station stop")
    elif int(station_stops[0]["offset_minutes"]) != int(route["scheduled_minutes"]):
        problems.append("station stop is not at the full scheduled offset")
    if route["kind"] == "mainline_link" and not any(s["interchange"] for s in stops):
        problems.append("mainline link has no interchange stop")
    return problems


def _future_trips(
    store: Store, column: str, entity_id: int, on: date
) -> list[dict[str, Any]]:
    return store.all(
        f"SELECT * FROM feeders_trips WHERE {column} = ?"  # noqa: S608
        " AND status IN ('scheduled', 'boarding') AND trip_date >= ?"
        " ORDER BY trip_date, depart_min",
        (entity_id, on.isoformat()),
    )


def _route_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    stops = _stops(store, int(row["id"]))
    problems = _route_problems(store, row)
    upcoming = _future_trips(store, "route_id", int(row["id"]), on)
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "status": row["status"],
        "home_station": get_station(store, int(row["station_id"]))["code"],
        "terminus_town": row["terminus_town"],
        "distance_m": row["distance_m"],
        "distance": format_km(int(row["distance_m"])),
        "scheduled_minutes": row["scheduled_minutes"],
        "average_speed_kmh": average_speed_kmh(
            int(row["distance_m"]), int(row["scheduled_minutes"])
        ),
        "adult_fare_cents": fare_cents(
            str(row["kind"]), int(row["distance_m"]), "adult"
        ),
        "concession_fare_cents": fare_cents(
            str(row["kind"]), int(row["distance_m"]), "concession"
        ),
        "child_fare_cents": fare_cents(
            str(row["kind"]), int(row["distance_m"]), "child"
        ),
        "stop_count": len(stops),
        "stops": [
            {
                "sequence": s["sequence"],
                "name": s["name"],
                "offset_minutes": s["offset_minutes"],
                "interchange": bool(s["interchange"]),
                "at_station": bool(s["at_station"]),
            }
            for s in stops
        ],
        "ready": not problems,
        "ready_problems": problems,
        "upcoming_trips": len(upcoming),
    }


def add_route(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    station_ref: Ref,
    terminus_town: str,
    distance_m: int,
    scheduled_minutes: int,
    kind: str = "town_link",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="route code")
    name = require_text(name, what="route name", max_len=120)
    terminus_town = require_text(terminus_town, what="terminus town", max_len=120)
    require_choice(kind, ROUTE_KINDS, "route kind")
    distance_m = require_int_range(distance_m, what="distance_m", low=100, high=200_000)
    scheduled_minutes = require_int_range(
        scheduled_minutes, what="scheduled_minutes", low=5, high=240
    )
    speed = average_speed_kmh(distance_m, scheduled_minutes)
    if not MIN_AVG_SPEED_KMH <= speed <= MAX_AVG_SPEED_KMH:
        raise ValidationError(
            f"implied average speed {speed}km/h is outside"
            f" {MIN_AVG_SPEED_KMH}-{MAX_AVG_SPEED_KMH}km/h;"
            " check the distance and scheduled minutes"
        )
    on = on or date.today()
    with store.write():
        station = get_station(store, station_ref)
        if store.one("SELECT id FROM feeders_routes WHERE code = ?", (code,)):
            raise ConflictError(f"feeder route {code} already exists")
        route_id = store.execute(
            "INSERT INTO feeders_routes (code, name, station_id, terminus_town,"
            " distance_m, scheduled_minutes, kind, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                name,
                station["id"],
                terminus_town,
                distance_m,
                scheduled_minutes,
                kind,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "feeders.route.add",
            "feeders_routes",
            route_id,
            {"code": code, "kind": kind, "station": station["code"]},
        )
        return _route_view(store, get_route(store, route_id), on)


def set_route_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="status reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_route(store, ref)
        check_transition("feeder route", str(row["status"]), status, ROUTE_STATUSES)
        if status == "retired":
            future = _future_trips(store, "route_id", int(row["id"]), on)
            if future:
                codes = ", ".join(
                    f"{t['code']} on {t['trip_date']}" for t in future[:5]
                )
                raise ConflictError(
                    f"route {row['code']} still has {len(future)} future"
                    f" trips ({codes}); cancel them before retiring it"
                )
        store.execute(
            "UPDATE feeders_routes SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "feeders.route.status",
            "feeders_routes",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _route_view(store, get_route(store, int(row["id"])), on)


def add_stop(
    store: Store,
    actor: str | None,
    route_ref: Ref,
    *,
    name: str,
    offset_minutes: int,
    interchange: bool = False,
    at_station: bool = False,
    on: date | None = None,
) -> dict[str, Any]:
    """Append a stop; offsets run from the terminus towards the station."""
    actor = require_actor(actor)
    name = require_text(name, what="stop name", max_len=120)
    offset_minutes = require_int_range(
        offset_minutes, what="offset_minutes", low=0, high=240
    )
    on = on or date.today()
    with store.write():
        route = get_route(store, route_ref)
        if route["status"] == "retired":
            raise ConflictError(f"route {route['code']} is retired")
        scheduled = int(route["scheduled_minutes"])
        if offset_minutes > scheduled:
            raise ValidationError(
                f"offset {offset_minutes} is beyond the scheduled"
                f" {scheduled} minutes of route {route['code']}"
            )
        stops = _stops(store, int(route["id"]))
        if not stops and offset_minutes != 0:
            raise ValidationError(
                "the first stop is the terminus and must sit at offset 0"
            )
        if stops and offset_minutes <= int(stops[-1]["offset_minutes"]):
            raise ValidationError(
                f"stop offsets must strictly increase towards the station;"
                f" last stop is at {stops[-1]['offset_minutes']}"
            )
        if any(str(s["name"]).lower() == name.lower() for s in stops):
            raise ConflictError(
                f"route {route['code']} already has a stop called {name!r}"
            )
        if at_station and offset_minutes != scheduled:
            raise ValidationError(
                "the station stop must sit at the full scheduled offset"
                f" ({scheduled} minutes)"
            )
        if offset_minutes == scheduled and not at_station:
            raise ValidationError(
                "a stop at the full scheduled offset is the station stop;"
                " mark it at_station"
            )
        if any(s["at_station"] for s in stops):
            raise ConflictError(
                f"route {route['code']} already ends at the station;"
                " no stop can follow it"
            )
        sequence = len(stops) + 1
        stop_id = store.execute(
            "INSERT INTO feeders_stops (route_id, sequence, name, offset_minutes,"
            " interchange, at_station, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                route["id"],
                sequence,
                name,
                offset_minutes,
                1 if interchange else 0,
                1 if at_station else 0,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "feeders.stop.add",
            "feeders_stops",
            stop_id,
            {"route": route["code"], "name": name, "offset_minutes": offset_minutes},
        )
        return _route_view(store, get_route(store, int(route["id"])), on)


def remove_last_stop(
    store: Store,
    actor: str | None,
    route_ref: Ref,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Take the last stop off again, while no future trip depends on it."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        route = get_route(store, route_ref)
        stops = _stops(store, int(route["id"]))
        if not stops:
            raise ConflictError(f"route {route['code']} has no stops to remove")
        future = _future_trips(store, "route_id", int(route["id"]), on)
        if future:
            raise ConflictError(
                f"route {route['code']} has {len(future)} future trips;"
                " its stops are frozen until they run or are cancelled"
            )
        last = stops[-1]
        store.execute("DELETE FROM feeders_stops WHERE id = ?", (last["id"],))
        store.audit(
            actor,
            "feeders.stop.remove",
            "feeders_stops",
            int(last["id"]),
            {"route": route["code"], "name": last["name"]},
        )
        return _route_view(store, get_route(store, int(route["id"])), on)


def list_routes(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    station_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(ROUTE_STATUSES), "route status")
    if kind is not None:
        require_choice(kind, ROUTE_KINDS, "route kind")
    sql = "SELECT * FROM feeders_routes WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if station_ref is not None:
        sql += " AND station_id = ?"
        params.append(get_station(store, station_ref)["id"])
    sql += " ORDER BY code"
    on = on or date.today()
    return [_route_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_route(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    return _route_view(store, get_route(store, ref), on or date.today())


def _days_until(expiry: str, on: date) -> int:
    return (date.fromisoformat(expiry) - on).days


def _bus_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    test_days = _days_until(str(row["test_expires_on"]), on)
    insurance_days = _days_until(str(row["insurance_expires_on"]), on)
    upcoming = _future_trips(store, "bus_id", int(row["id"]), on)
    return {
        "id": row["id"],
        "code": row["code"],
        "registration": row["registration"],
        "name": row["name"],
        "seats": row["seats"],
        "wheelchair_spaces": row["wheelchair_spaces"],
        "step_free": bool(row["step_free"]),
        "has_lift": bool(row["has_lift"]),
        "accessible": bool(row["step_free"] or row["has_lift"]),
        "status": row["status"],
        "test_expires_on": row["test_expires_on"],
        "insurance_expires_on": row["insurance_expires_on"],
        "test_days_left": test_days,
        "insurance_days_left": insurance_days,
        "documents_valid": test_days >= 0 and insurance_days >= 0,
        "documents_expiring_soon": (
            0 <= min(test_days, insurance_days) <= EXPIRY_WINDOW_DAYS
        ),
        "upcoming_trips": len(upcoming),
    }


def add_bus(
    store: Store,
    actor: str | None,
    *,
    registration: str,
    seats: int,
    test_expires_on: date,
    insurance_expires_on: date,
    name: str = "",
    wheelchair_spaces: int = 0,
    step_free: bool = False,
    has_lift: bool = False,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    registration = normalize_registration(registration)
    seats = require_int_range(seats, what="seats", low=4, high=80)
    wheelchair_spaces = require_int_range(
        wheelchair_spaces, what="wheelchair_spaces", low=0, high=6
    )
    if wheelchair_spaces >= seats:
        raise ValidationError("wheelchair spaces must be fewer than the seats")
    if wheelchair_spaces and not (step_free or has_lift):
        raise ValidationError(
            "a bus with wheelchair spaces must be step-free or carry a lift"
        )
    on = on or date.today()
    with store.write():
        if store.one(
            "SELECT id FROM feeders_buses WHERE registration = ?", (registration,)
        ):
            raise ConflictError(f"bus {registration} already exists")
        code = next_code(store, "feeders_buses", "FBS")
        try:
            bus_id = store.execute(
                "INSERT INTO feeders_buses (code, registration, name, seats,"
                " wheelchair_spaces, step_free, has_lift, test_expires_on,"
                " insurance_expires_on, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
                (
                    code,
                    registration,
                    name.strip()[:120],
                    seats,
                    wheelchair_spaces,
                    1 if step_free else 0,
                    1 if has_lift else 0,
                    test_expires_on.isoformat(),
                    insurance_expires_on.isoformat(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"bus {registration} already exists"
            ) from exc
        store.audit(
            actor,
            "feeders.bus.add",
            "feeders_buses",
            bus_id,
            {"code": code, "registration": registration, "seats": seats},
        )
        return _bus_view(store, get_bus(store, bus_id), on)


def set_bus_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="status reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_bus(store, ref)
        check_transition("feeder bus", str(row["status"]), status, BUS_STATUSES)
        if status in ("off_road", "retired"):
            future = _future_trips(store, "bus_id", int(row["id"]), on)
            if future:
                codes = ", ".join(
                    f"{t['code']} on {t['trip_date']}" for t in future[:5]
                )
                raise ConflictError(
                    f"bus {row['registration']} is booked on {len(future)}"
                    f" future trips ({codes}); swap or cancel them first"
                )
        store.execute(
            "UPDATE feeders_buses SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "feeders.bus.status",
            "feeders_buses",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _bus_view(store, get_bus(store, int(row["id"])), on)


def renew_bus_documents(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    test_expires_on: date | None = None,
    insurance_expires_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Record fresh test/insurance expiries; renewals never shorten."""
    actor = require_actor(actor)
    if test_expires_on is None and insurance_expires_on is None:
        raise ValidationError("give a new test and/or insurance expiry")
    on = on or date.today()
    with store.write():
        row = get_bus(store, ref)
        updates: dict[str, str] = {}
        for column, value in (
            ("test_expires_on", test_expires_on),
            ("insurance_expires_on", insurance_expires_on),
        ):
            if value is None:
                continue
            if value.isoformat() <= str(row[column]):
                raise ValidationError(
                    f"new {column} {value} does not extend the current"
                    f" {row[column]}"
                )
            updates[column] = value.isoformat()
        for column, new_value in updates.items():
            store.execute(
                f"UPDATE feeders_buses SET {column} = ? WHERE id = ?",  # noqa: S608
                (new_value, row["id"]),
            )
        store.audit(
            actor,
            "feeders.bus.renew",
            "feeders_buses",
            int(row["id"]),
            {"code": row["code"], **updates},
        )
        return _bus_view(store, get_bus(store, int(row["id"])), on)


def list_buses(
    store: Store,
    *,
    status: str | None = None,
    accessible_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(BUS_STATUSES), "bus status")
    sql = "SELECT * FROM feeders_buses WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if accessible_only:
        sql += " AND (step_free = 1 OR has_lift = 1)"
    sql += " ORDER BY registration"
    on = on or date.today()
    return [_bus_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_bus(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    return _bus_view(store, get_bus(store, ref), on or date.today())


def _driver_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    person = get_person(store, int(row["person_id"]))
    licence_days = _days_until(str(row["licence_expires_on"]), on)
    medical_days = _days_until(str(row["medical_expires_on"]), on)
    upcoming = _future_trips(store, "driver_id", int(row["id"]), on)
    return {
        "id": row["id"],
        "code": row["code"],
        "person": person["code"],
        "name": person["name"],
        "person_status": person["status"],
        "status": row["status"],
        "licence_category": row["licence_category"],
        "licence_expires_on": row["licence_expires_on"],
        "medical_expires_on": row["medical_expires_on"],
        "licence_days_left": licence_days,
        "medical_days_left": medical_days,
        "documents_valid": licence_days >= 0 and medical_days >= 0,
        "documents_expiring_soon": (
            0 <= min(licence_days, medical_days) <= EXPIRY_WINDOW_DAYS
        ),
        "max_driving_minutes": row["max_driving_minutes"],
        "min_rest_minutes": row["min_rest_minutes"],
        "upcoming_trips": len(upcoming),
    }


def add_driver(
    store: Store,
    actor: str | None,
    person_ref: Ref,
    *,
    licence_category: str,
    licence_expires_on: date,
    medical_expires_on: date,
    max_driving_minutes: int = DEFAULT_MAX_DRIVING_MINUTES,
    min_rest_minutes: int = DEFAULT_MIN_REST_MINUTES,
    on: date | None = None,
) -> dict[str, Any]:
    """Put a crew-roster person on the bus driving list."""
    actor = require_actor(actor)
    require_choice(licence_category, LICENCE_CATEGORIES, "licence_category")
    max_driving_minutes = require_int_range(
        max_driving_minutes, what="max_driving_minutes", low=60, high=600
    )
    min_rest_minutes = require_int_range(
        min_rest_minutes, what="min_rest_minutes", low=15, high=240
    )
    on = on or date.today()
    with store.write():
        person = get_person(store, person_ref)
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']}, not active;"
                " only active people can join the driving list"
            )
        if store.one(
            "SELECT id FROM feeders_drivers WHERE person_id = ?", (person["id"],)
        ):
            raise ConflictError(f"{person['code']} is already a feeder driver")
        code = next_code(store, "feeders_drivers", "FDR")
        driver_id = store.execute(
            "INSERT INTO feeders_drivers (code, person_id, licence_category,"
            " licence_expires_on, medical_expires_on, max_driving_minutes,"
            " min_rest_minutes, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                person["id"],
                licence_category,
                licence_expires_on.isoformat(),
                medical_expires_on.isoformat(),
                max_driving_minutes,
                min_rest_minutes,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "feeders.driver.add",
            "feeders_drivers",
            driver_id,
            {
                "code": code,
                "person": person["code"],
                "licence_category": licence_category,
            },
        )
        return _driver_view(store, get_driver(store, driver_id), on)


def set_driver_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="status reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_driver(store, ref)
        check_transition("feeder driver", str(row["status"]), status, DRIVER_STATUSES)
        if status == "suspended":
            future = _future_trips(store, "driver_id", int(row["id"]), on)
            if future:
                codes = ", ".join(
                    f"{t['code']} on {t['trip_date']}" for t in future[:5]
                )
                raise ConflictError(
                    f"driver {row['code']} is booked on {len(future)} future"
                    f" trips ({codes}); reassign them first"
                )
        store.execute(
            "UPDATE feeders_drivers SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "feeders.driver.status",
            "feeders_drivers",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _driver_view(store, get_driver(store, int(row["id"])), on)


def renew_driver_documents(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    licence_expires_on: date | None = None,
    medical_expires_on: date | None = None,
    licence_category: str | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Record fresh licence/medical expiries; renewals never shorten.

    A category change may only upgrade D1 to D, never downgrade.
    """
    actor = require_actor(actor)
    if (
        licence_expires_on is None
        and medical_expires_on is None
        and licence_category is None
    ):
        raise ValidationError("give a new licence/medical expiry or category")
    if licence_category is not None:
        require_choice(licence_category, LICENCE_CATEGORIES, "licence_category")
    on = on or date.today()
    with store.write():
        row = get_driver(store, ref)
        updates: dict[str, str] = {}
        for column, value in (
            ("licence_expires_on", licence_expires_on),
            ("medical_expires_on", medical_expires_on),
        ):
            if value is None:
                continue
            if value.isoformat() <= str(row[column]):
                raise ValidationError(
                    f"new {column} {value} does not extend the current"
                    f" {row[column]}"
                )
            updates[column] = value.isoformat()
        if licence_category is not None and licence_category != row["licence_category"]:
            if row["licence_category"] == "D":
                raise ValidationError("a D licence cannot be downgraded to D1")
            updates["licence_category"] = licence_category
        for column, new_value in updates.items():
            store.execute(
                f"UPDATE feeders_drivers SET {column} = ? WHERE id = ?",  # noqa: S608
                (new_value, row["id"]),
            )
        store.audit(
            actor,
            "feeders.driver.renew",
            "feeders_drivers",
            int(row["id"]),
            {"code": row["code"], **updates},
        )
        return _driver_view(store, get_driver(store, int(row["id"])), on)


def list_drivers(
    store: Store,
    *,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(DRIVER_STATUSES), "driver status")
    sql = "SELECT * FROM feeders_drivers WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY code"
    on = on or date.today()
    return [_driver_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_driver(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    return _driver_view(store, get_driver(store, ref), on or date.today())


def _trip_window(row: dict[str, Any]) -> tuple[int, int]:
    return int(row["depart_min"]), int(row["arrive_min"])


def _same_day_trips(
    store: Store, column: str, entity_id: int, trip_date: str, exclude_id: int
) -> list[dict[str, Any]]:
    return store.all(
        f"SELECT * FROM feeders_trips WHERE {column} = ? AND trip_date = ?"  # noqa: S608
        " AND status <> 'cancelled' AND id <> ? ORDER BY depart_min",
        (entity_id, trip_date, exclude_id),
    )


def _gap_minutes(start: int, end: int, other_start: int, other_end: int) -> int:
    """Minutes between two same-day windows; negative when they overlap."""
    if end <= other_start:
        return other_start - end
    if other_end <= start:
        return start - other_end
    return -min(end, other_end) + max(start, other_start)


def _check_bus_assignable(
    store: Store,
    bus: dict[str, Any],
    *,
    trip_date: date,
    depart_min: int,
    arrive_min: int,
    exclude_trip_id: int = 0,
) -> None:
    if bus["status"] != "active":
        raise ConflictError(f"bus {bus['registration']} is {bus['status']}, not active")
    for label, column in (
        ("test", "test_expires_on"),
        ("insurance", "insurance_expires_on"),
    ):
        if str(bus[column]) < trip_date.isoformat():
            raise ConflictError(
                f"bus {bus['registration']} {label} expired {bus[column]};"
                f" it cannot run on {trip_date}"
            )
    for other in _same_day_trips(
        store, "bus_id", int(bus["id"]), trip_date.isoformat(), exclude_trip_id
    ):
        other_start, other_end = _trip_window(other)
        gap = _gap_minutes(depart_min, arrive_min, other_start, other_end)
        if gap < 0:
            raise ConflictError(
                f"bus {bus['registration']} is already on trip {other['code']}"
                f" {format_time(other_start)}-{format_time(other_end)}"
                f" on {trip_date}"
            )
        if gap < BUS_TURNAROUND_MINUTES:
            raise ConflictError(
                f"bus {bus['registration']} needs a {BUS_TURNAROUND_MINUTES}"
                f" minute turnaround around trip {other['code']}"
                f" ({format_time(other_start)}-{format_time(other_end)});"
                f" only {gap} minutes spare"
            )


def _check_driver_assignable(
    store: Store,
    driver: dict[str, Any],
    bus: dict[str, Any] | None,
    *,
    trip_date: date,
    depart_min: int,
    arrive_min: int,
    exclude_trip_id: int = 0,
) -> None:
    person = get_person(store, int(driver["person_id"]))
    if driver["status"] != "active":
        raise ConflictError(f"driver {driver['code']} is {driver['status']}")
    if person["status"] != "active":
        raise ConflictError(f"{person['code']} is {person['status']}, not active")
    for label, column in (
        ("licence", "licence_expires_on"),
        ("medical", "medical_expires_on"),
    ):
        if str(driver[column]) < trip_date.isoformat():
            raise ConflictError(
                f"driver {driver['code']} {label} expired {driver[column]};"
                f" they cannot drive on {trip_date}"
            )
    if (
        bus is not None
        and driver["licence_category"] == "D1"
        and int(bus["seats"]) > D1_MAX_SEATS
    ):
        raise ConflictError(
            f"driver {driver['code']} holds D1, covering up to {D1_MAX_SEATS}"
            f" seats; bus {bus['registration']} has {bus['seats']}"
        )
    driving = arrive_min - depart_min
    for other in _same_day_trips(
        store, "driver_id", int(driver["id"]), trip_date.isoformat(), exclude_trip_id
    ):
        other_start, other_end = _trip_window(other)
        gap = _gap_minutes(depart_min, arrive_min, other_start, other_end)
        if gap < 0:
            raise ConflictError(
                f"driver {driver['code']} is already on trip {other['code']}"
                f" {format_time(other_start)}-{format_time(other_end)}"
                f" on {trip_date}"
            )
        if gap < int(driver["min_rest_minutes"]):
            raise ConflictError(
                f"driver {driver['code']} needs {driver['min_rest_minutes']}"
                f" minutes rest around trip {other['code']}"
                f" ({format_time(other_start)}-{format_time(other_end)});"
                f" only {gap} minutes spare"
            )
        driving += other_end - other_start
    if driving > int(driver["max_driving_minutes"]):
        raise ConflictError(
            f"driver {driver['code']} would drive {driving} minutes on"
            f" {trip_date}, over their {driver['max_driving_minutes']}"
            " minute daily cap"
        )


def _connection_gap(
    route: dict[str, Any],
    service: dict[str, Any],
    direction: str,
    depart_min: int,
    arrive_min: int,
) -> int:
    """Minutes a connecting passenger gets at the home station.

    Towards the station the bus arrival is measured against the
    train's departure from the home station; away from it the train's
    arrival there is measured against the bus departure.  A train
    that does not call at the home station on the right side of its
    journey is not a connection at all.
    """
    station_id = int(route["station_id"])
    if direction == "to_station":
        if int(service["from_station_id"]) != station_id:
            raise ConflictError(
                f"service {service['code']} does not depart the home station;"
                " a to_station bus must connect into a departing train"
            )
        return int(service["depart_min"]) - arrive_min
    if int(service["to_station_id"]) != station_id:
        raise ConflictError(
            f"service {service['code']} does not arrive at the home station;"
            " a from_station bus must connect out of an arriving train"
        )
    return depart_min - int(service["arrive_min"])


def _check_connection(
    route: dict[str, Any],
    service: dict[str, Any],
    direction: str,
    depart_min: int,
    arrive_min: int,
) -> int:
    if service["status"] == "cancelled":
        raise ConflictError(
            f"service {service['code']} on {service['service_date']}"
            " is cancelled; it cannot be connected with"
        )
    gap = _connection_gap(route, service, direction, depart_min, arrive_min)
    if gap < MIN_CONNECTION_MINUTES:
        raise ConflictError(
            f"connection with service {service['code']} allows {gap} minutes;"
            f" at least {MIN_CONNECTION_MINUTES} are needed"
        )
    if gap > MAX_CONNECTION_MINUTES:
        raise ConflictError(
            f"connection with service {service['code']} waits {gap} minutes;"
            f" over the {MAX_CONNECTION_MINUTES} minute maximum for a"
            " advertised connection"
        )
    return gap


def _booking_totals(store: Store, trip_id: int) -> dict[str, int]:
    rows = store.all(
        "SELECT status, party_size, wheelchair_spaces, fare_cents, paid"
        " FROM feeders_bookings WHERE trip_id = ?",
        (trip_id,),
    )
    totals = {
        "bookings": 0,
        "booked_passengers": 0,
        "checked_in_passengers": 0,
        "no_show_passengers": 0,
        "wheelchair_booked": 0,
        "revenue_cents": 0,
        "unpaid_cents": 0,
        "refunds_due_cents": 0,
    }
    for row in rows:
        status = str(row["status"])
        party = int(row["party_size"])
        if status in CAPACITY_BOOKING_STATUSES:
            totals["bookings"] += 1
            totals["booked_passengers"] += party
            totals["wheelchair_booked"] += int(row["wheelchair_spaces"])
        if status == "checked_in":
            totals["checked_in_passengers"] += party
        if status == "no_show":
            totals["no_show_passengers"] += party
        if status in (*CAPACITY_BOOKING_STATUSES, "no_show"):
            if row["paid"]:
                totals["revenue_cents"] += int(row["fare_cents"])
            else:
                totals["unpaid_cents"] += int(row["fare_cents"])
        if status == "cancelled" and row["paid"]:
            totals["refunds_due_cents"] += int(row["fare_cents"])
    return totals


def _connection_view(
    store: Store, trip: dict[str, Any], route: dict[str, Any]
) -> dict[str, Any]:
    if trip["service_id"] is None:
        return {
            "service": None,
            "connection_minutes": None,
            "connection_status": "none",
        }
    service = store.one("SELECT * FROM services WHERE id = ?", (trip["service_id"],))
    if service is None:  # pragma: no cover - FK keeps the row
        return {
            "service": None,
            "connection_minutes": None,
            "connection_status": "missing",
        }
    try:
        gap = _connection_gap(
            route,
            service,
            str(trip["direction"]),
            int(trip["depart_min"]),
            int(trip["arrive_min"]),
        )
    except ConflictError:
        gap = None
    if service["status"] == "cancelled":
        status = "service_cancelled"
    elif gap is None or gap < MIN_CONNECTION_MINUTES:
        status = "impossible"
    elif gap > MAX_CONNECTION_MINUTES:
        status = "too_long"
    else:
        status = "ok"
    return {
        "service": service["code"],
        "service_status": service["status"],
        "connection_minutes": gap,
        "connection_status": status,
    }


def _trip_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    route = get_route(store, int(row["route_id"]))
    bus = get_bus(store, int(row["bus_id"])) if row["bus_id"] is not None else None
    driver = (
        get_driver(store, int(row["driver_id"]))
        if row["driver_id"] is not None
        else None
    )
    totals = _booking_totals(store, int(row["id"]))
    seats = int(bus["seats"]) if bus else None
    load = round(100.0 * totals["booked_passengers"] / seats, 1) if seats else None
    depart_min, arrive_min = _trip_window(row)
    origin = route["terminus_town"] if row["direction"] == "to_station" else None
    station_code = get_station(store, int(route["station_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "route": route["code"],
        "route_name": route["name"],
        "direction": row["direction"],
        "origin": origin or station_code,
        "destination": station_code if origin else route["terminus_town"],
        "trip_date": row["trip_date"],
        "depart_min": depart_min,
        "arrive_min": arrive_min,
        "departs": format_time(depart_min),
        "arrives": format_time(arrive_min),
        "duration_minutes": arrive_min - depart_min,
        "status": row["status"],
        "bus": bus["code"] if bus else None,
        "bus_registration": bus["registration"] if bus else None,
        "driver": driver["code"] if driver else None,
        "seats": seats,
        "wheelchair_spaces": int(bus["wheelchair_spaces"]) if bus else None,
        **totals,
        "free_seats": (
            seats - totals["booked_passengers"] if seats is not None else None
        ),
        "load_factor_percent": load,
        **_connection_view(store, row, route),
        "disrupted": bool(row["disrupted"]),
        "disruption_reason": row["disruption_reason"],
        "replacement_count": row["replacement_count"],
        "boarding_min": row["boarding_min"],
        "actual_depart_min": row["actual_depart_min"],
        "actual_arrive_min": row["actual_arrive_min"],
        "departure_delay_minutes": (
            int(row["actual_depart_min"]) - depart_min
            if row["actual_depart_min"] is not None
            else None
        ),
        "arrival_delay_minutes": (
            int(row["actual_arrive_min"]) - arrive_min
            if row["actual_arrive_min"] is not None
            else None
        ),
        "cancel_reason": row["cancel_reason"],
    }


def schedule_trip(
    store: Store,
    actor: str | None,
    route_ref: Ref,
    *,
    trip_date: date,
    depart_min: int,
    direction: str = "to_station",
    bus_ref: Ref | None = None,
    driver_ref: Ref | None = None,
    service_ref: Ref | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(direction, DIRECTIONS, "direction")
    depart_min = require_int_range(depart_min, what="depart_min", low=0, high=1439)
    on = on or date.today()
    if trip_date < on:
        raise ValidationError(
            f"trip date {trip_date} is before {on}; trips are scheduled ahead"
        )
    with store.write():
        route = get_route(store, route_ref)
        if route["status"] != "active":
            raise ConflictError(
                f"route {route['code']} is {route['status']};"
                " only an active route takes new trips"
            )
        problems = _route_problems(store, route)
        if problems:
            raise ConflictError(
                f"route {route['code']} is not ready: {'; '.join(problems)}"
            )
        arrive_min = depart_min + int(route["scheduled_minutes"])
        if arrive_min > 1439:
            raise ValidationError(
                f"trip would arrive at {format_time(arrive_min)} after"
                " midnight; feeder trips run within one day"
            )
        bus = get_bus(store, bus_ref) if bus_ref is not None else None
        driver = get_driver(store, driver_ref) if driver_ref is not None else None
        if bus is not None:
            _check_bus_assignable(
                store,
                bus,
                trip_date=trip_date,
                depart_min=depart_min,
                arrive_min=arrive_min,
            )
        if driver is not None:
            _check_driver_assignable(
                store,
                driver,
                bus,
                trip_date=trip_date,
                depart_min=depart_min,
                arrive_min=arrive_min,
            )
        service_id = None
        if service_ref is not None:
            service = get_service(store, service_ref, on=trip_date)
            if str(service["service_date"]) != trip_date.isoformat():
                raise ConflictError(
                    f"service {service['code']} runs on"
                    f" {service['service_date']}, not {trip_date}"
                )
            _check_connection(route, service, direction, depart_min, arrive_min)
            service_id = int(service["id"])
        code = next_code(store, "feeders_trips", "FTP")
        trip_id = store.execute(
            "INSERT INTO feeders_trips (code, route_id, trip_date, direction,"
            " depart_min, arrive_min, bus_id, driver_id, service_id, status,"
            " disrupted, disruption_reason, replacement_count, boarding_min,"
            " actual_depart_min, actual_arrive_min, cancel_reason, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', 0, '', 0,"
            " NULL, NULL, NULL, '', ?)",
            (
                code,
                route["id"],
                trip_date.isoformat(),
                direction,
                depart_min,
                arrive_min,
                bus["id"] if bus else None,
                driver["id"] if driver else None,
                service_id,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "feeders.trip.schedule",
            "feeders_trips",
            trip_id,
            {
                "code": code,
                "route": route["code"],
                "trip_date": trip_date.isoformat(),
                "direction": direction,
            },
        )
        return _trip_view(store, get_trip(store, trip_id))


def _check_bus_fits_bookings(
    store: Store, trip: dict[str, Any], bus: dict[str, Any]
) -> None:
    totals = _booking_totals(store, int(trip["id"]))
    if totals["booked_passengers"] > int(bus["seats"]):
        raise ConflictError(
            f"bus {bus['registration']} has {bus['seats']} seats but"
            f" {totals['booked_passengers']} passengers are already booked"
            f" on trip {trip['code']}"
        )
    if totals["wheelchair_booked"] > int(bus["wheelchair_spaces"]):
        raise ConflictError(
            f"bus {bus['registration']} has {bus['wheelchair_spaces']}"
            f" wheelchair spaces but {totals['wheelchair_booked']} are"
            f" already booked on trip {trip['code']}"
        )


def assign_trip(
    store: Store,
    actor: str | None,
    trip_ref: Ref,
    *,
    bus_ref: Ref | None = None,
    driver_ref: Ref | None = None,
) -> dict[str, Any]:
    """Assign (or reassign) the bus and/or driver, gates re-checked."""
    actor = require_actor(actor)
    if bus_ref is None and driver_ref is None:
        raise ValidationError("give a bus and/or a driver to assign")
    with store.write():
        trip = get_trip(store, trip_ref)
        if trip["status"] not in LIVE_TRIP_STATUSES:
            raise ConflictError(
                f"trip {trip['code']} is {trip['status']};"
                " only scheduled or boarding trips take assignments"
            )
        trip_date = date.fromisoformat(str(trip["trip_date"]))
        depart_min, arrive_min = _trip_window(trip)
        bus = (
            get_bus(store, bus_ref)
            if bus_ref is not None
            else (
                get_bus(store, int(trip["bus_id"]))
                if trip["bus_id"] is not None
                else None
            )
        )
        driver = (
            get_driver(store, driver_ref)
            if driver_ref is not None
            else (
                get_driver(store, int(trip["driver_id"]))
                if trip["driver_id"] is not None
                else None
            )
        )
        if bus is not None:
            _check_bus_assignable(
                store,
                bus,
                trip_date=trip_date,
                depart_min=depart_min,
                arrive_min=arrive_min,
                exclude_trip_id=int(trip["id"]),
            )
            _check_bus_fits_bookings(store, trip, bus)
        if driver is not None:
            _check_driver_assignable(
                store,
                driver,
                bus,
                trip_date=trip_date,
                depart_min=depart_min,
                arrive_min=arrive_min,
                exclude_trip_id=int(trip["id"]),
            )
        store.execute(
            "UPDATE feeders_trips SET bus_id = ?, driver_id = ? WHERE id = ?",
            (
                bus["id"] if bus else None,
                driver["id"] if driver else None,
                trip["id"],
            ),
        )
        store.audit(
            actor,
            "feeders.trip.assign",
            "feeders_trips",
            int(trip["id"]),
            {
                "code": trip["code"],
                "bus": bus["code"] if bus else None,
                "driver": driver["code"] if driver else None,
            },
        )
        return _trip_view(store, get_trip(store, int(trip["id"])))


def mark_disrupted(
    store: Store,
    actor: str | None,
    trip_ref: Ref,
    *,
    reason: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="disruption reason", max_len=300)
    with store.write():
        trip = get_trip(store, trip_ref)
        if trip["status"] not in (*LIVE_TRIP_STATUSES, "departed"):
            raise ConflictError(
                f"trip {trip['code']} is {trip['status']};"
                " only a live trip can be disrupted"
            )
        if trip["disrupted"]:
            raise ConflictError(f"trip {trip['code']} is already disrupted")
        store.execute(
            "UPDATE feeders_trips SET disrupted = 1, disruption_reason = ?"
            " WHERE id = ?",
            (reason, trip["id"]),
        )
        store.audit(
            actor,
            "feeders.trip.disrupted",
            "feeders_trips",
            int(trip["id"]),
            {"code": trip["code"], "reason": reason},
        )
        return _trip_view(store, get_trip(store, int(trip["id"])))


def clear_disruption(store: Store, actor: str | None, trip_ref: Ref) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        trip = get_trip(store, trip_ref)
        if not trip["disrupted"]:
            raise ConflictError(f"trip {trip['code']} is not disrupted")
        store.execute(
            "UPDATE feeders_trips SET disrupted = 0, disruption_reason = ''"
            " WHERE id = ?",
            (trip["id"],),
        )
        store.audit(
            actor,
            "feeders.trip.disruption_cleared",
            "feeders_trips",
            int(trip["id"]),
            {"code": trip["code"]},
        )
        return _trip_view(store, get_trip(store, int(trip["id"])))


def swap_bus(
    store: Store,
    actor: str | None,
    trip_ref: Ref,
    bus_ref: Ref,
    *,
    reason: str,
) -> dict[str, Any]:
    """Replace the bus on a disrupted trip, under the full gates."""
    actor = require_actor(actor)
    reason = require_text(reason, what="swap reason", max_len=300)
    with store.write():
        trip = get_trip(store, trip_ref)
        if trip["status"] not in LIVE_TRIP_STATUSES:
            raise ConflictError(
                f"trip {trip['code']} is {trip['status']};"
                " the bus can only be swapped before departure"
            )
        if not trip["disrupted"]:
            raise ConflictError(
                f"trip {trip['code']} is not disrupted;"
                " mark the disruption before swapping its bus"
            )
        bus = get_bus(store, bus_ref)
        if trip["bus_id"] is not None and int(trip["bus_id"]) == int(bus["id"]):
            raise ConflictError(
                f"bus {bus['registration']} is already on trip {trip['code']}"
            )
        trip_date = date.fromisoformat(str(trip["trip_date"]))
        depart_min, arrive_min = _trip_window(trip)
        _check_bus_assignable(
            store,
            bus,
            trip_date=trip_date,
            depart_min=depart_min,
            arrive_min=arrive_min,
            exclude_trip_id=int(trip["id"]),
        )
        _check_bus_fits_bookings(store, trip, bus)
        driver = (
            get_driver(store, int(trip["driver_id"]))
            if trip["driver_id"] is not None
            else None
        )
        if driver is not None:
            _check_driver_assignable(
                store,
                driver,
                bus,
                trip_date=trip_date,
                depart_min=depart_min,
                arrive_min=arrive_min,
                exclude_trip_id=int(trip["id"]),
            )
        store.execute(
            "UPDATE feeders_trips SET bus_id = ?,"
            " replacement_count = replacement_count + 1 WHERE id = ?",
            (bus["id"], trip["id"]),
        )
        store.audit(
            actor,
            "feeders.trip.swap_bus",
            "feeders_trips",
            int(trip["id"]),
            {"code": trip["code"], "bus": bus["code"], "reason": reason},
        )
        return _trip_view(store, get_trip(store, int(trip["id"])))


def _advance_trip(
    store: Store,
    actor: str | None,
    trip_ref: Ref,
    target: str,
    *,
    at_min: int | None = None,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if at_min is not None:
        at_min = require_int_range(at_min, what="at_min", low=0, high=1439)
    with store.write():
        trip = get_trip(store, trip_ref)
        check_transition("feeder trip", str(trip["status"]), target, TRIP_STATUSES)
        trip_date = date.fromisoformat(str(trip["trip_date"]))
        depart_min, arrive_min = _trip_window(trip)
        if target == "boarding":
            if trip["bus_id"] is None or trip["driver_id"] is None:
                raise ConflictError(
                    f"trip {trip['code']} needs a bus and a driver" " before boarding"
                )
            boarding_min = depart_min if at_min is None else at_min
            if boarding_min > depart_min:
                raise ValidationError(
                    "boarding cannot start after the scheduled departure"
                    f" {format_time(depart_min)}"
                )
            store.execute(
                "UPDATE feeders_trips SET status = 'boarding', boarding_min = ?"
                " WHERE id = ?",
                (boarding_min, trip["id"]),
            )
        elif target == "departed":
            bus = get_bus(store, int(trip["bus_id"]))
            driver = get_driver(store, int(trip["driver_id"]))
            # Papers are re-checked at the wheel, not just at booking.
            _check_bus_assignable(
                store,
                bus,
                trip_date=trip_date,
                depart_min=depart_min,
                arrive_min=arrive_min,
                exclude_trip_id=int(trip["id"]),
            )
            _check_driver_assignable(
                store,
                driver,
                bus,
                trip_date=trip_date,
                depart_min=depart_min,
                arrive_min=arrive_min,
                exclude_trip_id=int(trip["id"]),
            )
            actual = depart_min if at_min is None else at_min
            if trip["boarding_min"] is not None and actual < int(trip["boarding_min"]):
                raise ValidationError(
                    "actual departure is before boarding started"
                    f" ({format_time(int(trip['boarding_min']))})"
                )
            store.execute(
                "UPDATE feeders_trips SET status = 'departed',"
                " actual_depart_min = ? WHERE id = ?",
                (actual, trip["id"]),
            )
        elif target == "arrived":
            actual = arrive_min if at_min is None else at_min
            if actual < int(trip["actual_depart_min"]):
                raise ValidationError(
                    "actual arrival is before the actual departure"
                    f" ({format_time(int(trip['actual_depart_min']))})"
                )
            store.execute(
                "UPDATE feeders_trips SET status = 'arrived',"
                " actual_arrive_min = ?, disrupted = 0,"
                " disruption_reason = '' WHERE id = ?",
                (actual, trip["id"]),
            )
        elif target == "cancelled":
            reason = require_text(reason, what="cancel reason", max_len=300)
            store.execute(
                "UPDATE feeders_trips SET status = 'cancelled',"
                " cancel_reason = ?, disrupted = 0, disruption_reason = ''"
                " WHERE id = ?",
                (reason, trip["id"]),
            )
            store.execute(
                "UPDATE feeders_bookings SET status = 'cancelled',"
                " cancel_reason = ? WHERE trip_id = ?"
                " AND status IN ('booked', 'checked_in')",
                (f"trip cancelled: {reason}", trip["id"]),
            )
        store.audit(
            actor,
            f"feeders.trip.{target}",
            "feeders_trips",
            int(trip["id"]),
            {"code": trip["code"], "at_min": at_min, "reason": reason},
        )
        return _trip_view(store, get_trip(store, int(trip["id"])))


def start_boarding(
    store: Store, actor: str | None, trip_ref: Ref, *, at_min: int | None = None
) -> dict[str, Any]:
    return _advance_trip(store, actor, trip_ref, "boarding", at_min=at_min)


def depart_trip(
    store: Store, actor: str | None, trip_ref: Ref, *, at_min: int | None = None
) -> dict[str, Any]:
    return _advance_trip(store, actor, trip_ref, "departed", at_min=at_min)


def arrive_trip(
    store: Store, actor: str | None, trip_ref: Ref, *, at_min: int | None = None
) -> dict[str, Any]:
    return _advance_trip(store, actor, trip_ref, "arrived", at_min=at_min)


def cancel_trip(
    store: Store, actor: str | None, trip_ref: Ref, *, reason: str
) -> dict[str, Any]:
    return _advance_trip(store, actor, trip_ref, "cancelled", reason=reason)


def list_trips(
    store: Store,
    *,
    route_ref: Ref | None = None,
    status: str | None = None,
    on_date: date | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    bus_ref: Ref | None = None,
    driver_ref: Ref | None = None,
    disrupted_only: bool = False,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(TRIP_STATUSES), "trip status")
    if from_date is not None and to_date is not None and to_date < from_date:
        raise ValidationError("to_date is before from_date")
    sql = "SELECT * FROM feeders_trips WHERE 1 = 1"
    params: list[Any] = []
    if route_ref is not None:
        sql += " AND route_id = ?"
        params.append(get_route(store, route_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if on_date is not None:
        sql += " AND trip_date = ?"
        params.append(on_date.isoformat())
    if from_date is not None:
        sql += " AND trip_date >= ?"
        params.append(from_date.isoformat())
    if to_date is not None:
        sql += " AND trip_date <= ?"
        params.append(to_date.isoformat())
    if bus_ref is not None:
        sql += " AND bus_id = ?"
        params.append(get_bus(store, bus_ref)["id"])
    if driver_ref is not None:
        sql += " AND driver_id = ?"
        params.append(get_driver(store, driver_ref)["id"])
    if disrupted_only:
        sql += " AND disrupted = 1"
    sql += " ORDER BY trip_date, depart_min, code"
    return [_trip_view(store, r) for r in store.all(sql, tuple(params))]


def show_trip(store: Store, ref: Ref) -> dict[str, Any]:
    trip = get_trip(store, ref)
    view = _trip_view(store, trip)
    view["bookings"] = [
        _booking_view(store, r)
        for r in store.all(
            "SELECT * FROM feeders_bookings WHERE trip_id = ? ORDER BY code",
            (trip["id"],),
        )
    ]
    return view


def driver_day(store: Store, driver_ref: Ref, *, on_date: date) -> dict[str, Any]:
    """One driver's day: trips, driving total and rest gaps derived."""
    driver = get_driver(store, driver_ref)
    trips = [
        t
        for t in list_trips(store, driver_ref=driver["code"], on_date=on_date)
        if t["status"] != "cancelled"
    ]
    driving = sum(int(t["duration_minutes"]) for t in trips)
    gaps = [
        int(b["depart_min"]) - int(a["arrive_min"])
        for a, b in zip(trips, trips[1:], strict=False)
    ]
    return {
        "driver": driver["code"],
        "date": on_date.isoformat(),
        "trips": trips,
        "trip_count": len(trips),
        "driving_minutes": driving,
        "max_driving_minutes": driver["max_driving_minutes"],
        "driving_headroom_minutes": int(driver["max_driving_minutes"]) - driving,
        "min_rest_minutes": driver["min_rest_minutes"],
        "rest_gaps_minutes": gaps,
        "shortest_rest_minutes": min(gaps) if gaps else None,
    }


def _booking_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    trip = get_trip(store, int(row["trip_id"]))
    route = get_route(store, int(trip["route_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "trip": trip["code"],
        "route": route["code"],
        "trip_date": trip["trip_date"],
        "departs": format_time(int(trip["depart_min"])),
        "direction": trip["direction"],
        "passenger_name": row["passenger_name"],
        "party_size": row["party_size"],
        "wheelchair_spaces": row["wheelchair_spaces"],
        "fare_class": row["fare_class"],
        "fare_per_passenger_cents": row["fare_per_passenger_cents"],
        "fare_cents": row["fare_cents"],
        "fare": format_money(int(row["fare_cents"])),
        "paid": bool(row["paid"]),
        "payment_method": row["payment_method"] or None,
        "status": row["status"],
        "cancel_reason": row["cancel_reason"],
        "refund_due_cents": (
            int(row["fare_cents"])
            if row["status"] == "cancelled" and row["paid"]
            else 0
        ),
    }


def book_passengers(
    store: Store,
    actor: str | None,
    trip_ref: Ref,
    *,
    passenger_name: str,
    party_size: int = 1,
    wheelchair_spaces: int = 0,
    fare_class: str = "adult",
    paid: bool = False,
    payment_method: str = "",
) -> dict[str, Any]:
    """Book a party onto a trip; fare frozen, capacity checked in-lock."""
    actor = require_actor(actor)
    passenger_name = require_text(passenger_name, what="passenger name", max_len=120)
    party_size = require_int_range(party_size, what="party_size", low=1, high=80)
    wheelchair_spaces = require_int_range(
        wheelchair_spaces, what="wheelchair_spaces", low=0, high=6
    )
    if wheelchair_spaces > party_size:
        raise ValidationError("wheelchair spaces cannot exceed the party size")
    require_choice(fare_class, FARE_CLASSES, "fare_class")
    if paid:
        require_choice(payment_method, PAYMENT_METHODS, "payment_method")
    elif payment_method:
        raise ValidationError("an unpaid booking has no payment method")
    with store.write():
        trip = get_trip(store, trip_ref)
        if trip["status"] not in LIVE_TRIP_STATUSES:
            raise ConflictError(
                f"trip {trip['code']} is {trip['status']};"
                " bookings close at departure"
            )
        if trip["bus_id"] is None:
            raise ConflictError(
                f"trip {trip['code']} has no bus assigned yet;"
                " capacity is unknown, so it cannot take bookings"
            )
        bus = get_bus(store, int(trip["bus_id"]))
        totals = _booking_totals(store, int(trip["id"]))
        if totals["booked_passengers"] + party_size > int(bus["seats"]):
            raise ConflictError(
                f"trip {trip['code']} has"
                f" {int(bus['seats']) - totals['booked_passengers']}"
                f" free seats; a party of {party_size} does not fit"
            )
        if totals["wheelchair_booked"] + wheelchair_spaces > int(
            bus["wheelchair_spaces"]
        ):
            raise ConflictError(
                f"trip {trip['code']} has"
                f" {int(bus['wheelchair_spaces']) - totals['wheelchair_booked']}"
                f" free wheelchair spaces; {wheelchair_spaces} requested"
            )
        route = get_route(store, int(trip["route_id"]))
        per_passenger = fare_cents(
            str(route["kind"]), int(route["distance_m"]), fare_class
        )
        code = next_code(store, "feeders_bookings", "FBK")
        booking_id = store.execute(
            "INSERT INTO feeders_bookings (code, trip_id, passenger_name,"
            " party_size, wheelchair_spaces, fare_class,"
            " fare_per_passenger_cents, fare_cents, paid, payment_method,"
            " status, cancel_reason, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'booked', '', ?)",
            (
                code,
                trip["id"],
                passenger_name,
                party_size,
                wheelchair_spaces,
                fare_class,
                per_passenger,
                per_passenger * party_size,
                1 if paid else 0,
                payment_method,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "feeders.booking.add",
            "feeders_bookings",
            booking_id,
            {
                "code": code,
                "trip": trip["code"],
                "party_size": party_size,
                "fare_cents": per_passenger * party_size,
            },
        )
        return _booking_view(store, get_booking(store, booking_id))


def pay_booking(
    store: Store,
    actor: str | None,
    booking_ref: Ref,
    *,
    payment_method: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(payment_method, PAYMENT_METHODS, "payment_method")
    with store.write():
        booking = get_booking(store, booking_ref)
        if booking["status"] not in (*CAPACITY_BOOKING_STATUSES, "no_show"):
            raise ConflictError(
                f"booking {booking['code']} is {booking['status']};"
                " it cannot be paid"
            )
        if booking["paid"]:
            raise ConflictError(f"booking {booking['code']} is already paid")
        store.execute(
            "UPDATE feeders_bookings SET paid = 1, payment_method = ?" " WHERE id = ?",
            (payment_method, booking["id"]),
        )
        store.audit(
            actor,
            "feeders.booking.pay",
            "feeders_bookings",
            int(booking["id"]),
            {"code": booking["code"], "payment_method": payment_method},
        )
        return _booking_view(store, get_booking(store, int(booking["id"])))


def _set_booking_status(
    store: Store,
    actor: str | None,
    booking_ref: Ref,
    target: str,
    *,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        booking = get_booking(store, booking_ref)
        trip = get_trip(store, int(booking["trip_id"]))
        check_transition(
            "feeder booking", str(booking["status"]), target, BOOKING_STATUSES
        )
        if target == "checked_in" and trip["status"] != "boarding":
            raise ConflictError(
                f"trip {trip['code']} is {trip['status']};"
                " check-in happens while boarding"
            )
        if target == "no_show" and trip["status"] not in ("departed", "arrived"):
            raise ConflictError(
                f"trip {trip['code']} is {trip['status']};"
                " a no-show can only be marked after departure"
            )
        if target == "cancelled" and trip["status"] not in LIVE_TRIP_STATUSES:
            raise ConflictError(
                f"trip {trip['code']} is {trip['status']};"
                " bookings cannot be cancelled after departure"
            )
        store.execute(
            "UPDATE feeders_bookings SET status = ?, cancel_reason = ?" " WHERE id = ?",
            (target, reason if target == "cancelled" else "", booking["id"]),
        )
        store.audit(
            actor,
            f"feeders.booking.{target}",
            "feeders_bookings",
            int(booking["id"]),
            {"code": booking["code"], "trip": trip["code"], "reason": reason},
        )
        return _booking_view(store, get_booking(store, int(booking["id"])))


def check_in_booking(
    store: Store, actor: str | None, booking_ref: Ref
) -> dict[str, Any]:
    return _set_booking_status(store, actor, booking_ref, "checked_in")


def mark_no_show(store: Store, actor: str | None, booking_ref: Ref) -> dict[str, Any]:
    return _set_booking_status(store, actor, booking_ref, "no_show")


def cancel_booking(
    store: Store, actor: str | None, booking_ref: Ref, *, reason: str = ""
) -> dict[str, Any]:
    reason = reason.strip()[:300]
    return _set_booking_status(store, actor, booking_ref, "cancelled", reason=reason)


def list_bookings(
    store: Store,
    *,
    trip_ref: Ref | None = None,
    status: str | None = None,
    on_date: date | None = None,
    unpaid_only: bool = False,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(BOOKING_STATUSES), "booking status")
    sql = (
        "SELECT b.* FROM feeders_bookings b"
        " JOIN feeders_trips t ON t.id = b.trip_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if trip_ref is not None:
        sql += " AND b.trip_id = ?"
        params.append(get_trip(store, trip_ref)["id"])
    if status is not None:
        sql += " AND b.status = ?"
        params.append(status)
    if on_date is not None:
        sql += " AND t.trip_date = ?"
        params.append(on_date.isoformat())
    if unpaid_only:
        sql += " AND b.paid = 0 AND b.status IN ('booked', 'checked_in', 'no_show')"
    sql += " ORDER BY t.trip_date, t.depart_min, b.code"
    return [_booking_view(store, r) for r in store.all(sql, tuple(params))]


def show_booking(store: Store, ref: Ref) -> dict[str, Any]:
    return _booking_view(store, get_booking(store, ref))


def revenue_summary(
    store: Store,
    *,
    from_date: date,
    to_date: date,
    route_ref: Ref | None = None,
) -> dict[str, Any]:
    """Trips, passengers, load and money per route and date, derived."""
    if to_date < from_date:
        raise ValidationError("to_date is before from_date")
    trips = list_trips(store, route_ref=route_ref, from_date=from_date, to_date=to_date)
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for trip in trips:
        if trip["status"] == "cancelled":
            continue
        key = (str(trip["route"]), str(trip["trip_date"]))
        row = grouped.setdefault(
            key,
            {
                "route": trip["route"],
                "date": trip["trip_date"],
                "trips": 0,
                "seats_offered": 0,
                "booked_passengers": 0,
                "checked_in_passengers": 0,
                "no_show_passengers": 0,
                "revenue_cents": 0,
                "unpaid_cents": 0,
            },
        )
        row["trips"] += 1
        row["seats_offered"] += int(trip["seats"] or 0)
        for field in (
            "booked_passengers",
            "checked_in_passengers",
            "no_show_passengers",
            "revenue_cents",
            "unpaid_cents",
        ):
            row[field] += int(trip[field])
    rows = []
    for key in sorted(grouped):
        row = grouped[key]
        offered = int(row["seats_offered"])
        row["load_factor_percent"] = (
            round(100.0 * int(row["booked_passengers"]) / offered, 1)
            if offered
            else None
        )
        row["revenue"] = format_money(int(row["revenue_cents"]))
        rows.append(row)
    totals: dict[str, Any] = {
        field: sum(int(r[field]) for r in rows)
        for field in (
            "trips",
            "seats_offered",
            "booked_passengers",
            "checked_in_passengers",
            "no_show_passengers",
            "revenue_cents",
            "unpaid_cents",
        )
    }
    offered = totals["seats_offered"]
    totals["load_factor_percent"] = (
        round(100.0 * totals["booked_passengers"] / offered, 1) if offered else None
    )
    totals["revenue"] = format_money(totals["revenue_cents"])
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "rows": rows,
        "totals": totals,
    }


def expiring_documents(
    store: Store,
    *,
    on: date | None = None,
    within_days: int = EXPIRY_WINDOW_DAYS,
) -> list[dict[str, Any]]:
    """Bus and driver papers expired or expiring inside the window."""
    within_days = require_int_range(within_days, what="within_days", low=0, high=365)
    on = on or date.today()
    horizon = on + timedelta(days=within_days)
    rows: list[dict[str, Any]] = []
    for bus in store.all("SELECT * FROM feeders_buses ORDER BY registration"):
        if bus["status"] == "retired":
            continue
        for document, column in (
            ("bus_test", "test_expires_on"),
            ("bus_insurance", "insurance_expires_on"),
        ):
            expiry = str(bus[column])
            if expiry <= horizon.isoformat():
                rows.append(
                    {
                        "document": document,
                        "holder": bus["registration"],
                        "code": bus["code"],
                        "expires_on": expiry,
                        "days_left": _days_until(expiry, on),
                        "overdue": expiry < on.isoformat(),
                    }
                )
    for driver in store.all("SELECT * FROM feeders_drivers ORDER BY code"):
        person = get_person(store, int(driver["person_id"]))
        for document, column in (
            ("driver_licence", "licence_expires_on"),
            ("driver_medical", "medical_expires_on"),
        ):
            expiry = str(driver[column])
            if expiry <= horizon.isoformat():
                rows.append(
                    {
                        "document": document,
                        "holder": person["name"],
                        "code": driver["code"],
                        "expires_on": expiry,
                        "days_left": _days_until(expiry, on),
                        "overdue": expiry < on.isoformat(),
                    }
                )
    rows.sort(key=lambda r: (str(r["expires_on"]), str(r["document"])))
    return rows


def report(
    store: Store,
    *,
    on: date | None = None,
    within_days: int = EXPIRY_WINDOW_DAYS,
) -> dict[str, Any]:
    """The feeder picture: routes, trips, load, money, papers due."""
    on = on or date.today()
    routes = list_routes(store, on=on)
    horizon = on + timedelta(days=UPCOMING_WINDOW_DAYS)
    upcoming = [
        t
        for t in list_trips(store, from_date=on, to_date=horizon)
        if t["status"] in LIVE_TRIP_STATUSES
    ]
    today_trips = [
        t for t in list_trips(store, on_date=on) if t["status"] != "cancelled"
    ]
    week = revenue_summary(store, from_date=on, to_date=horizon)
    today = revenue_summary(store, from_date=on, to_date=on)
    expiring = expiring_documents(store, on=on, within_days=within_days)
    return {
        "on": on.isoformat(),
        "routes": len(routes),
        "routes_active": sum(1 for r in routes if r["status"] == "active"),
        "routes_suspended": sum(1 for r in routes if r["status"] == "suspended"),
        "routes_retired": sum(1 for r in routes if r["status"] == "retired"),
        "routes_not_ready": [
            {"route": r["code"], "problems": r["ready_problems"]}
            for r in routes
            if not r["ready"] and r["status"] != "retired"
        ],
        "buses": len(list_buses(store, on=on)),
        "drivers": len(list_drivers(store, on=on)),
        "trips_today": len(today_trips),
        "trips_upcoming_7d": len(upcoming),
        "unassigned_upcoming": [
            t["code"] for t in upcoming if t["bus"] is None or t["driver"] is None
        ],
        "disrupted_trips": [t["code"] for t in upcoming if t["disrupted"]],
        "booked_passengers_today": sum(
            int(t["booked_passengers"]) for t in today_trips
        ),
        "load_factor_today_percent": today["totals"]["load_factor_percent"],
        "revenue_today_cents": today["totals"]["revenue_cents"],
        "revenue_next_7d_cents": week["totals"]["revenue_cents"],
        "unpaid_next_7d_cents": week["totals"]["unpaid_cents"],
        "expiring_documents": expiring,
        "documents_overdue": sum(1 for r in expiring if r["overdue"]),
    }
