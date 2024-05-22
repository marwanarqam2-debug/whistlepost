"""Special-event trains: galas, Santa specials, dining trains.

An event wraps one special service with a theme, its own ticket price
and capacity, and a sales window. Ordinary and group tickets cannot
be sold on the service while an event holds it, and event seats count
against the formation's capacity like every other sale.

Publishing is where the railway's other rules bite: the service must
be confirmed, the formation fit on the day (boiler certificate
included), the crew roster must fill not only the roles the train
needs but the extra roles the theme needs — a Santa special wants a
station master and a ticket inspector beside driver, fireman and
guard — with papers in date, and no weather closure may sit over the
route. An outside organiser's event fee is invoiced once, on publish,
through billing's charge wiring. Cancelling the event refunds every
paid ticket in full (the railway, or its organiser, called it off)
and settles the organiser fee by notice tiers.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import billing, crew, tickets, weather
from .errors import ConflictError, FitnessError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .trains import formation_problems, get_formation, get_service
from .values import (
    format_money,
    format_time,
    normalize_code,
    require_int_range,
    require_text,
)

# Extra crew each theme needs beyond the roles the train itself needs.
THEME_EXTRA_ROLES: dict[str, tuple[str, ...]] = {
    "gala": ("ticket_inspector",),
    "santa_special": ("station_master", "ticket_inspector"),
    "dining": ("ticket_inspector",),
    "murder_mystery": ("ticket_inspector",),
    "photography": ("signalman",),
    "real_ale": ("station_master",),
}
THEMES = tuple(THEME_EXTRA_ROLES)
EVENT_STATUSES = ("draft", "on_sale", "closed", "completed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("on_sale", "cancelled"),
    "on_sale": ("closed", "completed", "cancelled"),
    "closed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
BOOKING_STATUSES: dict[str, tuple[str, ...]] = {
    "reserved": ("paid", "cancelled"),
    "paid": ("checked_in", "cancelled"),
    "checked_in": (),
    "cancelled": (),
}
CHARGE_SOURCES = ("event_fee", "event_cancellation")
SEAT_HOLDING = ("reserved", "paid", "checked_in")
MAX_PARTY = 50


def get_event(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "event_trains", "code", ref, normalize=normalize_code
    )
    if row is None:
        raise NotFoundError(f"no such special event: {ref!r}")
    return row


def get_event_booking(store: Store, ref: str | int) -> dict[str, Any]:
    row = None
    if isinstance(ref, str):
        row = store.one(
            "SELECT * FROM event_bookings WHERE reference = ?",
            (ref.strip().upper(),),
        )
    if row is None and (isinstance(ref, int) or str(ref).isdigit()):
        row = store.one("SELECT * FROM event_bookings WHERE id = ?", (int(ref),))
    if row is None:
        raise NotFoundError(f"no such event booking: {ref!r}")
    return row


def seats_sold(
    store: Store, event_id: int, *, exclude_booking: int | None = None
) -> int:
    sql = (
        "SELECT COALESCE(SUM(party_size), 0) AS n FROM event_bookings"
        " WHERE event_id = ? AND status IN ('reserved', 'paid', 'checked_in')"
    )
    params: list[Any] = [event_id]
    if exclude_booking is not None:
        sql += " AND id <> ?"
        params.append(exclude_booking)
    row = store.one(sql, tuple(params))
    return int(row["n"]) if row else 0


def required_event_roles(store: Store, event: dict[str, Any]) -> list[str]:
    service = get_service(store, event["service_id"])
    roles = crew.required_roles(store, service)
    for role in THEME_EXTRA_ROLES[event["theme"]]:
        if role not in roles:
            roles.append(role)
    return roles


def crew_gaps(store: Store, event: dict[str, Any]) -> list[str]:
    """Required roles unfilled, or filled by someone whose papers lapsed."""
    service = get_service(store, event["service_id"])
    rows = store.all(
        "SELECT * FROM roster_assignments WHERE service_id = ?"
        " AND status IN ('assigned', 'confirmed')",
        (service["id"],),
    )
    gaps: list[str] = []
    for role in required_event_roles(store, event):
        holders = [r for r in rows if r["role"] == role]
        if not holders:
            gaps.append(f"no {role} rostered")
            continue
        for holder in holders:
            person = crew.get_person(store, holder["person_id"])
            if person["status"] != "active":
                gaps.append(f"{role} {person['code']} is {person['status']}")
                continue
            competency = store.one(
                "SELECT expires_on FROM competencies"
                " WHERE person_id = ? AND role = ?",
                (person["id"], role),
            )
            if competency is None:
                gaps.append(f"{role} {person['code']} holds no competency")
            elif competency["expires_on"] < service["service_date"]:
                gaps.append(
                    f"{role} {person['code']}'s competency expired"
                    f" {competency['expires_on']}"
                )
    return gaps


def _event_view(
    store: Store, row: dict[str, Any], *, detail: bool = False
) -> dict[str, Any]:
    service = get_service(store, row["service_id"])
    sold = seats_sold(store, row["id"])
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "theme": row["theme"],
        "title": row["title"],
        "service": service["code"],
        "service_date": service["service_date"],
        "depart": format_time(service["depart_min"]),
        "status": row["status"],
        "capacity": row["capacity"],
        "seats_sold": sold,
        "seats_remaining": row["capacity"] - sold,
        "sold_out": sold >= row["capacity"],
        "ticket_price_cents": row["ticket_price_cents"],
        "ticket_price": format_money(row["ticket_price_cents"]),
        "event_fee_cents": row["event_fee_cents"],
        "sales_open_on": row["sales_open_on"],
        "sales_close_on": row["sales_close_on"],
        "notes": row["notes"],
    }
    if row["organiser_customer_id"] is not None:
        organiser = billing.get_customer(store, row["organiser_customer_id"])
        view["organiser"] = organiser["code"]
        view["organiser_name"] = organiser["name"]
    if row["status"] == "cancelled":
        view["cancelled_on"] = row["cancelled_on"]
        view["cancel_reason"] = row["cancel_reason"]
        view["cancellation_fee_cents"] = row["cancellation_fee_cents"]
        view["refund_due_cents"] = row["refund_due_cents"]
        view["ticket_refunds_cents"] = row["ticket_refunds_cents"]
    if detail:
        view["required_roles"] = required_event_roles(store, row)
        view["crew_gaps"] = crew_gaps(store, row)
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


def create_event(
    store: Store,
    actor: str | None,
    *,
    service_ref: str | int,
    theme: str,
    title: str,
    capacity: int,
    ticket_price_cents: int,
    sales_open_on: date,
    sales_close_on: date,
    organiser: str | int | None = None,
    event_fee_cents: int = 0,
    notes: str = "",
    service_date: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="event title", max_len=120)
    if theme not in THEMES:
        raise ValidationError(f"theme must be one of {THEMES}: {theme!r}")
    require_int_range(capacity, what="capacity", low=1, high=2000)
    require_int_range(
        ticket_price_cents, what="ticket price cents", low=0, high=10_000_000
    )
    require_int_range(event_fee_cents, what="event fee cents", low=0, high=100_000_000)
    if sales_close_on < sales_open_on:
        raise ValidationError("sales close before they open")
    if event_fee_cents > 0 and organiser is None:
        raise ValidationError("an event fee needs an organiser customer")
    notes = notes.strip()
    if len(notes) > 300:
        raise ValidationError("notes are longer than 300 characters")
    with store.write():
        service = get_service(store, service_ref, on=service_date)
        if service["kind"] != "special":
            raise FitnessError(
                f"service {service['code']} is {service['kind']};"
                " an event train runs as a special service"
            )
        if service["status"] not in ("planned", "confirmed"):
            raise ConflictError(
                f"service {service['code']} is {service['status']}; no event on it"
            )
        formation = get_formation(store, service["formation_id"])
        if formation["purpose"] == "freight":
            raise FitnessError("a freight formation carries no event passengers")
        seats = tickets.service_seats(store, service)
        if capacity > seats:
            raise FitnessError(
                f"capacity {capacity} exceeds the formation's {seats} seats"
            )
        travel = date.fromisoformat(service["service_date"])
        if sales_close_on > travel:
            raise ValidationError("sales cannot close after the event runs")
        existing = store.one(
            "SELECT code FROM event_trains WHERE service_id = ?", (service["id"],)
        )
        if existing is not None:
            raise ConflictError(
                f"service {service['code']} already carries event {existing['code']}"
            )
        organiser_id = None
        if organiser is not None:
            customer = billing.get_customer(store, organiser)
            if customer["status"] != "active":
                raise ConflictError(
                    f"customer {customer['code']} is {customer['status']}"
                )
            organiser_id = customer["id"]
        code = next_code(store, "event_trains", "EVT")
        event_id = store.execute(
            "INSERT INTO event_trains (code, service_id, theme, title,"
            " organiser_customer_id, capacity, ticket_price_cents,"
            " event_fee_cents, sales_open_on, sales_close_on, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                service["id"],
                theme,
                title,
                organiser_id,
                capacity,
                ticket_price_cents,
                event_fee_cents,
                sales_open_on.isoformat(),
                sales_close_on.isoformat(),
                notes,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "event.create",
            "event_train",
            event_id,
            {"code": code, "theme": theme, "service": service["code"]},
        )
        return _event_view(store, get_event(store, event_id), detail=True)


def publish_event(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Put tickets on sale once train, crew and weather all allow it."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        event = get_event(store, ref)
        check_transition("special event", event["status"], "on_sale", _TRANSITIONS)
        service = get_service(store, event["service_id"])
        travel = date.fromisoformat(service["service_date"])
        problems: list[str] = []
        if on > date.fromisoformat(event["sales_close_on"]):
            problems.append(
                f"sales closed {event['sales_close_on']}; too late to publish"
            )
        if service["status"] != "confirmed":
            problems.append(
                f"service {service['code']} is {service['status']}, not confirmed"
            )
        formation = get_formation(store, service["formation_id"])
        problems.extend(
            f"formation {formation['code']}: {problem}"
            for problem in formation_problems(store, formation, travel)
        )
        problems.extend(crew_gaps(store, event))
        for warning in weather.service_warnings(store, service["id"]):
            if warning["cannot_run"]:
                problems.append(
                    f"section {warning['section']} is closed by weather"
                    f" restriction {warning['restriction']}"
                )
        if problems:
            raise FitnessError(
                f"event {event['code']} cannot go on sale: " + "; ".join(problems)
            )
        store.execute(
            "UPDATE event_trains SET status = 'on_sale' WHERE id = ?", (event["id"],)
        )
        store.audit(actor, "event.publish", "event_train", event["id"], {})
        if event["event_fee_cents"] > 0:
            due = max(on, min(on + timedelta(days=14), travel - timedelta(days=7)))
            billing.issue_charge_invoice(
                store,
                actor,
                customer_id=event["organiser_customer_id"],
                source_type="event_fee",
                source_id=event["id"],
                description=(
                    f"Event fee for {event['title']} ({event['code']})"
                    f" on {service['service_date']}"
                ),
                amount_cents=event["event_fee_cents"],
                on=on,
                due_on=due,
            )
        return _event_view(store, get_event(store, event["id"]), detail=True)


def close_event(store: Store, actor: str | None, ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        event = get_event(store, ref)
        check_transition("special event", event["status"], "closed", _TRANSITIONS)
        store.execute(
            "UPDATE event_trains SET status = 'closed' WHERE id = ?", (event["id"],)
        )
        store.audit(actor, "event.close", "event_train", event["id"], {})
        return _event_view(store, get_event(store, event["id"]), detail=True)


def complete_event(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        event = get_event(store, ref)
        check_transition("special event", event["status"], "completed", _TRANSITIONS)
        service = get_service(store, event["service_id"])
        if on.isoformat() < service["service_date"]:
            raise ConflictError(
                f"event {event['code']} runs {service['service_date']};"
                " it cannot complete before then"
            )
        fee_invoice = billing.find_charge_invoice(store, "event_fee", event["id"])
        if fee_invoice is not None:
            outstanding = int(
                billing.show_invoice(store, fee_invoice["id"], on=on)["balance_cents"]
            )
            if outstanding > 0:
                raise ConflictError(
                    f"event {event['code']} fee has"
                    f" {format_money(outstanding)} outstanding"
                )
        store.execute(
            "UPDATE event_trains SET status = 'completed' WHERE id = ?",
            (event["id"],),
        )
        store.audit(actor, "event.complete", "event_train", event["id"], {})
        return _event_view(store, get_event(store, event["id"]), detail=True)


def cancellation_fee_cents(event: dict[str, Any], notice_days: int) -> int:
    """Organiser fee retained by notice: free 30+, half 14+, else all."""
    fee = int(event["event_fee_cents"])
    if notice_days >= 30:
        return 0
    if notice_days >= 14:
        return fee // 2
    return fee


def cancel_event(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Cancel the event: every paid ticket refunds in full."""
    actor = require_actor(actor)
    on = on or date.today()
    reason = reason.strip()
    if len(reason) > 200:
        raise ValidationError("cancel reason is longer than 200 characters")
    with store.write():
        event = get_event(store, ref)
        check_transition("special event", event["status"], "cancelled", _TRANSITIONS)
        service = get_service(store, event["service_id"])
        notice = (date.fromisoformat(service["service_date"]) - on).days
        ticket_refunds = 0
        for booking in store.all(
            "SELECT * FROM event_bookings WHERE event_id = ?"
            " AND status IN ('reserved', 'paid')",
            (event["id"],),
        ):
            refund = int(booking["total_cents"]) if booking["status"] == "paid" else 0
            ticket_refunds += refund
            store.execute(
                "UPDATE event_bookings SET status = 'cancelled',"
                " refund_cents = ? WHERE id = ?",
                (refund, booking["id"]),
            )
        fee = 0
        refund_due = 0
        if event["status"] in ("on_sale", "closed") and event["event_fee_cents"] > 0:
            fee = cancellation_fee_cents(event, notice)
            _paid, refund_due = billing.settle_charge_invoices(
                store,
                actor,
                customer_id=event["organiser_customer_id"],
                charges=[("event_fee", event["id"])],
                fee_cents=fee,
                cancellation_source_type="event_cancellation",
                cancellation_source_id=event["id"],
                description=(
                    f"Cancellation fee for event {event['code']}"
                    f" ({notice} days' notice)"
                ),
                on=on,
            )
        store.execute(
            "UPDATE event_trains SET status = 'cancelled', cancelled_on = ?,"
            " cancel_reason = ?, cancellation_fee_cents = ?,"
            " refund_due_cents = ?, ticket_refunds_cents = ? WHERE id = ?",
            (
                on.isoformat(),
                reason,
                fee,
                refund_due,
                ticket_refunds,
                event["id"],
            ),
        )
        store.audit(
            actor,
            "event.cancel",
            "event_train",
            event["id"],
            {"fee_cents": fee, "ticket_refunds_cents": ticket_refunds},
        )
        return _event_view(store, get_event(store, event["id"]), detail=True)


def _booking_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    event = get_event(store, row["event_id"])
    service = get_service(store, event["service_id"])
    return {
        "id": row["id"],
        "reference": row["reference"],
        "event": event["code"],
        "event_title": event["title"],
        "service": service["code"],
        "service_date": service["service_date"],
        "customer": row["customer_name"],
        "contact": row["contact"],
        "party_size": row["party_size"],
        "unit_price_cents": row["unit_price_cents"],
        "total_cents": row["total_cents"],
        "total": format_money(row["total_cents"]),
        "status": row["status"],
        "refund_cents": row["refund_cents"],
        "notes": row["notes"],
    }


def book_event(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    customer_name: str,
    party_size: int,
    contact: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    customer_name = require_text(customer_name, what="customer name", max_len=120)
    contact = contact.strip()[:200]
    notes = notes.strip()
    if len(notes) > 300:
        raise ValidationError("notes are longer than 300 characters")
    require_int_range(party_size, what="party size", low=1, high=MAX_PARTY)
    with store.write():
        event = get_event(store, ref)
        if event["status"] != "on_sale":
            raise ConflictError(
                f"event {event['code']} is {event['status']}; tickets are not on sale"
            )
        if on.isoformat() < event["sales_open_on"]:
            raise ConflictError(
                f"event {event['code']} sales open {event['sales_open_on']}"
            )
        if on.isoformat() > event["sales_close_on"]:
            raise ConflictError(
                f"event {event['code']} sales closed {event['sales_close_on']}"
            )
        sold = seats_sold(store, event["id"])
        if sold + party_size > event["capacity"]:
            raise FitnessError(
                f"only {event['capacity'] - sold} of {event['capacity']}"
                f" event seats left; party of {party_size} does not fit"
            )
        service = get_service(store, event["service_id"])
        seats = tickets.service_seats(store, service)
        taken = tickets.seats_taken(store, service["id"])
        if taken + party_size > seats:
            raise FitnessError(
                f"only {seats - taken} of {seats} seats left on"
                f" {service['code']}; party of {party_size} does not fit"
            )
        total = event["ticket_price_cents"] * party_size
        booking_id = store.execute(
            "INSERT INTO event_bookings (reference, event_id, customer_name,"
            " contact, party_size, unit_price_cents, total_cents, notes,"
            " created_at) VALUES ('', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event["id"],
                customer_name,
                contact,
                party_size,
                event["ticket_price_cents"],
                total,
                notes,
                now_iso(),
            ),
        )
        reference = f"EVB-{booking_id:06d}"
        store.execute(
            "UPDATE event_bookings SET reference = ? WHERE id = ?",
            (reference, booking_id),
        )
        store.audit(
            actor,
            "event.book",
            "event_booking",
            booking_id,
            {"reference": reference, "event": event["code"], "party": party_size},
        )
        return _booking_view(store, get_event_booking(store, booking_id))


def amend_event_booking(
    store: Store, actor: str | None, ref: str | int, *, party_size: int
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(party_size, what="party size", low=1, high=MAX_PARTY)
    with store.write():
        booking = get_event_booking(store, ref)
        if booking["status"] != "reserved":
            raise ConflictError(
                f"event booking {booking['reference']} is {booking['status']};"
                " only reserved bookings can be amended"
            )
        event = get_event(store, booking["event_id"])
        others = seats_sold(store, event["id"], exclude_booking=booking["id"])
        if others + party_size > event["capacity"]:
            raise FitnessError(
                f"only {event['capacity'] - others} event seats available;"
                f" party of {party_size} does not fit"
            )
        store.execute(
            "UPDATE event_bookings SET party_size = ?, total_cents = ?" " WHERE id = ?",
            (party_size, booking["unit_price_cents"] * party_size, booking["id"]),
        )
        store.audit(
            actor,
            "event.booking_amend",
            "event_booking",
            booking["id"],
            {"party_from": booking["party_size"], "party_to": party_size},
        )
        return _booking_view(store, get_event_booking(store, booking["id"]))


def refund_for(booking: dict[str, Any], service: dict[str, Any], on: date) -> int:
    """Refund if a paid event ticket is cancelled by the customer."""
    if booking["status"] != "paid":
        return 0
    days = (date.fromisoformat(service["service_date"]) - on).days
    if days >= 14:
        return int(booking["total_cents"])
    if days >= 7:
        return int(booking["total_cents"]) // 2
    return 0


def set_event_booking_status(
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
        booking = get_event_booking(store, ref)
        check_transition("event booking", booking["status"], status, BOOKING_STATUSES)
        event = get_event(store, booking["event_id"])
        service = get_service(store, event["service_id"])
        if status == "paid" and event["status"] == "cancelled":
            raise ConflictError(f"event {event['code']} is cancelled")
        if status == "checked_in" and on.isoformat() != service["service_date"]:
            raise ConflictError(
                f"event {event['code']} runs {service['service_date']};"
                " check-in is on the day"
            )
        refund = refund_for(booking, service, on) if status == "cancelled" else 0
        store.execute(
            "UPDATE event_bookings SET status = ?, refund_cents = ? WHERE id = ?",
            (status, refund, booking["id"]),
        )
        store.audit(
            actor,
            "event.booking_status",
            "event_booking",
            booking["id"],
            {"from": booking["status"], "to": status, "refund_cents": refund},
        )
        return _booking_view(store, get_event_booking(store, booking["id"]))


def list_events(
    store: Store, *, status: str | None = None, theme: str | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in EVENT_STATUSES:
        raise ValidationError(f"unknown event status: {status!r}")
    if theme is not None and theme not in THEMES:
        raise ValidationError(f"unknown theme: {theme!r}")
    sql = (
        "SELECT e.* FROM event_trains e"
        " JOIN services s ON s.id = e.service_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if status is not None:
        sql += " AND e.status = ?"
        params.append(status)
    if theme is not None:
        sql += " AND e.theme = ?"
        params.append(theme)
    sql += " ORDER BY s.service_date, s.depart_min, e.id"
    return [_event_view(store, r) for r in store.all(sql, tuple(params))]


def show_event(store: Store, ref: str | int) -> dict[str, Any]:
    return _event_view(store, get_event(store, ref), detail=True)


def list_event_bookings(
    store: Store, ref: str | int, *, status: str | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in BOOKING_STATUSES:
        raise ValidationError(f"unknown event booking status: {status!r}")
    event = get_event(store, ref)
    sql = "SELECT * FROM event_bookings WHERE event_id = ?"
    params: list[Any] = [event["id"]]
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY id"
    return [_booking_view(store, r) for r in store.all(sql, tuple(params))]


def event_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT e.* FROM event_trains e"
        " JOIN services s ON s.id = e.service_id"
        " WHERE s.service_date BETWEEN ? AND ? ORDER BY e.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_theme: dict[str, int] = {}
    by_status: dict[str, int] = {}
    sold = gross = refunds = fees_outstanding = 0
    for row in rows:
        by_theme[row["theme"]] = by_theme.get(row["theme"], 0) + 1
        by_status[row["status"]] = by_status.get(row["status"], 0) + 1
        sold += seats_sold(store, row["id"])
        for booking in store.all(
            "SELECT * FROM event_bookings WHERE event_id = ?", (row["id"],)
        ):
            if booking["status"] in ("paid", "checked_in"):
                gross += booking["total_cents"]
            refunds += booking["refund_cents"]
        fee_invoice = billing.find_charge_invoice(store, "event_fee", row["id"])
        if fee_invoice is not None and fee_invoice["status"] in (
            "issued",
            "part_paid",
        ):
            fees_outstanding += int(
                billing.show_invoice(store, fee_invoice["id"])["balance_cents"]
            )
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "events": len(rows),
        "events_by_theme": [
            {"theme": theme, "count": n} for theme, n in sorted(by_theme.items())
        ],
        "events_by_status": by_status,
        "seats_sold": sold,
        "ticket_gross_cents": gross,
        "ticket_gross": format_money(gross),
        "ticket_refunds_cents": refunds,
        "fees_outstanding_cents": fees_outstanding,
    }
