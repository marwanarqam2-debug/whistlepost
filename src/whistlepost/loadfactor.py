"""Load factor: how full the trains actually ran.

Capacity lives in formations, passengers in bookings, distance in
station mileposts; none of the three books answers "are we hauling
empty seats?" alone.  This module folds them per service over any
period: seats offered, passengers carried (paid and checked in --
reserved and cancelled do not travel), load percentage, seat-
kilometres offered and filled, and revenue per seat-kilometre, so
a full short train and an empty long one stop looking alike.

Aggregates cut the same rows by service kind, weekday, departure
band and locomotive, and name the sell-outs (at or over the
sell-out threshold, where a longer formation or a second train
earns its keep) and the near-empty services (where the timetable
is running for nobody).  Everything is derived at read time in two
aggregate queries, however many services the period holds.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .errors import ValidationError
from .store import Store
from .values import format_money, format_time, require_int_range

DEFAULT_SELLOUT_PERCENT = 95
DEFAULT_EMPTY_PERCENT = 10
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _service_rows(store: Store, from_date: date, to_date: date) -> list[dict[str, Any]]:
    services = store.all(
        "SELECT s.id AS id, s.code AS code, s.service_date AS service_date,"
        " s.depart_min AS depart_min, s.kind AS kind, s.status AS status,"
        " f.code AS formation, l.number AS locomotive,"
        " ABS(t.milepost_m - a.milepost_m) AS distance_m,"
        " COALESCE(SUM(v.seats), 0) AS seats"
        " FROM services s"
        " JOIN formations f ON f.id = s.formation_id"
        " JOIN locomotives l ON l.id = f.locomotive_id"
        " JOIN stations a ON a.id = s.from_station_id"
        " JOIN stations t ON t.id = s.to_station_id"
        " LEFT JOIN formation_vehicles fv ON fv.formation_id = f.id"
        " LEFT JOIN vehicles v ON v.id = fv.vehicle_id"
        " WHERE s.service_date BETWEEN ? AND ?"
        " AND s.status IN ('planned', 'confirmed', 'completed')"
        " GROUP BY s.id ORDER BY s.service_date, s.depart_min, s.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    bookings = {
        int(row["service_id"]): row
        for row in store.all(
            "SELECT b.service_id AS service_id,"
            " SUM(CASE WHEN b.status IN ('paid', 'checked_in')"
            "     THEN b.party_size ELSE 0 END) AS passengers,"
            " SUM(CASE WHEN b.status = 'reserved'"
            "     THEN b.party_size ELSE 0 END) AS reserved,"
            " SUM(CASE WHEN b.status IN ('paid', 'checked_in')"
            "     THEN b.total_cents ELSE 0 END) AS revenue_cents,"
            " SUM(CASE WHEN b.status = 'cancelled'"
            "     THEN b.party_size ELSE 0 END) AS cancelled"
            " FROM bookings b JOIN services s ON s.id = b.service_id"
            " WHERE s.service_date BETWEEN ? AND ? GROUP BY b.service_id",
            (from_date.isoformat(), to_date.isoformat()),
        )
    }
    rows = []
    for service in services:
        stats = bookings.get(int(service["id"]), {})
        seats = int(service["seats"])
        passengers = int(stats.get("passengers") or 0)
        distance_m = int(service["distance_m"] or 0)
        revenue = int(stats.get("revenue_cents") or 0)
        seat_km = seats * distance_m / 1000.0
        passenger_km = passengers * distance_m / 1000.0
        rows.append(
            {
                "service": service["code"],
                "service_date": service["service_date"],
                "weekday": WEEKDAYS[
                    date.fromisoformat(str(service["service_date"])).weekday()
                ],
                "depart": format_time(int(service["depart_min"])),
                "depart_min": service["depart_min"],
                "kind": service["kind"],
                "status": service["status"],
                "formation": service["formation"],
                "locomotive": service["locomotive"],
                "seats": seats,
                "passengers": passengers,
                "reserved": int(stats.get("reserved") or 0),
                "cancelled_passengers": int(stats.get("cancelled") or 0),
                "load_percent": (
                    round(100.0 * passengers / seats, 1) if seats else None
                ),
                "distance_m": distance_m,
                "seat_km": round(seat_km, 1),
                "passenger_km": round(passenger_km, 1),
                "revenue_cents": revenue,
                "revenue_per_seat_km_cents": (
                    round(revenue / seat_km, 2) if seat_km else None
                ),
                "revenue_per_passenger_cents": (
                    round(revenue / passengers, 1) if passengers else None
                ),
            }
        )
    return rows


def _aggregate(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        group = groups.setdefault(
            str(row[key]),
            {
                key: row[key],
                "services": 0,
                "seats": 0,
                "passengers": 0,
                "revenue_cents": 0,
                "seat_km": 0.0,
                "passenger_km": 0.0,
            },
        )
        group["services"] += 1
        group["seats"] += int(row["seats"])
        group["passengers"] += int(row["passengers"])
        group["revenue_cents"] += int(row["revenue_cents"])
        group["seat_km"] += float(row["seat_km"])
        group["passenger_km"] += float(row["passenger_km"])
    result = []
    for group in groups.values():
        group["load_percent"] = (
            round(100.0 * int(group["passengers"]) / int(group["seats"]), 1)
            if int(group["seats"])
            else None
        )
        group["seat_km"] = round(float(group["seat_km"]), 1)
        group["passenger_km"] = round(float(group["passenger_km"]), 1)
        group["revenue_per_seat_km_cents"] = (
            round(int(group["revenue_cents"]) / float(group["seat_km"]), 2)
            if float(group["seat_km"])
            else None
        )
        result.append(group)
    result.sort(key=lambda g: str(g[key]))
    return result


def _band(row: dict[str, Any]) -> str:
    hour = int(row["depart_min"]) // 60
    if hour < 10:
        return "morning"
    if hour < 14:
        return "midday"
    if hour < 18:
        return "afternoon"
    return "evening"


def load_report(
    store: Store,
    *,
    from_date: date,
    to_date: date,
    sellout_percent: int = DEFAULT_SELLOUT_PERCENT,
    empty_percent: int = DEFAULT_EMPTY_PERCENT,
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("period end is before its start")
    require_int_range(sellout_percent, what="sell-out percent", low=1, high=100)
    require_int_range(empty_percent, what="empty percent", low=0, high=99)
    if empty_percent >= sellout_percent:
        raise ValidationError("empty threshold must be below sell-out threshold")
    rows = _service_rows(store, from_date, to_date)
    for row in rows:
        row["band"] = _band(row)
    seats = sum(int(r["seats"]) for r in rows)
    passengers = sum(int(r["passengers"]) for r in rows)
    revenue = sum(int(r["revenue_cents"]) for r in rows)
    seat_km = round(sum(float(r["seat_km"]) for r in rows), 1)
    passenger_km = round(sum(float(r["passenger_km"]) for r in rows), 1)
    sellouts = [
        r
        for r in rows
        if r["load_percent"] is not None and float(r["load_percent"]) >= sellout_percent
    ]
    near_empty = [
        r
        for r in rows
        if r["load_percent"] is not None
        and float(r["load_percent"]) <= empty_percent
        and int(r["seats"]) > 0
    ]
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "services": len(rows),
        "seats_offered": seats,
        "passengers": passengers,
        "load_percent": (round(100.0 * passengers / seats, 1) if seats else None),
        "seat_km": seat_km,
        "passenger_km": passenger_km,
        "empty_seat_km": round(seat_km - passenger_km, 1),
        "revenue_cents": revenue,
        "revenue": format_money(revenue),
        "revenue_per_seat_km_cents": (round(revenue / seat_km, 2) if seat_km else None),
        "by_kind": _aggregate(rows, "kind"),
        "by_weekday": _aggregate(rows, "weekday"),
        "by_band": _aggregate(rows, "band"),
        "by_locomotive": _aggregate(rows, "locomotive"),
        "sellouts": sellouts,
        "near_empty": near_empty,
        "rows": rows,
    }


def service_load(
    store: Store, *, from_date: date, to_date: date, limit: int = 20
) -> dict[str, Any]:
    """The fullest services in a period, for formation planning."""
    require_int_range(limit, what="limit", low=1, high=200)
    report = load_report(store, from_date=from_date, to_date=to_date)
    ranked = sorted(
        report["rows"],
        key=lambda r: (
            -(float(r["load_percent"]) if r["load_percent"] is not None else -1),
            str(r["service_date"]),
        ),
    )
    return {
        "from": report["from"],
        "to": report["to"],
        "fullest": ranked[:limit],
        "count": min(len(ranked), limit),
    }
