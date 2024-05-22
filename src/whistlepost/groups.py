"""Group bookings: coach parties, schools and societies on a service.

A group is not a big individual booking. It is booked by a customer
(an organisation, usually) against several fare lines at once — thirty
children and four adults, say — with one free organiser place per
twenty paying passengers, an optional reserved carriage, and money
that moves in stages: a provisional hold while the organiser gathers
numbers, a 25% deposit invoice to confirm, and a balance invoice due
before the day. The hold expires if the deposit is never requested,
freeing the seats; cancelling after money has moved applies notice
tiers against the whole value, settling the deposit and balance
invoices through billing's once-only charges.

Group seats count against the same formation capacity as individual
tickets from the moment the provisional hold is placed, so the two
sales channels can never oversell the train between them.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from . import billing, tickets
from .errors import ConflictError, FitnessError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .stock import get_vehicle
from .store import Store, lookup_code_or_id, next_code, now_iso
from .trains import formation_vehicles, get_formation, get_service
from .values import format_money, format_time, normalize_code, require_int_range

GROUP_STATUSES = (
    "provisional",
    "deposit_pending",
    "confirmed",
    "completed",
    "cancelled",
    "expired",
)
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "provisional": ("deposit_pending", "cancelled", "expired"),
    "deposit_pending": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
    "expired": (),
}
CHARGE_SOURCES = ("group_deposit", "group_balance", "group_cancellation")
MIN_PAYING = 10
FREE_PLACE_EVERY = 20
DEPOSIT_PERCENT = 25
HOLD_DAYS = 14
SEAT_HOLDING = ("provisional", "deposit_pending", "confirmed", "completed")


def get_group(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "group_bookings", "code", ref, normalize=normalize_code
    )
    if row is None:
        raise NotFoundError(f"no such group booking: {ref!r}")
    return row


def _lines(store: Store, group_id: int) -> list[dict[str, Any]]:
    rows = store.all(
        "SELECT l.*, f.code AS fare_code FROM group_booking_lines l"
        " JOIN fares f ON f.id = l.fare_id"
        " WHERE l.group_booking_id = ? ORDER BY f.code",
        (group_id,),
    )
    return [
        {
            "fare": row["fare_code"],
            "quantity": row["quantity"],
            "unit_price_cents": row["unit_price_cents"],
            "amount_cents": row["amount_cents"],
        }
        for row in rows
    ]


def _group_view(
    store: Store, row: dict[str, Any], *, detail: bool = False
) -> dict[str, Any]:
    customer = billing.get_customer(store, row["customer_id"])
    service = get_service(store, row["service_id"])
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "customer": customer["code"],
        "customer_name": customer["name"],
        "organiser": row["organiser"],
        "service": service["code"],
        "service_date": service["service_date"],
        "depart": format_time(service["depart_min"]),
        "status": row["status"],
        "paying_passengers": row["paying_passengers"],
        "free_places": row["free_places"],
        "party_size": row["party_size"],
        "total_cents": row["total_cents"],
        "total": format_money(row["total_cents"]),
        "deposit_cents": row["deposit_cents"],
        "balance_cents": row["total_cents"] - row["deposit_cents"],
        "hold_expires_on": row["hold_expires_on"],
        "notes": row["notes"],
        "lines": _lines(store, row["id"]),
    }
    if row["reserved_vehicle_id"] is not None:
        view["reserved_vehicle"] = get_vehicle(store, row["reserved_vehicle_id"])[
            "number"
        ]
    if row["status"] == "cancelled":
        view["cancelled_on"] = row["cancelled_on"]
        view["cancel_reason"] = row["cancel_reason"]
        view["cancellation_fee_cents"] = row["cancellation_fee_cents"]
        view["refund_due_cents"] = row["refund_due_cents"]
    if detail:
        invoices = []
        for source in CHARGE_SOURCES:
            invoice = billing.find_charge_invoice(store, source, row["id"])
            if invoice is not None:
                invoices.append(
                    {
                        "source_type": source,
                        **billing.show_invoice(store, invoice["id"]),
                    }
                )
        view["invoices"] = invoices
    return view


def _price_lines(
    store: Store, lines: Sequence[tuple[str | int, int]]
) -> tuple[list[tuple[dict[str, Any], int]], int, int]:
    """Validate fare lines; return (priced lines, paying, total cents)."""
    if not lines:
        raise ValidationError("a group booking needs at least one fare line")
    seen: set[int] = set()
    priced: list[tuple[dict[str, Any], int]] = []
    paying = 0
    total = 0
    for fare_ref, quantity in lines:
        require_int_range(quantity, what="line quantity", low=1, high=500)
        fare = tickets.get_fare(store, fare_ref)
        if fare["id"] in seen:
            raise ValidationError(f"fare {fare['code']} appears twice; combine it")
        seen.add(fare["id"])
        if fare["status"] != "active":
            raise ConflictError(f"fare {fare['code']} is {fare['status']}")
        if quantity < fare["group_min"]:
            raise ValidationError(
                f"fare {fare['code']} needs at least {fare['group_min']} passengers"
            )
        priced.append((fare, quantity))
        paying += quantity
        total += quantity * fare["price_cents"]
    if paying < MIN_PAYING:
        raise ValidationError(
            f"a group booking needs at least {MIN_PAYING} paying passengers"
            f" ({paying} given); book individual tickets instead"
        )
    return priced, paying, total


def _check_capacity(
    store: Store,
    service: dict[str, Any],
    party_size: int,
    *,
    exclude_group: int | None = None,
) -> None:
    seats = tickets.service_seats(store, service)
    taken = tickets.seats_taken(store, service["id"], exclude_group=exclude_group)
    if taken + party_size > seats:
        raise FitnessError(
            f"only {seats - taken} of {seats} seats left on"
            f" {service['code']} ({service['service_date']});"
            f" party of {party_size} does not fit"
        )


def _check_reserved_vehicle(
    store: Store,
    service: dict[str, Any],
    vehicle_ref: str | int,
    party_size: int,
    *,
    exclude_group: int | None = None,
) -> dict[str, Any]:
    vehicle = get_vehicle(store, vehicle_ref)
    formation = get_formation(store, service["formation_id"])
    rake = {v["id"] for v in formation_vehicles(store, formation["id"])}
    if vehicle["id"] not in rake:
        raise FitnessError(
            f"vehicle {vehicle['number']} is not in formation {formation['code']}"
        )
    if vehicle["kind"] != "carriage":
        raise FitnessError(f"vehicle {vehicle['number']} is not a carriage")
    if vehicle["seats"] < party_size:
        raise FitnessError(
            f"carriage {vehicle['number']} seats {vehicle['seats']};"
            f" party of {party_size} does not fit"
        )
    sql = (
        "SELECT code FROM group_bookings WHERE service_id = ?"
        " AND reserved_vehicle_id = ? AND status IN"
        " ('provisional', 'deposit_pending', 'confirmed')"
    )
    params: list[Any] = [service["id"], vehicle["id"]]
    if exclude_group is not None:
        sql += " AND id <> ?"
        params.append(exclude_group)
    clash = store.one(sql, tuple(params))
    if clash is not None:
        raise ConflictError(
            f"carriage {vehicle['number']} is already reserved by {clash['code']}"
            f" on {service['code']}"
        )
    return vehicle


def _deposit_for(total_cents: int) -> int:
    return (total_cents * DEPOSIT_PERCENT + 99) // 100


def create_group(
    store: Store,
    actor: str | None,
    *,
    customer: str | int,
    service_ref: str | int,
    lines: Sequence[tuple[str | int, int]],
    organiser: str = "",
    reserved_vehicle: str | int | None = None,
    notes: str = "",
    service_date: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    organiser = organiser.strip()
    if len(organiser) > 120:
        raise ValidationError("organiser is longer than 120 characters")
    notes = notes.strip()
    if len(notes) > 300:
        raise ValidationError("notes are longer than 300 characters")
    with store.write():
        customer_row = billing.get_customer(store, customer)
        if customer_row["status"] != "active":
            raise ConflictError(
                f"customer {customer_row['code']} is {customer_row['status']}"
            )
        service = get_service(store, service_ref, on=service_date)
        if service["status"] not in ("planned", "confirmed"):
            raise ConflictError(
                f"service {service['code']} is {service['status']}; not bookable"
            )
        if service["kind"] == "empty":
            raise FitnessError(f"service {service['code']} is empty stock")
        event = store.one(
            "SELECT code, title FROM event_trains WHERE service_id = ?"
            " AND status IN ('draft', 'on_sale', 'closed')",
            (service["id"],),
        )
        if event is not None:
            raise ConflictError(
                f"service {service['code']} is special event {event['code']}"
                f" ({event['title']}); groups book through the event"
            )
        formation = get_formation(store, service["formation_id"])
        if formation["purpose"] == "freight":
            raise FitnessError("a freight formation carries no passengers")
        travel = date.fromisoformat(service["service_date"])
        if travel <= on:
            raise ConflictError(
                f"service {service['code']} runs {service['service_date']};"
                " a group hold needs a future date"
            )
        priced, paying, total = _price_lines(store, lines)
        free = paying // FREE_PLACE_EVERY
        party = paying + free
        _check_capacity(store, service, party)
        vehicle = (
            _check_reserved_vehicle(store, service, reserved_vehicle, party)
            if reserved_vehicle is not None
            else None
        )
        hold_expires = max(
            on + timedelta(days=1),
            min(on + timedelta(days=HOLD_DAYS), travel - timedelta(days=7)),
        )
        code = next_code(store, "group_bookings", "GRP")
        group_id = store.execute(
            "INSERT INTO group_bookings (code, customer_id, service_id,"
            " organiser, paying_passengers, free_places, party_size,"
            " total_cents, deposit_cents, hold_expires_on,"
            " reserved_vehicle_id, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                customer_row["id"],
                service["id"],
                organiser,
                paying,
                free,
                party,
                total,
                _deposit_for(total),
                hold_expires.isoformat(),
                vehicle["id"] if vehicle else None,
                notes,
                now_iso(),
            ),
        )
        for fare, quantity in priced:
            store.execute(
                "INSERT INTO group_booking_lines (group_booking_id, fare_id,"
                " quantity, unit_price_cents, amount_cents)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    group_id,
                    fare["id"],
                    quantity,
                    fare["price_cents"],
                    quantity * fare["price_cents"],
                ),
            )
        store.audit(
            actor,
            "group.create",
            "group_booking",
            group_id,
            {"code": code, "service": service["code"], "party": party},
        )
        return _group_view(store, get_group(store, group_id), detail=True)


def amend_group(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    lines: Sequence[tuple[str | int, int]],
) -> dict[str, Any]:
    """Replace the fare lines of a provisional hold, repricing it."""
    actor = require_actor(actor)
    with store.write():
        group = get_group(store, ref)
        if group["status"] != "provisional":
            raise ConflictError(
                f"group {group['code']} is {group['status']};"
                " only a provisional hold can be amended"
            )
        service = get_service(store, group["service_id"])
        priced, paying, total = _price_lines(store, lines)
        free = paying // FREE_PLACE_EVERY
        party = paying + free
        _check_capacity(store, service, party, exclude_group=group["id"])
        if group["reserved_vehicle_id"] is not None:
            _check_reserved_vehicle(
                store,
                service,
                group["reserved_vehicle_id"],
                party,
                exclude_group=group["id"],
            )
        store.execute(
            "DELETE FROM group_booking_lines WHERE group_booking_id = ?",
            (group["id"],),
        )
        for fare, quantity in priced:
            store.execute(
                "INSERT INTO group_booking_lines (group_booking_id, fare_id,"
                " quantity, unit_price_cents, amount_cents)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    group["id"],
                    fare["id"],
                    quantity,
                    fare["price_cents"],
                    quantity * fare["price_cents"],
                ),
            )
        store.execute(
            "UPDATE group_bookings SET paying_passengers = ?, free_places = ?,"
            " party_size = ?, total_cents = ?, deposit_cents = ? WHERE id = ?",
            (paying, free, party, total, _deposit_for(total), group["id"]),
        )
        store.audit(
            actor,
            "group.amend",
            "group_booking",
            group["id"],
            {"party_from": group["party_size"], "party_to": party},
        )
        return _group_view(store, get_group(store, group["id"]), detail=True)


def request_deposit(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Move a provisional hold to deposit-pending and invoice the deposit."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        group = get_group(store, ref)
        check_transition(
            "group booking", group["status"], "deposit_pending", _TRANSITIONS
        )
        if on.isoformat() > group["hold_expires_on"]:
            raise ConflictError(
                f"group {group['code']} hold expired {group['hold_expires_on']};"
                " sweep it and rebook"
            )
        service = get_service(store, group["service_id"])
        store.execute(
            "UPDATE group_bookings SET status = 'deposit_pending' WHERE id = ?",
            (group["id"],),
        )
        store.audit(actor, "group.deposit_request", "group_booking", group["id"], {})
        if group["deposit_cents"] > 0:
            travel = date.fromisoformat(service["service_date"])
            billing.issue_charge_invoice(
                store,
                actor,
                customer_id=group["customer_id"],
                source_type="group_deposit",
                source_id=group["id"],
                description=(
                    f"Deposit for group {group['code']} on {service['code']}"
                    f" {service['service_date']}"
                ),
                amount_cents=group["deposit_cents"],
                on=on,
                due_on=min(on + timedelta(days=7), travel),
            )
        return _group_view(store, get_group(store, group["id"]), detail=True)


def _charge_outstanding(store: Store, source_type: str, group_id: int) -> int:
    invoice = billing.find_charge_invoice(store, source_type, group_id)
    if invoice is None:
        return 0
    return int(billing.show_invoice(store, invoice["id"])["balance_cents"])


def confirm_group(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Confirm once the deposit is paid; invoice the balance."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        group = get_group(store, ref)
        check_transition("group booking", group["status"], "confirmed", _TRANSITIONS)
        outstanding = _charge_outstanding(store, "group_deposit", group["id"])
        if outstanding > 0:
            raise ConflictError(
                f"group {group['code']} deposit has"
                f" {format_money(outstanding)} outstanding; it cannot confirm"
            )
        service = get_service(store, group["service_id"])
        if service["status"] == "cancelled":
            raise ConflictError(f"service {service['code']} is cancelled")
        store.execute(
            "UPDATE group_bookings SET status = 'confirmed' WHERE id = ?",
            (group["id"],),
        )
        store.audit(actor, "group.confirm", "group_booking", group["id"], {})
        balance = group["total_cents"] - group["deposit_cents"]
        if balance > 0:
            travel = date.fromisoformat(service["service_date"])
            due = max(on, min(on + timedelta(days=14), travel - timedelta(days=14)))
            billing.issue_charge_invoice(
                store,
                actor,
                customer_id=group["customer_id"],
                source_type="group_balance",
                source_id=group["id"],
                description=(
                    f"Balance for group {group['code']} on {service['code']}"
                    f" {service['service_date']}"
                ),
                amount_cents=balance,
                on=on,
                due_on=due,
            )
        return _group_view(store, get_group(store, group["id"]), detail=True)


def complete_group(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Complete after travel, once the balance is settled."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        group = get_group(store, ref)
        check_transition("group booking", group["status"], "completed", _TRANSITIONS)
        service = get_service(store, group["service_id"])
        if on.isoformat() < service["service_date"]:
            raise ConflictError(
                f"group {group['code']} travels {service['service_date']};"
                " it cannot complete before then"
            )
        outstanding = _charge_outstanding(store, "group_balance", group["id"])
        if outstanding > 0:
            raise ConflictError(
                f"group {group['code']} balance has"
                f" {format_money(outstanding)} outstanding"
            )
        store.execute(
            "UPDATE group_bookings SET status = 'completed' WHERE id = ?",
            (group["id"],),
        )
        store.audit(actor, "group.complete", "group_booking", group["id"], {})
        return _group_view(store, get_group(store, group["id"]), detail=True)


def cancellation_fee_cents(group: dict[str, Any], notice_days: int) -> int:
    """Fee retained by notice: free at 30+ days, then deposit, half, 75%."""
    if notice_days >= 30:
        return 0
    if notice_days >= 14:
        return int(group["deposit_cents"])
    if notice_days >= 7:
        return int(group["total_cents"]) // 2
    return int(group["total_cents"]) * 3 // 4


def cancel_group(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = reason.strip()
    if len(reason) > 200:
        raise ValidationError("cancel reason is longer than 200 characters")
    with store.write():
        group = get_group(store, ref)
        check_transition("group booking", group["status"], "cancelled", _TRANSITIONS)
        fee = 0
        refund_due = 0
        if group["status"] in ("deposit_pending", "confirmed"):
            service = get_service(store, group["service_id"])
            notice = (date.fromisoformat(service["service_date"]) - on).days
            fee = cancellation_fee_cents(group, notice)
            _paid, refund_due = billing.settle_charge_invoices(
                store,
                actor,
                customer_id=group["customer_id"],
                charges=[
                    ("group_deposit", group["id"]),
                    ("group_balance", group["id"]),
                ],
                fee_cents=fee,
                cancellation_source_type="group_cancellation",
                cancellation_source_id=group["id"],
                description=(
                    f"Cancellation fee for group {group['code']}"
                    f" ({notice} days' notice)"
                ),
                on=on,
            )
        store.execute(
            "UPDATE group_bookings SET status = 'cancelled', cancelled_on = ?,"
            " cancel_reason = ?, cancellation_fee_cents = ?,"
            " refund_due_cents = ? WHERE id = ?",
            (on.isoformat(), reason, fee, refund_due, group["id"]),
        )
        store.audit(
            actor,
            "group.cancel",
            "group_booking",
            group["id"],
            {"fee_cents": fee, "refund_due_cents": refund_due},
        )
        return _group_view(store, get_group(store, group["id"]), detail=True)


def expire_holds(
    store: Store, actor: str | None, *, on: date | None = None
) -> list[dict[str, Any]]:
    """Sweep provisional holds past their expiry, freeing the seats."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        rows = store.all(
            "SELECT * FROM group_bookings WHERE status = 'provisional'"
            " AND hold_expires_on < ? ORDER BY hold_expires_on, id",
            (on.isoformat(),),
        )
        expired = []
        for row in rows:
            store.execute(
                "UPDATE group_bookings SET status = 'expired' WHERE id = ?",
                (row["id"],),
            )
            store.audit(
                actor,
                "group.expire",
                "group_booking",
                row["id"],
                {"code": row["code"], "hold_expires_on": row["hold_expires_on"]},
            )
            expired.append(_group_view(store, get_group(store, row["id"])))
        return expired


def list_groups(
    store: Store,
    *,
    status: str | None = None,
    service_ref: str | int | None = None,
    service_date: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in GROUP_STATUSES:
        raise ValidationError(f"unknown group status: {status!r}")
    sql = (
        "SELECT g.* FROM group_bookings g"
        " JOIN services s ON s.id = g.service_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if status is not None:
        sql += " AND g.status = ?"
        params.append(status)
    if service_ref is not None:
        service = get_service(store, service_ref, on=service_date)
        sql += " AND g.service_id = ?"
        params.append(service["id"])
    sql += " ORDER BY s.service_date, s.depart_min, g.id"
    return [_group_view(store, r) for r in store.all(sql, tuple(params))]


def show_group(store: Store, ref: str | int) -> dict[str, Any]:
    return _group_view(store, get_group(store, ref), detail=True)


def group_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT g.* FROM group_bookings g"
        " JOIN services s ON s.id = g.service_id"
        " WHERE s.service_date BETWEEN ? AND ? ORDER BY g.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_status: dict[str, int] = {}
    passengers = value = fees = refunds = 0
    for row in rows:
        by_status[row["status"]] = by_status.get(row["status"], 0) + 1
        if row["status"] in SEAT_HOLDING:
            passengers += row["party_size"]
            value += row["total_cents"]
        fees += row["cancellation_fee_cents"]
        refunds += row["refund_due_cents"]
    outstanding = 0
    for row in rows:
        if row["status"] in ("deposit_pending", "confirmed"):
            outstanding += _charge_outstanding(store, "group_deposit", row["id"])
            outstanding += _charge_outstanding(store, "group_balance", row["id"])
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "groups": len(rows),
        "groups_by_status": by_status,
        "passengers": passengers,
        "value_cents": value,
        "value": format_money(value),
        "outstanding_cents": outstanding,
        "outstanding": format_money(outstanding),
        "cancellation_fees_cents": fees,
        "refunds_due_cents": refunds,
    }
