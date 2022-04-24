"""Fares and passenger bookings against a service's seats.

A fare product is a category (adult/child/senior/member/group) and a
journey shape (single/return/day rover) at a fixed price; group fares
carry a minimum party size. A booking reserves seats on one service
at the fare's price *at booking time* — later fare changes never
rewrite sold tickets. Capacity is the formation's carriage seats, and
the check runs inside the write transaction so two clerks cannot
oversell the last seats.

Lifecycle: reserved -> paid -> checked_in, with cancellation from
reserved (free) or paid (refund by notice: full at a week or more,
half at two days or more, none inside two days).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .trains import formation_vehicles, get_formation, get_service
from .values import (
    format_money,
    format_time,
    normalize_code,
    require_int_range,
    require_text,
)

FARE_CATEGORIES = ("adult", "child", "senior", "member", "group")
JOURNEY_KINDS = ("single", "return", "day_rover")
FARE_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
BOOKING_STATUSES: dict[str, tuple[str, ...]] = {
    "reserved": ("paid", "cancelled"),
    "paid": ("checked_in", "cancelled"),
    "checked_in": (),
    "cancelled": (),
}
SEAT_HOLDING = ("reserved", "paid", "checked_in")
MAX_PARTY = 200


def get_fare(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "fares", "code", ref, normalize=lambda s: s.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such fare: {ref!r}")
    return row


def _fare_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "category": row["category"],
        "journey": row["journey"],
        "price_cents": row["price_cents"],
        "price": format_money(row["price_cents"]),
        "group_min": row["group_min"],
        "status": row["status"],
    }


def add_fare(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    category: str,
    journey: str,
    price_cents: int,
    group_min: int = 1,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="fare code")
    name = require_text(name, what="fare name", max_len=120)
    if category not in FARE_CATEGORIES:
        raise ValidationError(f"category must be one of {FARE_CATEGORIES}")
    if journey not in JOURNEY_KINDS:
        raise ValidationError(f"journey must be one of {JOURNEY_KINDS}")
    require_int_range(price_cents, what="price cents", low=0, high=10_000_000)
    require_int_range(group_min, what="group minimum", low=1, high=MAX_PARTY)
    if category == "group" and group_min < 2:
        raise ValidationError("a group fare needs a group minimum of at least 2")
    if category != "group" and group_min != 1:
        raise ValidationError("only group fares carry a group minimum")
    with store.write():
        try:
            fare_id = store.execute(
                "INSERT INTO fares (code, name, category, journey,"
                " price_cents, group_min, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (code, name, category, journey, price_cents, group_min, now_iso()),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"fare code already exists: {code}"
            ) from exc
        store.audit(actor, "fare.add", "fare", fare_id, {"code": code})
        return _fare_view(get_fare(store, fare_id))


def set_fare_price(
    store: Store, actor: str | None, ref: str | int, price_cents: int
) -> dict[str, Any]:
    """Reprice a fare; existing bookings keep their snapshot price."""
    actor = require_actor(actor)
    require_int_range(price_cents, what="price cents", low=0, high=10_000_000)
    with store.write():
        fare = get_fare(store, ref)
        store.execute(
            "UPDATE fares SET price_cents = ? WHERE id = ?", (price_cents, fare["id"])
        )
        store.audit(
            actor,
            "fare.price",
            "fare",
            fare["id"],
            {"from_cents": fare["price_cents"], "to_cents": price_cents},
        )
        return _fare_view(get_fare(store, fare["id"]))


def set_fare_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        fare = get_fare(store, ref)
        check_transition("fare", fare["status"], status, FARE_STATUSES)
        store.execute("UPDATE fares SET status = ? WHERE id = ?", (status, fare["id"]))
        store.audit(
            actor,
            "fare.status",
            "fare",
            fare["id"],
            {"from": fare["status"], "to": status},
        )
        return _fare_view(get_fare(store, fare["id"]))


def list_fares(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in FARE_STATUSES:
        raise ValidationError(f"unknown fare status: {status!r}")
    sql = "SELECT * FROM fares"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY category, journey, code"
    return [_fare_view(r) for r in store.all(sql, params)]


def service_seats(store: Store, service: dict[str, Any]) -> int:
    formation = get_formation(store, service["formation_id"])
    return sum(v["seats"] for v in formation_vehicles(store, formation["id"]))


def seats_taken(
    store: Store,
    service_id: int,
    *,
    exclude_booking: int | None = None,
    exclude_group: int | None = None,
) -> int:
    """Seats held on a service by individual and group bookings alike.

    Group parties hold their seats from provisional onwards, so an
    individual sale can never oversell a train a coach party is on.
    """
    sql = (
        "SELECT COALESCE(SUM(party_size), 0) AS n FROM bookings"
        " WHERE service_id = ? AND status IN ('reserved', 'paid', 'checked_in')"
    )
    params: list[Any] = [service_id]
    if exclude_booking is not None:
        sql += " AND id <> ?"
        params.append(exclude_booking)
    row = store.one(sql, tuple(params))
    taken = int(row["n"]) if row else 0
    group_sql = (
        "SELECT COALESCE(SUM(party_size), 0) AS n FROM group_bookings"
        " WHERE service_id = ? AND status IN"
        " ('provisional', 'deposit_pending', 'confirmed', 'completed')"
    )
    group_params: list[Any] = [service_id]
    if exclude_group is not None:
        group_sql += " AND id <> ?"
        group_params.append(exclude_group)
    group_row = store.one(group_sql, tuple(group_params))
    taken += int(group_row["n"]) if group_row else 0
    event_row = store.one(
        "SELECT COALESCE(SUM(b.party_size), 0) AS n FROM event_bookings b"
        " JOIN event_trains e ON e.id = b.event_id"
        " WHERE e.service_id = ?"
        " AND b.status IN ('reserved', 'paid', 'checked_in')",
        (service_id,),
    )
    return taken + (int(event_row["n"]) if event_row else 0)


def availability(
    store: Store, service_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    service = get_service(store, service_ref, on=on)
    seats = service_seats(store, service)
    taken = seats_taken(store, service["id"])
    return {
        "service": service["code"],
        "service_date": service["service_date"],
        "depart": format_time(service["depart_min"]),
        "seats": seats,
        "taken": taken,
        "available": seats - taken,
        "sold_out": taken >= seats,
    }


def get_booking(store: Store, ref: str | int) -> dict[str, Any]:
    row = None
    if isinstance(ref, str):
        row = store.one(
            "SELECT * FROM bookings WHERE reference = ?", (ref.strip().upper(),)
        )
    if row is None and (isinstance(ref, int) or str(ref).isdigit()):
        row = store.one("SELECT * FROM bookings WHERE id = ?", (int(ref),))
    if row is None:
        raise NotFoundError(f"no such booking: {ref!r}")
    return row


def _booking_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    service = get_service(store, row["service_id"])
    fare = get_fare(store, row["fare_id"])
    return {
        "id": row["id"],
        "reference": row["reference"],
        "service": service["code"],
        "service_date": service["service_date"],
        "depart": format_time(service["depart_min"]),
        "fare": fare["code"],
        "customer": row["customer_name"],
        "contact": row["contact"],
        "party_size": row["party_size"],
        "unit_price_cents": row["unit_price_cents"],
        "total_cents": row["total_cents"],
        "total": format_money(row["total_cents"]),
        "status": row["status"],
        "refund_cents": row["refund_cents"],
    }


def _check_bookable(
    store: Store, service: dict[str, Any], fare: dict[str, Any], party_size: int
) -> None:
    if service["status"] not in ("planned", "confirmed"):
        raise ConflictError(
            f"service {service['code']} is {service['status']}; not bookable"
        )
    if service["kind"] == "empty":
        raise FitnessError(f"service {service['code']} is empty stock, not passenger")
    formation = get_formation(store, service["formation_id"])
    if formation["purpose"] == "freight":
        raise FitnessError("a freight formation carries no passengers")
    event = store.one(
        "SELECT code, title FROM event_trains WHERE service_id = ?"
        " AND status IN ('draft', 'on_sale', 'closed')",
        (service["id"],),
    )
    if event is not None:
        raise ConflictError(
            f"service {service['code']} is special event {event['code']}"
            f" ({event['title']}); book through the event"
        )
    if fare["status"] != "active":
        raise ConflictError(f"fare {fare['code']} is {fare['status']}")
    if party_size < fare["group_min"]:
        raise ValidationError(
            f"fare {fare['code']} needs a party of at least {fare['group_min']}"
        )


def create_booking(
    store: Store,
    actor: str | None,
    *,
    service_ref: str | int,
    fare_ref: str | int,
    customer_name: str,
    party_size: int,
    contact: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    customer_name = require_text(customer_name, what="customer name", max_len=120)
    contact = contact.strip()[:200]
    require_int_range(party_size, what="party size", low=1, high=MAX_PARTY)
    with store.write():
        service = get_service(store, service_ref, on=on)
        fare = get_fare(store, fare_ref)
        _check_bookable(store, service, fare, party_size)
        seats = service_seats(store, service)
        taken = seats_taken(store, service["id"])
        if taken + party_size > seats:
            raise FitnessError(
                f"only {seats - taken} of {seats} seats left on"
                f" {service['code']} ({service['service_date']});"
                f" party of {party_size} does not fit"
            )
        total = fare["price_cents"] * party_size
        booking_id = store.execute(
            "INSERT INTO bookings (reference, service_id, fare_id,"
            " customer_name, contact, party_size, unit_price_cents,"
            " total_cents, created_at) VALUES ('', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                service["id"],
                fare["id"],
                customer_name,
                contact,
                party_size,
                fare["price_cents"],
                total,
                now_iso(),
            ),
        )
        reference = f"WP-{booking_id:06d}"
        store.execute(
            "UPDATE bookings SET reference = ? WHERE id = ?", (reference, booking_id)
        )
        store.audit(
            actor,
            "booking.create",
            "booking",
            booking_id,
            {"reference": reference, "service": service["code"], "party": party_size},
        )
        return _booking_view(store, get_booking(store, booking_id))


def amend_booking(
    store: Store, actor: str | None, ref: str | int, *, party_size: int
) -> dict[str, Any]:
    """Change party size on an unpaid booking, rechecking capacity."""
    actor = require_actor(actor)
    require_int_range(party_size, what="party size", low=1, high=MAX_PARTY)
    with store.write():
        booking = get_booking(store, ref)
        if booking["status"] != "reserved":
            raise ConflictError(
                f"booking {booking['reference']} is {booking['status']};"
                " only reserved bookings can be amended"
            )
        service = get_service(store, booking["service_id"])
        fare = get_fare(store, booking["fare_id"])
        if party_size < fare["group_min"]:
            raise ValidationError(
                f"fare {fare['code']} needs a party of at least {fare['group_min']}"
            )
        seats = service_seats(store, service)
        others = seats_taken(store, service["id"], exclude_booking=booking["id"])
        if others + party_size > seats:
            raise FitnessError(
                f"only {seats - others} seats available; party of"
                f" {party_size} does not fit"
            )
        total = booking["unit_price_cents"] * party_size
        store.execute(
            "UPDATE bookings SET party_size = ?, total_cents = ? WHERE id = ?",
            (party_size, total, booking["id"]),
        )
        store.audit(
            actor,
            "booking.amend",
            "booking",
            booking["id"],
            {"party_from": booking["party_size"], "party_to": party_size},
        )
        return _booking_view(store, get_booking(store, booking["id"]))


def refund_for(booking: dict[str, Any], service: dict[str, Any], on: date) -> int:
    """Refund due if a paid booking is cancelled on ``on``."""
    if booking["status"] != "paid":
        return 0
    days = (date.fromisoformat(service["service_date"]) - on).days
    if days >= 7:
        return int(booking["total_cents"])
    if days >= 2:
        return int(booking["total_cents"]) // 2
    return 0


def set_booking_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        booking = get_booking(store, ref)
        check_transition("booking", booking["status"], status, BOOKING_STATUSES)
        service = get_service(store, booking["service_id"])
        if status == "paid" and service["status"] == "cancelled":
            raise ConflictError(f"service {service['code']} is cancelled")
        refund = refund_for(booking, service, on) if status == "cancelled" else 0
        store.execute(
            "UPDATE bookings SET status = ?, refund_cents = ? WHERE id = ?",
            (status, refund, booking["id"]),
        )
        store.audit(
            actor,
            "booking.status",
            "booking",
            booking["id"],
            {"from": booking["status"], "to": status, "refund_cents": refund},
        )
        return _booking_view(store, get_booking(store, booking["id"]))


def list_bookings(
    store: Store,
    *,
    service_ref: str | int | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in BOOKING_STATUSES:
        raise ValidationError(f"unknown booking status: {status!r}")
    sql = (
        "SELECT b.* FROM bookings b JOIN services s ON s.id = b.service_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if service_ref is not None:
        service = get_service(store, service_ref, on=on)
        sql += " AND b.service_id = ?"
        params.append(service["id"])
    if status is not None:
        sql += " AND b.status = ?"
        params.append(status)
    sql += " ORDER BY s.service_date, s.depart_min, b.id"
    return [_booking_view(store, r) for r in store.all(sql, tuple(params))]


def show_booking(store: Store, ref: str | int) -> dict[str, Any]:
    return _booking_view(store, get_booking(store, ref))


def revenue_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    """Paid takings, refunds and passengers over a date range."""
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT b.status AS status, b.party_size AS party_size,"
        " b.total_cents AS total_cents, b.refund_cents AS refund_cents,"
        " f.category AS category"
        " FROM bookings b JOIN services s ON s.id = b.service_id"
        " JOIN fares f ON f.id = b.fare_id"
        " WHERE s.service_date BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_category: dict[str, dict[str, int]] = {}
    gross = refunds = passengers = bookings = 0
    for row in rows:
        if row["status"] in ("paid", "checked_in"):
            gross += row["total_cents"]
            passengers += row["party_size"]
            bookings += 1
            bucket = by_category.setdefault(
                row["category"], {"bookings": 0, "passengers": 0, "gross_cents": 0}
            )
            bucket["bookings"] += 1
            bucket["passengers"] += row["party_size"]
            bucket["gross_cents"] += row["total_cents"]
        elif row["status"] == "cancelled":
            refunds += row["refund_cents"]
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "bookings": bookings,
        "passengers": passengers,
        "gross_cents": gross,
        "gross": format_money(gross),
        "refunds_cents": refunds,
        "net_cents": gross - refunds,
        "net": format_money(gross - refunds),
        "by_category": [
            {"category": category, **values}
            for category, values in sorted(by_category.items())
        ],
    }
