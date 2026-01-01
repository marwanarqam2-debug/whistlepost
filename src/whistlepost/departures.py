"""Departure boards and journey planning from the service book.

Passengers do not read the working timetable; they read a board.
This module derives the public face of the railway from the same
services operations plans: a station's departure board for a day,
the next trains after a given minute, and journey options between
two stations -- direct, or with one change -- honouring a minimum
connection time.

Intermediate calling times are interpolated by distance along the
route between the booked departure and arrival, which is how a
heritage line with one booked path honestly estimates them; the
booked endpoints are exact.  Cancelled services stay on the board
marked cancelled, because a board that silently drops a train
strands the people waiting for it.  Nothing here writes: if the
board is wrong, the service book is wrong, and fixing it there
fixes every board at once.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .errors import ValidationError
from .line import get_station
from .store import Store
from .values import format_time, require_int_range

DEFAULT_MIN_CONNECTION_MIN = 5
MAX_OPTIONS = 10


def _stations(store: Store) -> dict[int, dict[str, Any]]:
    return {int(row["id"]): row for row in store.all("SELECT * FROM stations")}


def _route(store: Store, from_id: int, to_id: int) -> list[int] | None:
    """Station ids from ``from_id`` to ``to_id`` along the sections."""
    adjacency: dict[int, list[int]] = {}
    for section in store.all("SELECT * FROM sections"):
        a, b = int(section["from_station_id"]), int(section["to_station_id"])
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)
    previous: dict[int, int | None] = {from_id: None}
    queue = [from_id]
    while queue:
        current = queue.pop(0)
        if current == to_id:
            break
        for neighbour in adjacency.get(current, []):
            if neighbour not in previous:
                previous[neighbour] = current
                queue.append(neighbour)
    if to_id not in previous:
        return None
    path = []
    node: int | None = to_id
    while node is not None:
        path.append(node)
        node = previous[node]
    return list(reversed(path))


def _calling_points(
    store: Store,
    service: dict[str, Any],
    stations: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Every station the service calls at, with its minute there."""
    route = _route(
        store, int(service["from_station_id"]), int(service["to_station_id"])
    )
    if route is None:
        return []
    start_m = int(stations[route[0]]["milepost_m"])
    end_m = int(stations[route[-1]]["milepost_m"])
    span_m = abs(end_m - start_m)
    depart = int(service["depart_min"])
    arrive = int(service["arrive_min"])
    points = []
    for station_id in route:
        milepost = int(stations[station_id]["milepost_m"])
        if span_m == 0:
            minute = depart
        else:
            fraction = abs(milepost - start_m) / span_m
            minute = round(depart + fraction * (arrive - depart))
        points.append(
            {
                "station_id": station_id,
                "station": stations[station_id]["code"],
                "station_name": stations[station_id]["name"],
                "minute": minute,
                "time": format_time(minute),
            }
        )
    return points


def _services_on(store: Store, on: date) -> list[dict[str, Any]]:
    return store.all(
        "SELECT s.*, f.locomotive_id AS locomotive_id,"
        " l.number AS locomotive_number"
        " FROM services s"
        " JOIN formations f ON f.id = s.formation_id"
        " JOIN locomotives l ON l.id = f.locomotive_id"
        " WHERE s.service_date = ? ORDER BY s.depart_min, s.id",
        (on.isoformat(),),
    )


def _board_row(
    service: dict[str, Any],
    points: list[dict[str, Any]],
    index: int,
) -> dict[str, Any]:
    here = points[index]
    destination = points[-1]
    origin = points[0]
    return {
        "service": service["code"],
        "kind": service["kind"],
        "status": service["status"],
        "from": origin["station"],
        "to": destination["station"],
        "destination": destination["station_name"],
        "minute": here["minute"],
        "time": here["time"],
        "arrives": destination["time"],
        "locomotive": service["locomotive_number"],
        "calling_at": [point["station"] for point in points[index + 1 :]],
        "is_origin": index == 0,
        "is_terminus": index == len(points) - 1,
    }


def board(
    store: Store, station_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """One station's board for a day: every train that calls there."""
    on = on or date.today()
    station = get_station(store, station_ref)
    stations = _stations(store)
    rows = []
    for service in _services_on(store, on):
        points = _calling_points(store, service, stations)
        for index, point in enumerate(points):
            if point["station_id"] == int(station["id"]):
                rows.append(_board_row(service, points, index))
    rows.sort(key=lambda r: (int(r["minute"]), str(r["service"])))
    return {
        "station": station["code"],
        "station_name": station["name"],
        "on": on.isoformat(),
        "departures": rows,
        "count": len(rows),
        "cancelled": sum(1 for r in rows if r["status"] == "cancelled"),
    }


def next_departures(
    store: Store,
    station_ref: str | int,
    *,
    on: date | None = None,
    after_min: int = 0,
    limit: int = 5,
) -> dict[str, Any]:
    """The next trains a passenger at this station can actually catch."""
    require_int_range(after_min, what="after minute", low=0, high=1439)
    require_int_range(limit, what="limit", low=1, high=50)
    full = board(store, station_ref, on=on)
    catchable = [
        row
        for row in full["departures"]
        if int(row["minute"]) >= after_min
        and row["status"] in ("planned", "confirmed")
        and not row["is_terminus"]
    ]
    return {
        "station": full["station"],
        "on": full["on"],
        "after": format_time(after_min),
        "departures": catchable[:limit],
        "count": min(len(catchable), limit),
    }


def _leg(
    service: dict[str, Any],
    points: list[dict[str, Any]],
    from_index: int,
    to_index: int,
) -> dict[str, Any]:
    return {
        "service": service["code"],
        "from": points[from_index]["station"],
        "to": points[to_index]["station"],
        "depart": points[from_index]["time"],
        "depart_min": points[from_index]["minute"],
        "arrive": points[to_index]["time"],
        "arrive_min": points[to_index]["minute"],
        "locomotive": service["locomotive_number"],
        "status": service["status"],
    }


def journey(
    store: Store,
    from_ref: str | int,
    to_ref: str | int,
    *,
    on: date | None = None,
    after_min: int = 0,
    min_connection_min: int = DEFAULT_MIN_CONNECTION_MIN,
) -> dict[str, Any]:
    """Direct and one-change options, earliest arrival first."""
    on = on or date.today()
    require_int_range(after_min, what="after minute", low=0, high=1439)
    require_int_range(min_connection_min, what="minimum connection", low=0, high=120)
    origin = get_station(store, from_ref)
    destination = get_station(store, to_ref)
    if int(origin["id"]) == int(destination["id"]):
        raise ValidationError("a journey needs two different stations")
    stations = _stations(store)
    if _route(store, int(origin["id"]), int(destination["id"])) is None:
        raise ValidationError(
            f"no route along the line from {origin['code']}"
            f" to {destination['code']}"
        )
    usable: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for service in _services_on(store, on):
        if service["status"] not in ("planned", "confirmed", "completed"):
            continue
        points = _calling_points(store, service, stations)
        if points:
            usable.append((service, points))

    def index_of(points: list[dict[str, Any]], station_id: int) -> int | None:
        for index, point in enumerate(points):
            if point["station_id"] == station_id:
                return index
        return None

    options: list[dict[str, Any]] = []
    for service, points in usable:
        start = index_of(points, int(origin["id"]))
        end = index_of(points, int(destination["id"]))
        if start is None or end is None or end <= start:
            continue
        if int(points[start]["minute"]) < after_min:
            continue
        leg = _leg(service, points, start, end)
        options.append(
            {
                "legs": [leg],
                "changes": 0,
                "depart": leg["depart"],
                "arrive": leg["arrive"],
                "arrive_min": leg["arrive_min"],
                "duration_min": int(leg["arrive_min"]) - int(leg["depart_min"]),
            }
        )
    for first_service, first_points in usable:
        start = index_of(first_points, int(origin["id"]))
        if start is None or int(first_points[start]["minute"]) < after_min:
            continue
        for change_index in range(start + 1, len(first_points)):
            change_station = int(first_points[change_index]["station_id"])
            if change_station == int(destination["id"]):
                continue
            ready = int(first_points[change_index]["minute"]) + min_connection_min
            for second_service, second_points in usable:
                if int(second_service["id"]) == int(first_service["id"]):
                    continue
                board_at = index_of(second_points, change_station)
                end = index_of(second_points, int(destination["id"]))
                if board_at is None or end is None or end <= board_at:
                    continue
                if int(second_points[board_at]["minute"]) < ready:
                    continue
                first_leg = _leg(first_service, first_points, start, change_index)
                second_leg = _leg(second_service, second_points, board_at, end)
                options.append(
                    {
                        "legs": [first_leg, second_leg],
                        "changes": 1,
                        "change_at": first_points[change_index]["station"],
                        "connection_min": int(second_leg["depart_min"])
                        - int(first_leg["arrive_min"]),
                        "depart": first_leg["depart"],
                        "arrive": second_leg["arrive"],
                        "arrive_min": second_leg["arrive_min"],
                        "duration_min": int(second_leg["arrive_min"])
                        - int(first_leg["depart_min"]),
                    }
                )
    options.sort(
        key=lambda o: (
            int(o["arrive_min"]),
            int(o["changes"]),
            int(o["duration_min"]),
        )
    )
    return {
        "from": origin["code"],
        "to": destination["code"],
        "on": on.isoformat(),
        "after": format_time(after_min),
        "min_connection_min": min_connection_min,
        "options": options[:MAX_OPTIONS],
        "count": min(len(options), MAX_OPTIONS),
    }


def timetable_day(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """The whole day's public timetable with calling patterns."""
    on = on or date.today()
    stations = _stations(store)
    rows = []
    for service in _services_on(store, on):
        points = _calling_points(store, service, stations)
        rows.append(
            {
                "service": service["code"],
                "kind": service["kind"],
                "status": service["status"],
                "from": points[0]["station"] if points else None,
                "to": points[-1]["station"] if points else None,
                "depart": format_time(int(service["depart_min"])),
                "arrive": format_time(int(service["arrive_min"])),
                "locomotive": service["locomotive_number"],
                "calls": [
                    {"station": point["station"], "time": point["time"]}
                    for point in points
                ],
            }
        )
    return {"on": on.isoformat(), "services": rows, "count": len(rows)}
