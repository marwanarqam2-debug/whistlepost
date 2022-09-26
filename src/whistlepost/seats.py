"""Reserved seats: named seats in a named carriage, for a small fee.

A booking already holds its party's worth of the train in the
abstract.  Reserving seats pins that promise down: these seat numbers,
in this carriage of the formation actually running, are yours.  Seats
can be named explicitly or auto-assigned as the first contiguous block
that keeps the party together in one carriage -- splitting a family
across the train to satisfy an algorithm is not a service.

The rules are the railway's, not the database's alone: no more
reserved seats than the party, no reserving on a cancelled booking or
a train that has already run, and a seat whose booking was cancelled
quietly returns to the pool for the next party.  The fee is paid
exactly for the booking's held seats together; releasing paid seats
two or more days out refunds in full, inside that the fee is kept.
The seat map is what the guard prints before departure.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import require_actor
from .stock import get_vehicle
from .store import Store, lookup_code_or_id, now_iso
from .tickets import get_booking
from .trains import formation_vehicles, get_service

STATUSES = ("held", "paid", "released")
LIVE_STATUSES = ("held", "paid")
FEE_CENTS_PER_SEAT = 200
FULL_REFUND_DAYS = 2


def get_reservation(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "seat_reservations", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such seat reservation: {ref!r}")
    return row


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    booking = get_booking(store, int(row["booking_id"]))
    service = get_service(store, int(row["service_id"]))
    vehicle = get_vehicle(store, int(row["vehicle_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "booking": booking["reference"],
        "customer": booking["customer_name"],
        "service": service["code"],
        "service_date": service["service_date"],
        "vehicle": vehicle["number"],
        "seat_number": row["seat_number"],
        "fee_cents": row["fee_cents"],
        "status": row["status"],
        "paid_cents": row["paid_cents"],
        "refund_cents": row["refund_cents"],
        "released_on": row["released_on"],
        "release_reason": row["release_reason"] or None,
    }


def _carriages(store: Store, service: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        v
        for v in formation_vehicles(store, int(service["formation_id"]))
        if v["kind"] == "carriage"
    ]


def _taken(store: Store, service_id: int, vehicle_id: int) -> dict[int, dict[str, Any]]:
    """Live seat holders, ignoring seats of cancelled bookings."""
    rows = store.all(
        "SELECT sr.* FROM seat_reservations sr"
        " JOIN bookings b ON b.id = sr.booking_id"
        " WHERE sr.service_id = ? AND sr.vehicle_id = ?"
        " AND sr.status IN ('held', 'paid')"
        " AND b.status IN ('reserved', 'paid', 'checked_in')",
        (service_id, vehicle_id),
    )
    return {int(r["seat_number"]): r for r in rows}


def _sweep_cancelled(store: Store, service_id: int, on: date) -> int:
    """Return seats of cancelled bookings to the pool, on the record."""
    rows = store.all(
        "SELECT sr.id FROM seat_reservations sr"
        " JOIN bookings b ON b.id = sr.booking_id"
        " WHERE sr.service_id = ? AND sr.status IN ('held', 'paid')"
        " AND b.status = 'cancelled'",
        (service_id,),
    )
    for row in rows:
        store.execute(
            "UPDATE seat_reservations SET status = 'released',"
            " released_on = ?, release_reason = 'booking cancelled'"
            " WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
    return len(rows)


def _booking_live_seats(store: Store, booking_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM seat_reservations WHERE booking_id = ?"
        " AND status IN ('held', 'paid') ORDER BY vehicle_id, seat_number",
        (booking_id,),
    )


def _check_reservable(
    store: Store, booking: dict[str, Any], on: date
) -> dict[str, Any]:
    if booking["status"] not in ("reserved", "paid", "checked_in"):
        raise ConflictError(
            f"booking {booking['reference']} is {booking['status']};"
            " its seats cannot be reserved"
        )
    service = get_service(store, int(booking["service_id"]))
    if service["status"] in ("cancelled", "completed"):
        raise ConflictError(
            f"service {service['code']} is {service['status']};"
            " seat reservations are closed"
        )
    if str(service["service_date"]) < on.isoformat():
        raise ValidationError(
            f"service {service['code']} ran on {service['service_date']};"
            " reserving seats afterwards helps nobody"
        )
    return service


def _insert_seats(
    store: Store,
    actor: str,
    booking: dict[str, Any],
    service: dict[str, Any],
    vehicle: dict[str, Any],
    seat_numbers: list[int],
) -> list[dict[str, Any]]:
    created = []
    for seat in seat_numbers:
        code = next_code(store, "seat_reservations", "SEAT")
        try:
            reservation_id = store.execute(
                "INSERT INTO seat_reservations (code, booking_id,"
                " service_id, vehicle_id, seat_number, fee_cents,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    booking["id"],
                    service["id"],
                    vehicle["id"],
                    seat,
                    FEE_CENTS_PER_SEAT,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"seat {seat} in {vehicle['number']} was just taken"
            ) from exc
        created.append(get_reservation(store, reservation_id))
    store.audit(
        actor,
        "seat.reserve",
        "booking",
        int(booking["id"]),
        {
            "vehicle": vehicle["number"],
            "seats": seat_numbers,
            "fee_cents": FEE_CENTS_PER_SEAT * len(seat_numbers),
        },
    )
    return [_view(store, row) for row in created]


def _party_room(store: Store, booking: dict[str, Any], wanted: int) -> None:
    held = len(_booking_live_seats(store, int(booking["id"])))
    if held + wanted > int(booking["party_size"]):
        raise ValidationError(
            f"booking {booking['reference']} is a party of"
            f" {booking['party_size']} with {held} seats already reserved;"
            f" {wanted} more would seat strangers"
        )


def reserve_seats(
    store: Store,
    actor: str | None,
    *,
    booking_ref: str | int,
    vehicle_ref: str | int,
    seat_numbers: list[int],
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if not seat_numbers:
        raise ValidationError("name at least one seat number")
    if len(set(seat_numbers)) != len(seat_numbers):
        raise ValidationError("the same seat is named twice")
    with store.write():
        booking = get_booking(store, booking_ref)
        service = _check_reservable(store, booking, on)
        _sweep_cancelled(store, int(service["id"]), on)
        vehicle = get_vehicle(store, vehicle_ref)
        carriages = {int(v["id"]): v for v in _carriages(store, service)}
        if int(vehicle["id"]) not in carriages:
            raise ConflictError(
                f"{vehicle['number']} is not a carriage on service"
                f" {service['code']}; its seats cannot be reserved"
            )
        vehicle = carriages[int(vehicle["id"])]
        _party_room(store, booking, len(seat_numbers))
        taken = _taken(store, int(service["id"]), int(vehicle["id"]))
        for seat in seat_numbers:
            if not 1 <= seat <= int(vehicle["seats"]):
                raise ValidationError(
                    f"{vehicle['number']} has seats 1-{vehicle['seats']};"
                    f" there is no seat {seat}"
                )
            if seat in taken:
                holder = get_booking(store, int(taken[seat]["booking_id"]))
                raise ConflictError(
                    f"seat {seat} in {vehicle['number']} is already"
                    f" reserved for booking {holder['reference']}"
                )
        reservations = _insert_seats(
            store, actor, booking, service, vehicle, sorted(seat_numbers)
        )
        return {
            "booking": booking["reference"],
            "vehicle": vehicle["number"],
            "reservations": reservations,
            "fee_cents": sum(r["fee_cents"] for r in reservations),
        }


def auto_reserve(
    store: Store,
    actor: str | None,
    *,
    booking_ref: str | int,
    count: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """First contiguous block that keeps the party together."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        booking = get_booking(store, booking_ref)
        service = _check_reservable(store, booking, on)
        _sweep_cancelled(store, int(service["id"]), on)
        held = len(_booking_live_seats(store, int(booking["id"])))
        wanted = int(booking["party_size"]) - held if count is None else count
        if wanted < 1:
            raise ValidationError(
                f"booking {booking['reference']} already has every seat" " reserved"
                if held
                else "reserve at least one seat"
            )
        _party_room(store, booking, wanted)
        for vehicle in _carriages(store, service):
            taken = _taken(store, int(service["id"]), int(vehicle["id"]))
            run_start: int | None = None
            for seat in range(1, int(vehicle["seats"]) + 2):
                if seat <= int(vehicle["seats"]) and seat not in taken:
                    if run_start is None:
                        run_start = seat
                    if seat - run_start + 1 == wanted:
                        block = list(range(run_start, seat + 1))
                        reservations = _insert_seats(
                            store, actor, booking, service, vehicle, block
                        )
                        return {
                            "booking": booking["reference"],
                            "vehicle": vehicle["number"],
                            "reservations": reservations,
                            "fee_cents": sum(r["fee_cents"] for r in reservations),
                        }
                else:
                    run_start = None
        raise ConflictError(
            f"no carriage on service {service['code']} has {wanted}"
            " contiguous free seats; name seats explicitly to split"
            " the party"
        )


def pay_seats(
    store: Store,
    actor: str | None,
    *,
    booking_ref: str | int,
    amount_cents: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        booking = get_booking(store, booking_ref)
        held = [
            r
            for r in _booking_live_seats(store, int(booking["id"]))
            if r["status"] == "held"
        ]
        if not held:
            raise ConflictError(
                f"booking {booking['reference']} has no unpaid reserved seats"
            )
        due = sum(int(r["fee_cents"]) for r in held)
        if amount_cents != due:
            raise ValidationError(
                f"{len(held)} held seats cost {due} cents;"
                f" {amount_cents} is not exact payment"
            )
        for row in held:
            store.execute(
                "UPDATE seat_reservations SET status = 'paid',"
                " paid_cents = ?, paid_on = ? WHERE id = ?",
                (int(row["fee_cents"]), on.isoformat(), row["id"]),
            )
        store.audit(
            actor,
            "seat.pay",
            "booking",
            int(booking["id"]),
            {"seats": len(held), "amount_cents": due},
        )
        return {
            "booking": booking["reference"],
            "reservations": [
                _view(store, get_reservation(store, int(r["id"]))) for r in held
            ],
            "paid_cents": due,
        }


def release_seats(
    store: Store,
    actor: str | None,
    *,
    booking_ref: str | int,
    codes: list[str] | None = None,
    reason: str = "released by holder",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        booking = get_booking(store, booking_ref)
        service = get_service(store, int(booking["service_id"]))
        live = _booking_live_seats(store, int(booking["id"]))
        if codes:
            wanted = {c.strip().upper() for c in codes}
            chosen = [r for r in live if str(r["code"]) in wanted]
            missing = wanted - {str(r["code"]) for r in chosen}
            if missing:
                raise NotFoundError(
                    f"booking {booking['reference']} holds no live"
                    f" reservation {', '.join(sorted(missing))}"
                )
        else:
            chosen = live
        if not chosen:
            raise ConflictError(
                f"booking {booking['reference']} has no reserved seats" " to release"
            )
        service_day = date.fromisoformat(str(service["service_date"]))
        refundable = (service_day - on).days >= FULL_REFUND_DAYS
        released = []
        total_refund = 0
        for row in chosen:
            refund = int(row["paid_cents"] or 0) if refundable else 0
            total_refund += refund
            store.execute(
                "UPDATE seat_reservations SET status = 'released',"
                " refund_cents = ?, released_on = ?, release_reason = ?"
                " WHERE id = ?",
                (refund, on.isoformat(), reason, row["id"]),
            )
            released.append(_view(store, get_reservation(store, int(row["id"]))))
        store.audit(
            actor,
            "seat.release",
            "booking",
            int(booking["id"]),
            {"seats": len(released), "refund_cents": total_refund},
        )
        return {
            "booking": booking["reference"],
            "reservations": released,
            "refund_cents": total_refund,
        }


def booking_seats(store: Store, booking_ref: str | int) -> dict[str, Any]:
    booking = get_booking(store, booking_ref)
    rows = store.all(
        "SELECT * FROM seat_reservations WHERE booking_id = ?" " ORDER BY id",
        (booking["id"],),
    )
    return {
        "booking": booking["reference"],
        "party_size": booking["party_size"],
        "reservations": [_view(store, row) for row in rows],
    }


def seat_map(
    store: Store, service_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    service = get_service(store, service_ref, on=on)
    carriages = []
    total_seats = 0
    total_reserved = 0
    for vehicle in _carriages(store, service):
        taken = _taken(store, int(service["id"]), int(vehicle["id"]))
        total_seats += int(vehicle["seats"])
        total_reserved += len(taken)
        carriages.append(
            {
                "vehicle": vehicle["number"],
                "position": vehicle["position"],
                "seats": vehicle["seats"],
                "reserved": sorted(taken),
                "reserved_count": len(taken),
                "free_count": int(vehicle["seats"]) - len(taken),
            }
        )
    return {
        "service": service["code"],
        "service_date": service["service_date"],
        "carriages": carriages,
        "seats": total_seats,
        "reserved": total_reserved,
        "free": total_seats - total_reserved,
    }


def seat_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT sr.* FROM seat_reservations sr"
        " JOIN services s ON s.id = sr.service_id"
        " WHERE s.service_date BETWEEN ? AND ? ORDER BY sr.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    live = [r for r in rows if r["status"] in LIVE_STATUSES]
    services = store.all(
        "SELECT * FROM services WHERE service_date BETWEEN ? AND ?"
        " AND status IN ('planned', 'confirmed', 'completed')"
        " ORDER BY service_date, id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    capacity = sum(
        int(v["seats"]) for service in services for v in _carriages(store, service)
    )
    by_vehicle: dict[str, dict[str, Any]] = {}
    for row in live:
        number = str(get_vehicle(store, int(row["vehicle_id"]))["number"])
        bucket = by_vehicle.setdefault(
            number, {"vehicle": number, "reserved": 0, "fees_cents": 0}
        )
        bucket["reserved"] += 1
        if row["paid_cents"] is not None:
            bucket["fees_cents"] += int(row["paid_cents"])
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "services": len(services),
        "capacity_seats": capacity,
        "reservations": len(rows),
        "live_reserved": len(live),
        "released": sum(1 for r in rows if r["status"] == "released"),
        "reserved_share_percent": (
            round(100.0 * len(live) / capacity, 1) if capacity else 0.0
        ),
        "fees_cents": sum(
            int(r["paid_cents"]) for r in rows if r["paid_cents"] is not None
        ),
        "refunds_cents": sum(int(r["refund_cents"]) for r in rows),
        "by_vehicle": sorted(
            by_vehicle.values(), key=lambda b: (-b["reserved"], b["vehicle"])
        ),
    }
