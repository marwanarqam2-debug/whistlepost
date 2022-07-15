"""Cycles and bulky items: reserving space in the guard's van.

A heritage train has finite room for things that are not passengers.
Space is derived from the formation actually running: a brake van
takes six cycle spaces, a van ten, and each carriage two (the
vestibule hooks). A tandem counts double, a folding cycle or pram
counts one but travels free, and large luggage counts one at a small
fee. Reservations hang off a ticket booking, name boarding and
alighting stations on the route, and cannot exceed what the party
could plausibly bring (one cycle per passenger, two large cases each).

When the van is full the reservation waitlists in order instead of
being refused; a cancellation promotes the longest-waiting party that
fits, in the same transaction, so freed space is never lost or
double-promised. Fees are snapshotted at reservation; cancelling
refunds by notice (a week or more in full, two days half, inside
that nothing), and a paid reservation that never shows keeps its fee.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .billing import next_code
from .errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import check_journey_stations, get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .tickets import get_booking
from .trains import formation_vehicles, get_service
from .values import format_money, require_int_range

ITEM_KINDS = ("cycle", "tandem", "folding_cycle", "pram", "large_luggage")
STATUSES = (
    "waitlisted",
    "reserved",
    "paid",
    "loaded",
    "collected",
    "cancelled",
    "no_show",
)
PAYMENT_METHODS = ("cash", "card", "bank")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "waitlisted": ("reserved", "cancelled"),
    "reserved": ("paid", "cancelled"),
    "paid": ("loaded", "cancelled", "no_show"),
    "loaded": ("collected",),
    "collected": (),
    "cancelled": (),
    "no_show": (),
}
# Spaces each item occupies and the fee per item, in cents.
SPACES_PER_ITEM = {
    "cycle": 1,
    "tandem": 2,
    "folding_cycle": 1,
    "pram": 1,
    "large_luggage": 1,
}
FEE_CENTS = {
    "cycle": 500,
    "tandem": 800,
    "folding_cycle": 0,
    "pram": 0,
    "large_luggage": 300,
}
VEHICLE_SPACES = {"brake_van": 6, "van": 10, "carriage": 2, "wagon": 0}
_LIVE = ("reserved", "paid", "loaded")


def get_reservation(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "cycle_reservations",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such cycle reservation: {ref!r}")
    return row


def van_capacity(store: Store, service: dict[str, Any]) -> int:
    vehicles = formation_vehicles(store, int(service["formation_id"]))
    return sum(VEHICLE_SPACES.get(v["kind"], 0) for v in vehicles)


def _spaces_taken(store: Store, service_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(r.spaces), 0) AS n FROM cycle_reservations r"
        " JOIN bookings b ON b.id = r.booking_id"
        " WHERE b.service_id = ? AND r.status IN ('reserved', 'paid', 'loaded')",
        (service_id,),
    )
    return int(row["n"]) if row else 0


def _waitlist_position(store: Store, row: dict[str, Any]) -> int | None:
    if row["status"] != "waitlisted":
        return None
    booking = get_booking(store, int(row["booking_id"]))
    rows = store.all(
        "SELECT r.id FROM cycle_reservations r"
        " JOIN bookings b ON b.id = r.booking_id"
        " WHERE b.service_id = ? AND r.status = 'waitlisted' ORDER BY r.id",
        (booking["service_id"],),
    )
    for index, entry in enumerate(rows, start=1):
        if entry["id"] == row["id"]:
            return index
    return None


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    booking = get_booking(store, int(row["booking_id"]))
    service = get_service(store, int(booking["service_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "booking": booking["reference"],
        "service": service["code"],
        "service_date": service["service_date"],
        "board_station": get_station(store, int(row["board_station_id"]))["code"],
        "alight_station": get_station(store, int(row["alight_station_id"]))["code"],
        "item_kind": row["item_kind"],
        "quantity": row["quantity"],
        "spaces": row["spaces"],
        "fee_cents": row["fee_cents"],
        "fee": format_money(int(row["fee_cents"])),
        "status": row["status"],
        "waitlist_position": _waitlist_position(store, row),
        "paid_cents": row["paid_cents"],
        "refund_cents": row["refund_cents"],
        "payment_method": row["payment_method"] or None,
        "notes": row["notes"] or None,
    }


def availability(
    store: Store, service_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    service = get_service(store, service_ref, on=on)
    capacity = van_capacity(store, service)
    taken = _spaces_taken(store, int(service["id"]))
    waiting = store.one(
        "SELECT COUNT(*) AS n FROM cycle_reservations r"
        " JOIN bookings b ON b.id = r.booking_id"
        " WHERE b.service_id = ? AND r.status = 'waitlisted'",
        (service["id"],),
    )
    return {
        "service": service["code"],
        "service_date": service["service_date"],
        "capacity_spaces": capacity,
        "taken_spaces": taken,
        "available_spaces": capacity - taken,
        "waitlisted": int(waiting["n"]) if waiting else 0,
    }


def _party_limit(item_kind: str, party_size: int) -> int:
    if item_kind == "large_luggage":
        return 2 * party_size
    if item_kind == "tandem":
        return max(1, party_size // 2)
    return party_size


def reserve(
    store: Store,
    actor: str | None,
    *,
    booking_ref: str | int,
    board_station: str | int,
    alight_station: str | int,
    item_kind: str,
    quantity: int = 1,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if item_kind not in ITEM_KINDS:
        raise ValidationError(f"item kind must be one of {ITEM_KINDS}")
    require_int_range(quantity, what="quantity", low=1, high=50)
    on = on or date.today()
    with store.write():
        booking = get_booking(store, booking_ref)
        service = get_service(store, int(booking["service_id"]))
        if booking["status"] == "cancelled":
            raise ConflictError(f"booking {booking['reference']} is cancelled")
        if service["status"] in ("cancelled", "completed"):
            raise ConflictError(f"service {service['code']} is {service['status']}")
        travel = date.fromisoformat(service["service_date"])
        if on > travel:
            raise ValidationError("cannot reserve van space after travel")
        limit = _party_limit(item_kind, int(booking["party_size"]))
        if quantity > limit:
            raise ValidationError(
                f"a party of {booking['party_size']} may bring at most"
                f" {limit} x {item_kind}, not {quantity}"
            )
        board = get_station(store, board_station)
        alight = get_station(store, alight_station)
        problems = check_journey_stations(store, service, board, alight)
        if problems:
            raise ValidationError("; ".join(problems))
        spaces = SPACES_PER_ITEM[item_kind] * quantity
        capacity = van_capacity(store, service)
        if spaces > capacity:
            raise ValidationError(
                f"{spaces} spaces can never fit {service['code']}'s"
                f" {capacity} van spaces"
            )
        taken = _spaces_taken(store, int(service["id"]))
        status = "reserved" if taken + spaces <= capacity else "waitlisted"
        code = next_code(store, "cycle_reservations", "CYC")
        try:
            reservation_id = store.execute(
                "INSERT INTO cycle_reservations (code, booking_id,"
                " board_station_id, alight_station_id, item_kind, quantity,"
                " spaces, fee_cents, status, reserved_on, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    booking["id"],
                    board["id"],
                    alight["id"],
                    item_kind,
                    quantity,
                    spaces,
                    FEE_CENTS[item_kind] * quantity,
                    status,
                    on.isoformat(),
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"cycle reservation code already exists: {code}"
            ) from exc
        store.audit(
            actor,
            "cycle.reserve",
            "cycle_reservation",
            reservation_id,
            {"code": code, "item_kind": item_kind, "status": status},
        )
        return _view(store, get_reservation(store, reservation_id))


def list_reservations(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"unknown cycle reservation status: {status!r}")
    sql = (
        "SELECT r.* FROM cycle_reservations r"
        " JOIN bookings b ON b.id = r.booking_id"
        " JOIN services s ON s.id = b.service_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if status is not None:
        sql += " AND r.status = ?"
        params.append(status)
    if on is not None:
        sql += " AND s.service_date = ?"
        params.append(on.isoformat())
    sql += " ORDER BY s.service_date, s.depart_min, r.id"
    return [_view(store, row) for row in store.all(sql, tuple(params))]


def show_reservation(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_reservation(store, ref))


def _promote_waitlist(store: Store, actor: str, service_id: int) -> list[str]:
    """Promote waiting parties that now fit, longest-waiting first."""
    service = get_service(store, service_id)
    capacity = van_capacity(store, service)
    promoted: list[str] = []
    while True:
        taken = _spaces_taken(store, service_id)
        waiting = store.all(
            "SELECT r.* FROM cycle_reservations r"
            " JOIN bookings b ON b.id = r.booking_id"
            " WHERE b.service_id = ? AND r.status = 'waitlisted'"
            " ORDER BY r.id",
            (service_id,),
        )
        nxt = next((r for r in waiting if taken + int(r["spaces"]) <= capacity), None)
        if nxt is None:
            return promoted
        store.execute(
            "UPDATE cycle_reservations SET status = 'reserved' WHERE id = ?",
            (nxt["id"],),
        )
        store.audit(
            actor,
            "cycle.promote",
            "cycle_reservation",
            int(nxt["id"]),
            {"code": nxt["code"]},
        )
        promoted.append(str(nxt["code"]))


def pay(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    method: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if method not in PAYMENT_METHODS:
        raise ValidationError(f"payment method must be one of {PAYMENT_METHODS}")
    on = on or date.today()
    with store.write():
        row = get_reservation(store, ref)
        check_transition("cycle reservation", row["status"], "paid", _TRANSITIONS)
        if amount_cents != int(row["fee_cents"]):
            raise ConflictError(
                f"reservation {row['code']} fee is"
                f" {format_money(int(row['fee_cents']))}; payment must be exact"
            )
        store.execute(
            "UPDATE cycle_reservations SET status = 'paid', paid_on = ?,"
            " paid_cents = ?, payment_method = ? WHERE id = ?",
            (on.isoformat(), amount_cents, method, row["id"]),
        )
        store.audit(
            actor,
            "cycle.pay",
            "cycle_reservation",
            int(row["id"]),
            {"code": row["code"], "amount_cents": amount_cents},
        )
        return _view(store, get_reservation(store, int(row["id"])))


def refund_for(fee_cents: int, *, days_before: int) -> int:
    """Cancellation refund by notice: week full, two days half."""
    if days_before >= 7:
        return fee_cents
    if days_before >= 2:
        return fee_cents // 2
    return 0


def cancel(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_reservation(store, ref)
        check_transition("cycle reservation", row["status"], "cancelled", _TRANSITIONS)
        booking = get_booking(store, int(row["booking_id"]))
        service = get_service(store, int(booking["service_id"]))
        travel = date.fromisoformat(service["service_date"])
        refund = 0
        if row["status"] == "paid":
            refund = refund_for(int(row["paid_cents"]), days_before=(travel - on).days)
        store.execute(
            "UPDATE cycle_reservations SET status = 'cancelled',"
            " cancelled_on = ?, refund_cents = ? WHERE id = ?",
            (on.isoformat(), refund, row["id"]),
        )
        store.audit(
            actor,
            "cycle.cancel",
            "cycle_reservation",
            int(row["id"]),
            {"code": row["code"], "refund_cents": refund},
        )
        promoted = _promote_waitlist(store, actor, int(service["id"]))
        view = _view(store, get_reservation(store, int(row["id"])))
        view["promoted"] = promoted
        return view


def set_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    status: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Loaded, collected or no-show, on the day itself or later."""
    actor = require_actor(actor)
    if status not in ("loaded", "collected", "no_show"):
        raise ValidationError(f"unknown cycle outcome: {status!r}")
    on = on or date.today()
    with store.write():
        row = get_reservation(store, ref)
        check_transition("cycle reservation", row["status"], status, _TRANSITIONS)
        booking = get_booking(store, int(row["booking_id"]))
        service = get_service(store, int(booking["service_id"]))
        travel = date.fromisoformat(service["service_date"])
        if on < travel:
            raise ValidationError(
                f"the train runs {travel.isoformat()};"
                f" items cannot be {status} on {on.isoformat()}"
            )
        store.execute(
            "UPDATE cycle_reservations SET status = ?, closed_on = ?" " WHERE id = ?",
            (status, on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            f"cycle.{status}",
            "cycle_reservation",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _view(store, get_reservation(store, int(row["id"])))


def cycle_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end precedes its start")
    rows = store.all(
        "SELECT r.* FROM cycle_reservations r"
        " JOIN bookings b ON b.id = r.booking_id"
        " JOIN services s ON s.id = b.service_id"
        " WHERE s.service_date BETWEEN ? AND ? ORDER BY r.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_kind: dict[str, dict[str, int]] = {
        kind: {"reservations": 0, "items": 0, "spaces": 0} for kind in ITEM_KINDS
    }
    by_status: dict[str, int] = {status: 0 for status in STATUSES}
    collected = refunds = 0
    for row in rows:
        entry = by_kind[row["item_kind"]]
        entry["reservations"] += 1
        entry["items"] += int(row["quantity"])
        if row["status"] in _LIVE or row["status"] == "collected":
            entry["spaces"] += int(row["spaces"])
        by_status[row["status"]] += 1
        collected += int(row["paid_cents"])
        refunds += int(row["refund_cents"])
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "reservations": len(rows),
        "by_kind": [{"item_kind": kind, **by_kind[kind]} for kind in ITEM_KINDS],
        "by_status": [
            {"status": status, "reservations": by_status[status]} for status in STATUSES
        ],
        "collected_cents": collected,
        "refunds_cents": refunds,
        "net_cents": collected - refunds,
        "waitlisted": by_status["waitlisted"],
        "no_shows": by_status["no_show"],
    }
