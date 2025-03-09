"""Guided tours: shed tours, signal-box visits and yard walks.

A tour is one scheduled departure sold to the public by the head.
The kind decides what may be sold: a shed tour is led by a fitter
among the locomotives, a signal-box visit by a signalman in the box,
a yard walk by a shunter lineside.  Each kind caps the party a guide
may take, sets a minimum age for the youngest visitor, and needs a
minimum confirmed group before the railway will run it at all.  The
guide must hold that competency in date on the tour date -- checked
when the tour is added, when it is moved, when it is confirmed and
again when it is completed, because a ticket can expire in between.
Visitors meet at a named station, which must exist and be open; a
yard walk (and any tour that names one) also names the line section
it walks, which must touch the meeting station and must not be under
an engineering possession while the party is out on it.

Money is per head and staged like the rest of the railway: a booking
is held with a deposit of a quarter of its price, confirmation of a
booking needs that deposit in hand, and the tour cannot complete
until every confirmed booking is paid in full.  A visitor cancelling
is refunded by notice -- a fortnight or more, everything paid; a
week or more, half; inside a week, nothing, the guide is rostered.
If the railway cancels the tour, every live booking is refunded in
full whatever the notice.  A guide can only be in one place, and a
shed, box or yard takes one party at a time, so overlapping live
tours for the same guide, or of the same kind at the same station,
are refused; bookings may never take a tour past its capacity.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .crew import get_person, require_competency
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station
from .mutations import require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import format_time, require_choice, require_int_range, require_text

KINDS = ("shed_tour", "signal_box", "yard_walk")
KIND_ROLE = {
    "shed_tour": "fitter",
    "signal_box": "signalman",
    "yard_walk": "shunter",
}
CAPACITY = {"shed_tour": 12, "signal_box": 6, "yard_walk": 15}
MIN_AGE = {"shed_tour": 8, "signal_box": 12, "yard_walk": 10}
MIN_GROUP = {"shed_tour": 4, "signal_box": 2, "yard_walk": 5}
TOUR_STATUSES = ("scheduled", "confirmed", "completed", "cancelled")
TOUR_LIVE = ("scheduled", "confirmed")
BOOKING_STATUSES = ("booked", "confirmed", "attended", "cancelled", "no_show")
BOOKING_LIVE = ("booked", "confirmed")
PAYMENT_METHODS = ("cash", "card", "transfer", "voucher")


def _deposit_due(price_cents: int) -> int:
    return -(-price_cents // 4)


def get_tour(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "guided_tours",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such guided tour: {ref!r}")
    return row


def get_booking(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "tour_bookings",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such tour booking: {ref!r}")
    return row


def _bookings(store: Store, tour_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM tour_bookings WHERE tour_id = ? ORDER BY id",
        (tour_id,),
    )


def _heads(rows: list[dict[str, Any]], statuses: tuple[str, ...]) -> int:
    return sum(int(r["party_size"]) for r in rows if r["status"] in statuses)


def _check_station(store: Store, station_id: int) -> dict[str, Any]:
    station = get_station(store, station_id)
    if station["status"] == "closed":
        raise ConflictError(f"{station['code']} is closed")
    return station


def _check_section(
    store: Store,
    section: dict[str, Any],
    station_id: int,
    on: date,
    start_min: int,
    end_min: int,
) -> None:
    """The walked section touches the meeting station and is possessed-free."""
    if station_id not in (
        int(section["from_station_id"]),
        int(section["to_station_id"]),
    ):
        raise ConflictError(
            f"section {section['code']} does not touch the meeting station"
        )
    for possession in store.all(
        "SELECT * FROM possessions WHERE section_id = ?"
        " AND possession_date = ? AND status IN ('planned', 'active')"
        " AND starts_min < ? AND ? < ends_min",
        (section["id"], on.isoformat(), end_min, start_min),
    ):
        raise ConflictError(
            f"section {section['code']} is under possession"
            f" {format_time(int(possession['starts_min']))}"
            f"-{format_time(int(possession['ends_min']))}"
            f" ({possession['reason']}); no tour walks it then"
        )


def _check_clash(
    store: Store,
    *,
    kind: str,
    guide_id: int,
    station_id: int,
    on: date,
    start_min: int,
    end_min: int,
    exclude_id: int | None = None,
) -> None:
    rows = store.all(
        "SELECT id, code, kind, guide_id, station_id FROM guided_tours"
        " WHERE tour_on = ? AND status IN ('scheduled', 'confirmed')"
        " AND start_min < ? AND end_min > ?",
        (on.isoformat(), end_min, start_min),
    )
    for row in rows:
        if exclude_id is not None and int(row["id"]) == exclude_id:
            continue
        if int(row["guide_id"]) == guide_id:
            raise ConflictError(f"the guide already has tour {row['code']} then")
        if row["kind"] == kind and int(row["station_id"]) == station_id:
            raise ConflictError(
                f"a {kind} already runs from that station then ({row['code']})"
            )


def _check_window(start_min: int, end_min: int) -> None:
    require_int_range(start_min, what="start", low=0, high=1439)
    require_int_range(end_min, what="end", low=1, high=1440)
    if end_min <= start_min:
        raise ValidationError("a tour ends after it starts")
    if end_min - start_min > 240:
        raise ValidationError("no guided tour runs over four hours")


def _recheck_tour(store: Store, row: dict[str, Any]) -> None:
    """Guide, station and section still fit on the tour's own date."""
    tour_on = date.fromisoformat(str(row["tour_on"]))
    guide = get_person(store, int(row["guide_id"]))
    require_competency(store, guide, KIND_ROLE[str(row["kind"])], tour_on)
    _check_station(store, int(row["station_id"]))
    if row["section_id"] is not None:
        _check_section(
            store,
            get_section(store, int(row["section_id"])),
            int(row["station_id"]),
            tour_on,
            int(row["start_min"]),
            int(row["end_min"]),
        )


def _tour_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    guide = get_person(store, int(row["guide_id"]))
    station = get_station(store, int(row["station_id"]))
    section = (
        get_section(store, int(row["section_id"]))["code"]
        if row["section_id"] is not None
        else None
    )
    rows = _bookings(store, int(row["id"]))
    live_heads = _heads(rows, BOOKING_LIVE)
    tour_on = date.fromisoformat(str(row["tour_on"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "guide": guide["code"],
        "station": station["code"],
        "section": section,
        "tour_on": row["tour_on"],
        "start": format_time(int(row["start_min"])),
        "end": format_time(int(row["end_min"])),
        "minutes": int(row["end_min"]) - int(row["start_min"]),
        "capacity": row["capacity"],
        "min_age": MIN_AGE[str(row["kind"])],
        "min_group": MIN_GROUP[str(row["kind"])],
        "price_per_head_cents": row["price_per_head_cents"],
        "heads_booked": live_heads,
        "heads_confirmed": _heads(rows, ("confirmed", "attended")),
        "places_left": int(row["capacity"]) - live_heads,
        "bookings": len(rows),
        "taken_cents": sum(int(r["paid_cents"]) for r in rows),
        "refunded_cents": sum(int(r["refund_cents"] or 0) for r in rows),
        "attended_heads": row["attended_heads"],
        "status": row["status"],
        "days_until": (tour_on - on).days,
        "cancel_reason": row["cancel_reason"],
    }


def _booking_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    tour = get_tour(store, int(row["tour_id"]))
    paid = int(row["paid_cents"])
    price = int(row["price_cents"])
    tour_on = date.fromisoformat(str(tour["tour_on"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "tour": tour["code"],
        "kind": tour["kind"],
        "tour_on": tour["tour_on"],
        "lead_name": row["lead_name"],
        "party_size": row["party_size"],
        "youngest_age": row["youngest_age"],
        "price_cents": price,
        "deposit_due_cents": _deposit_due(price),
        "paid_cents": paid,
        "balance_cents": price - paid,
        "refund_cents": row["refund_cents"],
        "status": row["status"],
        "days_until": (tour_on - on).days,
        "cancel_reason": row["cancel_reason"],
    }


def add_tour(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    guide_ref: str | int,
    station_ref: str | int,
    tour_on: date,
    start_min: int,
    end_min: int,
    price_per_head_cents: int,
    section_ref: str | int | None = None,
    capacity: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    kind = require_choice(kind, KINDS, "kind")
    _check_window(start_min, end_min)
    require_int_range(price_per_head_cents, what="price per head", low=1, high=10**9)
    places = CAPACITY[kind] if capacity is None else capacity
    require_int_range(places, what="capacity", low=1, high=CAPACITY[kind])
    if kind == "yard_walk" and section_ref is None:
        raise ValidationError("a yard walk names the section it walks")
    if tour_on < on:
        raise ValidationError("a tour cannot be scheduled in the past")
    with store.write():
        guide = get_person(store, guide_ref)
        require_competency(store, guide, KIND_ROLE[kind], tour_on)
        station = _check_station(store, int(get_station(store, station_ref)["id"]))
        section_id = None
        if section_ref is not None:
            section = get_section(store, section_ref)
            _check_section(
                store, section, int(station["id"]), tour_on, start_min, end_min
            )
            section_id = int(section["id"])
        _check_clash(
            store,
            kind=kind,
            guide_id=int(guide["id"]),
            station_id=int(station["id"]),
            on=tour_on,
            start_min=start_min,
            end_min=end_min,
        )
        code = next_code(store, "guided_tours", "TOUR")
        tour_id = store.execute(
            "INSERT INTO guided_tours (code, kind, guide_id, station_id,"
            " section_id, tour_on, start_min, end_min, capacity,"
            " price_per_head_cents, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', ?)",
            (
                code,
                kind,
                guide["id"],
                station["id"],
                section_id,
                tour_on.isoformat(),
                start_min,
                end_min,
                places,
                price_per_head_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "tour.add",
            "guided_tour",
            tour_id,
            {"code": code, "kind": kind, "guide": guide["code"]},
        )
        return _tour_view(store, get_tour(store, tour_id), on)


def book(
    store: Store,
    actor: str | None,
    tour_ref: str | int,
    *,
    lead_name: str,
    party_size: int,
    youngest_age: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    lead_name = require_text(lead_name, what="lead name", max_len=120)
    require_int_range(party_size, what="party size", low=1, high=100)
    require_int_range(youngest_age, what="youngest age", low=1, high=120)
    with store.write():
        tour = get_tour(store, tour_ref)
        if tour["status"] not in TOUR_LIVE:
            raise ConflictError(f"{tour['code']} is {tour['status']}; not on sale")
        if on > date.fromisoformat(str(tour["tour_on"])):
            raise ConflictError(f"{tour['code']} has already run")
        if youngest_age < MIN_AGE[str(tour["kind"])]:
            raise ValidationError(
                f"{tour['kind']} needs every visitor to be at least"
                f" {MIN_AGE[str(tour['kind'])]}"
            )
        taken = _heads(_bookings(store, int(tour["id"])), BOOKING_LIVE)
        if taken + party_size > int(tour["capacity"]):
            raise ConflictError(
                f"{tour['code']} has {int(tour['capacity']) - taken} places"
                f" left; a party of {party_size} does not fit"
            )
        price = int(tour["price_per_head_cents"]) * party_size
        code = next_code(store, "tour_bookings", "TOBK")
        booking_id = store.execute(
            "INSERT INTO tour_bookings (code, tour_id, lead_name, party_size,"
            " youngest_age, price_cents, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'booked', ?)",
            (code, tour["id"], lead_name, party_size, youngest_age, price, now_iso()),
        )
        store.audit(
            actor,
            "tour.book",
            "tour_booking",
            booking_id,
            {"code": code, "tour": tour["code"], "party_size": party_size},
        )
        return _booking_view(store, get_booking(store, booking_id), on)


def pay(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    method: str = "card",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    method = require_choice(method, PAYMENT_METHODS, "method")
    require_int_range(amount_cents, what="payment", low=1, high=10**9)
    with store.write():
        row = get_booking(store, ref)
        if row["status"] not in BOOKING_LIVE:
            raise ConflictError(f"{row['code']} is {row['status']}; no payment due")
        balance = int(row["price_cents"]) - int(row["paid_cents"])
        if amount_cents > balance:
            raise ConflictError(
                f"{row['code']} owes {balance} cents; {amount_cents} overpays it"
            )
        store.execute(
            "INSERT INTO tour_payments (booking_id, amount_cents, method,"
            " paid_on, created_at) VALUES (?, ?, ?, ?, ?)",
            (row["id"], amount_cents, method, on.isoformat(), now_iso()),
        )
        store.execute(
            "UPDATE tour_bookings SET paid_cents = paid_cents + ? WHERE id = ?",
            (amount_cents, row["id"]),
        )
        store.audit(
            actor,
            "tour.pay",
            "tour_booking",
            int(row["id"]),
            {"code": row["code"], "amount_cents": amount_cents},
        )
        return _booking_view(store, get_booking(store, int(row["id"])), on)


def confirm_booking(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        if row["status"] != "booked":
            raise ConflictError(f"{row['code']} is {row['status']}, not booked")
        deposit = _deposit_due(int(row["price_cents"]))
        if int(row["paid_cents"]) < deposit:
            raise ConflictError(
                f"{row['code']} needs its {deposit}-cent deposit before"
                f" confirmation; {row['paid_cents']} paid"
            )
        store.execute(
            "UPDATE tour_bookings SET status = 'confirmed' WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "tour.confirm_booking",
            "tour_booking",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _booking_view(store, get_booking(store, int(row["id"])), on)


def cancel_booking(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="cancel reason", max_len=300)
    with store.write():
        row = get_booking(store, ref)
        if row["status"] not in BOOKING_LIVE:
            raise ConflictError(f"{row['code']} is {row['status']}")
        tour = get_tour(store, int(row["tour_id"]))
        notice = (date.fromisoformat(str(tour["tour_on"])) - on).days
        paid = int(row["paid_cents"])
        refund = paid if notice >= 14 else paid // 2 if notice >= 7 else 0
        store.execute(
            "UPDATE tour_bookings SET status = 'cancelled',"
            " refund_cents = ?, cancel_reason = ? WHERE id = ?",
            (refund, reason, row["id"]),
        )
        store.audit(
            actor,
            "tour.cancel_booking",
            "tour_booking",
            int(row["id"]),
            {"code": row["code"], "refund_cents": refund},
        )
        view = _booking_view(store, get_booking(store, int(row["id"])), on)
        view["notice_days"] = notice
        return view


def no_show(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        if row["status"] not in BOOKING_LIVE:
            raise ConflictError(f"{row['code']} is {row['status']}")
        tour = get_tour(store, int(row["tour_id"]))
        if on < date.fromisoformat(str(tour["tour_on"])):
            raise ConflictError(f"{tour['code']} has not run yet")
        store.execute(
            "UPDATE tour_bookings SET status = 'no_show', refund_cents = 0"
            " WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "tour.no_show",
            "tour_booking",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _booking_view(store, get_booking(store, int(row["id"])), on)


def confirm_tour(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """The railway commits to run it: enough confirmed heads, guide fit."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_tour(store, ref)
        if row["status"] != "scheduled":
            raise ConflictError(f"{row['code']} is {row['status']}, not scheduled")
        _recheck_tour(store, row)
        confirmed = _heads(_bookings(store, int(row["id"])), ("confirmed",))
        if confirmed < MIN_GROUP[str(row["kind"])]:
            raise ConflictError(
                f"{row['code']} needs {MIN_GROUP[str(row['kind'])]} confirmed"
                f" heads to run; {confirmed} so far"
            )
        store.execute(
            "UPDATE guided_tours SET status = 'confirmed' WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "tour.confirm",
            "guided_tour",
            int(row["id"]),
            {"code": row["code"], "heads_confirmed": confirmed},
        )
        return _tour_view(store, get_tour(store, int(row["id"])), on)


def reschedule(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    tour_on: date,
    start_min: int | None = None,
    end_min: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if tour_on < on:
        raise ValidationError("a tour cannot move into the past")
    with store.write():
        row = get_tour(store, ref)
        if row["status"] not in TOUR_LIVE:
            raise ConflictError(f"{row['code']} is {row['status']}")
        start = int(row["start_min"]) if start_min is None else start_min
        end = int(row["end_min"]) if end_min is None else end_min
        _check_window(start, end)
        guide = get_person(store, int(row["guide_id"]))
        require_competency(store, guide, KIND_ROLE[str(row["kind"])], tour_on)
        _check_station(store, int(row["station_id"]))
        if row["section_id"] is not None:
            _check_section(
                store,
                get_section(store, int(row["section_id"])),
                int(row["station_id"]),
                tour_on,
                start,
                end,
            )
        _check_clash(
            store,
            kind=str(row["kind"]),
            guide_id=int(row["guide_id"]),
            station_id=int(row["station_id"]),
            on=tour_on,
            start_min=start,
            end_min=end,
            exclude_id=int(row["id"]),
        )
        store.execute(
            "UPDATE guided_tours SET tour_on = ?, start_min = ?, end_min = ?"
            " WHERE id = ?",
            (tour_on.isoformat(), start, end, row["id"]),
        )
        store.audit(
            actor,
            "tour.reschedule",
            "guided_tour",
            int(row["id"]),
            {"code": row["code"], "tour_on": tour_on.isoformat()},
        )
        return _tour_view(store, get_tour(store, int(row["id"])), on)


def cancel_tour(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """The railway cancels: every live booking refunded in full."""
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="cancel reason", max_len=300)
    with store.write():
        row = get_tour(store, ref)
        if row["status"] not in TOUR_LIVE:
            raise ConflictError(f"{row['code']} is {row['status']}")
        refunded = 0
        for booking in _bookings(store, int(row["id"])):
            if booking["status"] in BOOKING_LIVE:
                refunded += int(booking["paid_cents"])
                store.execute(
                    "UPDATE tour_bookings SET status = 'cancelled',"
                    " refund_cents = paid_cents, cancel_reason = ? WHERE id = ?",
                    (reason, booking["id"]),
                )
        store.execute(
            "UPDATE guided_tours SET status = 'cancelled', cancel_reason = ?"
            " WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "tour.cancel",
            "guided_tour",
            int(row["id"]),
            {"code": row["code"], "refund_cents": refunded},
        )
        return _tour_view(store, get_tour(store, int(row["id"])), on)


def complete(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_tour(store, ref)
        if row["status"] != "confirmed":
            raise ConflictError(f"{row['code']} is {row['status']}, not confirmed")
        if on < date.fromisoformat(str(row["tour_on"])):
            raise ConflictError(f"{row['code']} has not run yet")
        _recheck_tour(store, row)
        rows = _bookings(store, int(row["id"]))
        held = [r["code"] for r in rows if r["status"] == "booked"]
        if held:
            raise ConflictError(
                f"unconfirmed bookings still hold places on {row['code']}:"
                f" {', '.join(str(c) for c in held)}"
            )
        owing = [
            r["code"]
            for r in rows
            if r["status"] == "confirmed"
            and int(r["paid_cents"]) < int(r["price_cents"])
        ]
        if owing:
            raise ConflictError(
                f"bookings still owe their balance on {row['code']}:"
                f" {', '.join(str(c) for c in owing)}"
            )
        attended = _heads(rows, ("confirmed",))
        store.execute(
            "UPDATE tour_bookings SET status = 'attended'"
            " WHERE tour_id = ? AND status = 'confirmed'",
            (row["id"],),
        )
        store.execute(
            "UPDATE guided_tours SET status = 'completed', attended_heads = ?"
            " WHERE id = ?",
            (attended, row["id"]),
        )
        store.audit(
            actor,
            "tour.complete",
            "guided_tour",
            int(row["id"]),
            {"code": row["code"], "attended_heads": attended},
        )
        return _tour_view(store, get_tour(store, int(row["id"])), on)


def list_tours(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    guide_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, TOUR_STATUSES, "status")
    if kind is not None:
        require_choice(kind, KINDS, "kind")
    sql = "SELECT * FROM guided_tours WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if guide_ref is not None:
        sql += " AND guide_id = ?"
        params.append(get_person(store, guide_ref)["id"])
    sql += " ORDER BY tour_on, start_min, id"
    return [_tour_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_tour(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_tour(store, ref)
    view = _tour_view(store, row, on)
    view["booking_rows"] = [
        _booking_view(store, r, on) for r in _bookings(store, int(row["id"]))
    ]
    return view


def show_booking(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _booking_view(store, get_booking(store, ref), on or date.today())


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    tours = list_tours(store, on=on)
    live = [t for t in tours if t["status"] in TOUR_LIVE]
    bookings = [
        _booking_view(store, r, on)
        for r in store.all("SELECT * FROM tour_bookings ORDER BY id")
    ]
    live_bookings = [b for b in bookings if b["status"] in BOOKING_LIVE]
    return {
        "on": on.isoformat(),
        "deposit_outstanding": [
            {
                "code": b["code"],
                "tour": b["tour"],
                "tour_on": b["tour_on"],
                "deposit_due_cents": b["deposit_due_cents"],
                "paid_cents": b["paid_cents"],
            }
            for b in live_bookings
            if b["paid_cents"] < b["deposit_due_cents"]
        ],
        "balance_due_within_week": [
            {
                "code": b["code"],
                "tour": b["tour"],
                "tour_on": b["tour_on"],
                "balance_cents": b["balance_cents"],
            }
            for b in live_bookings
            if b["balance_cents"] > 0 and 0 <= b["days_until"] <= 7
        ],
        "below_min_group_within_week": [
            t["code"]
            for t in live
            if t["status"] == "scheduled"
            and t["heads_confirmed"] < t["min_group"]
            and 0 <= t["days_until"] <= 7
        ],
        "past_unresolved": [t["code"] for t in live if t["days_until"] < 0],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    tours = list_tours(store, on=on)
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for t in tours:
        by_status[str(t["status"])] = by_status.get(str(t["status"]), 0) + 1
        by_kind[str(t["kind"])] = by_kind.get(str(t["kind"]), 0) + 1
    bookings = [
        _booking_view(store, r, on)
        for r in store.all("SELECT * FROM tour_bookings ORDER BY id")
    ]
    return {
        "on": on.isoformat(),
        "tours": len(tours),
        "by_status": by_status,
        "by_kind": by_kind,
        "bookings": len(bookings),
        "heads_attended": sum(int(t["attended_heads"] or 0) for t in tours),
        "taken_cents": sum(int(b["paid_cents"]) for b in bookings),
        "refunded_cents": sum(int(b["refund_cents"] or 0) for b in bookings),
        "outstanding_cents": sum(
            int(b["balance_cents"]) for b in bookings if b["status"] in BOOKING_LIVE
        ),
        "next_tour": next(
            (
                t["code"]
                for t in tours
                if t["status"] in TOUR_LIVE and t["days_until"] >= 0
            ),
            None,
        ),
        "due": due_list(store, on=on),
    }
