"""Parcels office: left luggage and parcels carried by train.

A heritage line still earns honest money carrying parcels between its
stations: the box of parts for the far end, the hamper for the cafe,
the wedding dress that must not travel by road.  A parcel is accepted
over the counter, priced by weight band and the distance the line
actually runs, loaded into the guard's van of a named service, and
held on the destination shelf against a storage fee once the grace
days run out.

The rules are the railway's.  Nothing over fifty kilos goes by hand,
a valuable parcel travels only against a declared value and is handed
over only to its named recipient, a perishable parcel must be loaded
within a day and is disposed of quickly if nobody claims it, and an
ordinary parcel left a month on the shelf is disposed of on the
record.  Every custody change writes a parcel_events row, so when a
sender asks where their box went, the answer is a chain, not a shrug.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .line import check_journey_stations, get_station, sections_between
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .trains import get_service
from .values import require_int_range, require_text

KINDS = ("standard", "fragile", "perishable", "valuable")
STATUSES = (
    "accepted",
    "loaded",
    "arrived",
    "collected",
    "returned",
    "disposed",
    "lost",
)
LIVE_STATUSES = ("accepted", "loaded", "arrived")
MAX_WEIGHT_G = 50_000
# (upper weight in grams, base charge in cents) bands, lightest first.
WEIGHT_BANDS = ((2_000, 400), (10_000, 700), (25_000, 1_200), (50_000, 1_800))
DISTANCE_CENTS_PER_KM = 20
FRAGILE_SURCHARGE_PERCENT = 50
PERISHABLE_SURCHARGE_CENTS = 200
VALUABLE_INSURANCE_PERCENT = 2
VALUABLE_INSURANCE_MIN_CENTS = 300
STORAGE_GRACE_DAYS = 2
STORAGE_FEE_CENTS_PER_DAY = 150
PERISHABLE_LOAD_DAYS = 1
PERISHABLE_DISPOSE_DAYS = 3
UNCLAIMED_DISPOSE_DAYS = 30
LOST_COMPENSATION_CAP_CENTS = 50_000


def get_parcel(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "parcels", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such parcel: {ref!r}")
    return row


def _station_code(store: Store, station_id: int) -> str:
    return str(get_station(store, station_id)["code"])


def storage_due_cents(parcel: dict[str, Any], on: date) -> int:
    """Storage owed for an arrived parcel as of ``on`` (grace first)."""
    if parcel["status"] != "arrived" or not parcel["arrived_on"]:
        return 0
    arrived = date.fromisoformat(str(parcel["arrived_on"]))
    billable = (on - arrived).days - STORAGE_GRACE_DAYS
    return max(0, billable) * STORAGE_FEE_CENTS_PER_DAY


def _view(
    store: Store, row: dict[str, Any], *, on: date | None = None
) -> dict[str, Any]:
    service_code = None
    if row["service_id"] is not None:
        service_code = get_service(store, int(row["service_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "sender": row["sender_name"],
        "recipient": row["recipient_name"],
        "from_station": _station_code(store, int(row["from_station_id"])),
        "to_station": _station_code(store, int(row["to_station_id"])),
        "description": row["description"],
        "kind": row["kind"],
        "weight_g": row["weight_g"],
        "distance_m": row["distance_m"],
        "declared_value_cents": row["declared_value_cents"],
        "charge_cents": row["charge_cents"],
        "paid_cents": row["paid_cents"],
        "status": row["status"],
        "service": service_code,
        "accepted_on": row["accepted_on"],
        "loaded_on": row["loaded_on"],
        "arrived_on": row["arrived_on"],
        "closed_on": row["closed_on"],
        "collected_by": row["collected_by"] or None,
        "storage_due_cents": storage_due_cents(row, on or date.today()),
        "storage_fee_cents": row["storage_fee_cents"],
        "refund_cents": row["refund_cents"],
        "compensation_cents": row["compensation_cents"],
        "close_reason": row["close_reason"] or None,
    }


def _record_event(
    store: Store,
    parcel_id: int,
    event: str,
    actor: str,
    on: date,
    *,
    station_id: int | None = None,
    service_id: int | None = None,
    note: str = "",
) -> None:
    store.execute(
        "INSERT INTO parcel_events (parcel_id, event, station_id,"
        " service_id, actor, note, on_date, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            parcel_id,
            event,
            station_id,
            service_id,
            actor,
            note,
            on.isoformat(),
            now_iso(),
        ),
    )


def quote_charge_cents(
    *, weight_g: int, distance_m: int, kind: str, declared_value_cents: int
) -> dict[str, Any]:
    """The counter quote: weight band, distance, kind surcharges."""
    if kind not in KINDS:
        raise ValidationError(f"parcel kind must be one of {', '.join(KINDS)}")
    require_int_range(weight_g, what="weight_g", low=1, high=MAX_WEIGHT_G)
    if declared_value_cents < 0:
        raise ValidationError("declared value cannot be negative")
    if kind == "valuable" and declared_value_cents <= 0:
        raise ValidationError("a valuable parcel travels only against a declared value")
    base = next(cents for limit, cents in WEIGHT_BANDS if weight_g <= limit)
    started_km = -(-distance_m // 1000)
    distance_cents = started_km * DISTANCE_CENTS_PER_KM
    surcharge = 0
    if kind == "fragile":
        surcharge = (base + distance_cents) * FRAGILE_SURCHARGE_PERCENT // 100
    elif kind == "perishable":
        surcharge = PERISHABLE_SURCHARGE_CENTS
    elif kind == "valuable":
        surcharge = max(
            VALUABLE_INSURANCE_MIN_CENTS,
            declared_value_cents * VALUABLE_INSURANCE_PERCENT // 100,
        )
    return {
        "weight_g": weight_g,
        "distance_m": distance_m,
        "kind": kind,
        "base_cents": base,
        "distance_cents": distance_cents,
        "surcharge_cents": surcharge,
        "charge_cents": base + distance_cents + surcharge,
    }


def _route_distance_m(
    store: Store, from_station: dict[str, Any], to_station: dict[str, Any]
) -> int:
    sections = sections_between(store, int(from_station["id"]), int(to_station["id"]))
    if not sections:
        raise ConflictError(
            f"no line runs from {from_station['code']}"
            f" to {to_station['code']}; the parcel cannot travel"
        )
    return sum(int(s["length_m"]) for s in sections)


def accept_parcel(
    store: Store,
    actor: str | None,
    *,
    sender_name: str,
    recipient_name: str,
    from_station: str | int,
    to_station: str | int,
    description: str,
    weight_g: int,
    amount_cents: int,
    kind: str = "standard",
    declared_value_cents: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    sender_name = require_text(sender_name, what="sender name")
    recipient_name = require_text(recipient_name, what="recipient name")
    description = require_text(description, what="description")
    with store.write():
        origin = get_station(store, from_station)
        destination = get_station(store, to_station)
        if origin["id"] == destination["id"]:
            raise ValidationError(
                "a parcel to the same station needs no train; hand it over"
            )
        for station in (origin, destination):
            if station["status"] == "closed":
                raise ConflictError(
                    f"station {station['code']} is closed;"
                    " its parcels office takes nothing"
                )
        distance_m = _route_distance_m(store, origin, destination)
        quote = quote_charge_cents(
            weight_g=weight_g,
            distance_m=distance_m,
            kind=kind,
            declared_value_cents=declared_value_cents,
        )
        if amount_cents != quote["charge_cents"]:
            raise ValidationError(
                f"carriage is {quote['charge_cents']} cents"
                f" ({quote['base_cents']} weight +"
                f" {quote['distance_cents']} distance +"
                f" {quote['surcharge_cents']} surcharge);"
                f" {amount_cents} is not exact payment"
            )
        code = next_code(store, "parcels", "PAR")
        parcel_id = store.execute(
            "INSERT INTO parcels (code, sender_name, recipient_name,"
            " from_station_id, to_station_id, description, kind, weight_g,"
            " distance_m, declared_value_cents, charge_cents, paid_cents,"
            " accepted_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                sender_name,
                recipient_name,
                origin["id"],
                destination["id"],
                description,
                kind,
                weight_g,
                distance_m,
                declared_value_cents,
                quote["charge_cents"],
                amount_cents,
                on.isoformat(),
                now_iso(),
            ),
        )
        _record_event(
            store,
            parcel_id,
            "accepted",
            actor,
            on,
            station_id=int(origin["id"]),
            note=f"from {sender_name} for {recipient_name}",
        )
        store.audit(
            actor,
            "parcel.accept",
            "parcel",
            parcel_id,
            {
                "code": code,
                "from": origin["code"],
                "to": destination["code"],
                "kind": kind,
                "charge_cents": quote["charge_cents"],
            },
        )
        return _view(store, get_parcel(store, parcel_id), on=on)


def load_parcel(
    store: Store,
    actor: str | None,
    *,
    parcel_ref: str | int,
    service_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        parcel = get_parcel(store, parcel_ref)
        if parcel["status"] != "accepted":
            raise ConflictError(
                f"parcel {parcel['code']} is {parcel['status']};"
                " only an accepted parcel can be loaded"
            )
        service = get_service(store, service_ref, on=on)
        if service["status"] in ("cancelled", "completed"):
            raise ConflictError(
                f"service {service['code']} is {service['status']};"
                " nothing loads onto it"
            )
        if str(service["service_date"]) < str(parcel["accepted_on"]):
            raise ValidationError(
                f"service {service['code']} ran on"
                f" {service['service_date']}, before the parcel was"
                f" accepted on {parcel['accepted_on']}"
            )
        origin = get_station(store, int(parcel["from_station_id"]))
        destination = get_station(store, int(parcel["to_station_id"]))
        problems = check_journey_stations(store, service, origin, destination)
        if problems:
            raise ConflictError(
                f"parcel {parcel['code']} cannot ride"
                f" {service['code']}: " + "; ".join(problems)
            )
        if parcel["kind"] == "perishable":
            deadline = date.fromisoformat(str(parcel["accepted_on"])) + timedelta(
                days=PERISHABLE_LOAD_DAYS
            )
            if date.fromisoformat(str(service["service_date"])) > deadline:
                raise ConflictError(
                    f"perishable parcel {parcel['code']} was accepted on"
                    f" {parcel['accepted_on']} and must travel by"
                    f" {deadline.isoformat()}; {service['code']} runs"
                    f" {service['service_date']}"
                )
        store.execute(
            "UPDATE parcels SET status = 'loaded', service_id = ?,"
            " loaded_on = ? WHERE id = ?",
            (service["id"], service["service_date"], parcel["id"]),
        )
        _record_event(
            store,
            int(parcel["id"]),
            "loaded",
            actor,
            date.fromisoformat(str(service["service_date"])),
            station_id=int(origin["id"]),
            service_id=int(service["id"]),
            note=f"into the guard's van of {service['code']}",
        )
        store.audit(
            actor,
            "parcel.load",
            "parcel",
            int(parcel["id"]),
            {
                "code": parcel["code"],
                "service": service["code"],
            },
        )
        return _view(store, get_parcel(store, int(parcel["id"])), on=on)


def arrive_parcel(
    store: Store,
    actor: str | None,
    *,
    parcel_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        parcel = get_parcel(store, parcel_ref)
        if parcel["status"] != "loaded":
            raise ConflictError(
                f"parcel {parcel['code']} is {parcel['status']};"
                " only a loaded parcel can arrive"
            )
        if on.isoformat() < str(parcel["loaded_on"]):
            raise ValidationError(
                f"parcel {parcel['code']} was loaded on"
                f" {parcel['loaded_on']}; it cannot arrive on"
                f" {on.isoformat()}"
            )
        store.execute(
            "UPDATE parcels SET status = 'arrived', arrived_on = ?" " WHERE id = ?",
            (on.isoformat(), parcel["id"]),
        )
        _record_event(
            store,
            int(parcel["id"]),
            "arrived",
            actor,
            on,
            station_id=int(parcel["to_station_id"]),
            service_id=int(parcel["service_id"]),
            note="onto the destination shelf",
        )
        store.audit(
            actor,
            "parcel.arrive",
            "parcel",
            int(parcel["id"]),
            {
                "code": parcel["code"],
            },
        )
        return _view(store, get_parcel(store, int(parcel["id"])), on=on)


def collect_parcel(
    store: Store,
    actor: str | None,
    *,
    parcel_ref: str | int,
    collected_by: str,
    amount_cents: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    collected_by = require_text(collected_by, what="collector name")
    with store.write():
        parcel = get_parcel(store, parcel_ref)
        if parcel["status"] != "arrived":
            raise ConflictError(
                f"parcel {parcel['code']} is {parcel['status']};"
                " only an arrived parcel can be collected"
            )
        if parcel["kind"] == "valuable" and (
            collected_by.strip().lower()
            != str(parcel["recipient_name"]).strip().lower()
        ):
            raise ConflictError(
                f"valuable parcel {parcel['code']} is handed over only"
                f" to {parcel['recipient_name']}, not {collected_by}"
            )
        due = storage_due_cents(parcel, on)
        if amount_cents != due:
            raise ValidationError(
                f"storage due on {parcel['code']} is {due} cents"
                f" ({STORAGE_GRACE_DAYS} grace days, then"
                f" {STORAGE_FEE_CENTS_PER_DAY} a day);"
                f" {amount_cents} is not exact payment"
            )
        store.execute(
            "UPDATE parcels SET status = 'collected', closed_on = ?,"
            " collected_by = ?, storage_fee_cents = ? WHERE id = ?",
            (on.isoformat(), collected_by, due, parcel["id"]),
        )
        _record_event(
            store,
            int(parcel["id"]),
            "collected",
            actor,
            on,
            station_id=int(parcel["to_station_id"]),
            note=f"handed to {collected_by}",
        )
        store.audit(
            actor,
            "parcel.collect",
            "parcel",
            int(parcel["id"]),
            {
                "code": parcel["code"],
                "collected_by": collected_by,
                "storage_fee_cents": due,
            },
        )
        return _view(store, get_parcel(store, int(parcel["id"])), on=on)


def _close_parcel(
    store: Store,
    actor: str,
    parcel: dict[str, Any],
    *,
    status: str,
    reason: str,
    on: date,
    refund_cents: int = 0,
    compensation_cents: int = 0,
) -> dict[str, Any]:
    store.execute(
        "UPDATE parcels SET status = ?, closed_on = ?, close_reason = ?,"
        " refund_cents = ?, compensation_cents = ? WHERE id = ?",
        (
            status,
            on.isoformat(),
            reason,
            refund_cents,
            compensation_cents,
            parcel["id"],
        ),
    )
    _record_event(
        store,
        int(parcel["id"]),
        status,
        actor,
        on,
        station_id=int(parcel["to_station_id"])
        if parcel["status"] == "arrived"
        else int(parcel["from_station_id"]),
        service_id=int(parcel["service_id"])
        if parcel["service_id"] is not None
        else None,
        note=reason,
    )
    store.audit(
        actor,
        f"parcel.{status}",
        "parcel",
        int(parcel["id"]),
        {
            "code": parcel["code"],
            "reason": reason,
            "refund_cents": refund_cents,
            "compensation_cents": compensation_cents,
        },
    )
    return _view(store, get_parcel(store, int(parcel["id"])), on=on)


def return_parcel(
    store: Store,
    actor: str | None,
    *,
    parcel_ref: str | int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="return reason")
    with store.write():
        parcel = get_parcel(store, parcel_ref)
        if parcel["status"] not in LIVE_STATUSES:
            raise ConflictError(
                f"parcel {parcel['code']} is {parcel['status']};"
                " it cannot be returned"
            )
        # Not yet carried: the whole charge comes back.  Carried and
        # unclaimed: the line keeps half for the work done.
        refund = (
            int(parcel["paid_cents"])
            if parcel["status"] == "accepted"
            else int(parcel["paid_cents"]) // 2
        )
        return _close_parcel(
            store,
            actor,
            parcel,
            status="returned",
            reason=reason,
            on=on,
            refund_cents=refund,
        )


def dispose_parcel(
    store: Store,
    actor: str | None,
    *,
    parcel_ref: str | int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="disposal reason")
    with store.write():
        parcel = get_parcel(store, parcel_ref)
        if parcel["status"] != "arrived":
            raise ConflictError(
                f"parcel {parcel['code']} is {parcel['status']};"
                " only an arrived, unclaimed parcel is disposed of"
            )
        limit = (
            PERISHABLE_DISPOSE_DAYS
            if parcel["kind"] == "perishable"
            else UNCLAIMED_DISPOSE_DAYS
        )
        shelf_days = (on - date.fromisoformat(str(parcel["arrived_on"]))).days
        if shelf_days < limit:
            raise ConflictError(
                f"parcel {parcel['code']} has waited {shelf_days} days;"
                f" disposal is allowed after {limit}"
            )
        return _close_parcel(
            store,
            actor,
            parcel,
            status="disposed",
            reason=reason,
            on=on,
        )


def mark_lost(
    store: Store,
    actor: str | None,
    *,
    parcel_ref: str | int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="loss reason")
    with store.write():
        parcel = get_parcel(store, parcel_ref)
        if parcel["status"] not in LIVE_STATUSES:
            raise ConflictError(
                f"parcel {parcel['code']} is {parcel['status']};"
                " it cannot be marked lost"
            )
        compensation = min(
            int(parcel["declared_value_cents"]), LOST_COMPENSATION_CAP_CENTS
        )
        return _close_parcel(
            store,
            actor,
            parcel,
            status="lost",
            reason=reason,
            on=on,
            refund_cents=int(parcel["paid_cents"]),
            compensation_cents=compensation,
        )


def show_parcel(
    store: Store, parcel_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    parcel = get_parcel(store, parcel_ref)
    view = _view(store, parcel, on=on)
    events = store.all(
        "SELECT * FROM parcel_events WHERE parcel_id = ? ORDER BY id",
        (parcel["id"],),
    )
    view["events"] = [
        {
            "event": e["event"],
            "on": e["on_date"],
            "station": _station_code(store, int(e["station_id"]))
            if e["station_id"] is not None
            else None,
            "service": get_service(store, int(e["service_id"]))["code"]
            if e["service_id"] is not None
            else None,
            "actor": e["actor"],
            "note": e["note"] or None,
        }
        for e in events
    ]
    return view


def list_parcels(
    store: Store,
    *,
    status: str | None = None,
    station: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    rows = store.all("SELECT * FROM parcels ORDER BY id")
    if station is not None:
        station_row = get_station(store, station)
        sid = int(station_row["id"])
        rows = [
            r
            for r in rows
            if (r["status"] == "accepted" and int(r["from_station_id"]) == sid)
            or (r["status"] == "arrived" and int(r["to_station_id"]) == sid)
        ]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_view(store, r, on=on) for r in rows]


def overdue_parcels(store: Store, *, on: date | None = None) -> list[dict[str, Any]]:
    """Arrived parcels past their grace days, worst first."""
    on = on or date.today()
    rows = store.all(
        "SELECT * FROM parcels WHERE status = 'arrived' ORDER BY arrived_on, id"
    )
    overdue = []
    for row in rows:
        due = storage_due_cents(row, on)
        if due <= 0:
            continue
        view = _view(store, row, on=on)
        view["shelf_days"] = (on - date.fromisoformat(str(row["arrived_on"]))).days
        view["disposable"] = view["shelf_days"] >= (
            PERISHABLE_DISPOSE_DAYS
            if row["kind"] == "perishable"
            else UNCLAIMED_DISPOSE_DAYS
        )
        overdue.append(view)
    return sorted(overdue, key=lambda v: (-v["shelf_days"], v["code"]))


def parcel_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM parcels WHERE accepted_on BETWEEN ? AND ? ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_status: dict[str, int] = {}
    by_kind: dict[str, dict[str, Any]] = {}
    by_route: dict[str, dict[str, Any]] = {}
    transit_days: list[int] = []
    for row in rows:
        by_status[str(row["status"])] = by_status.get(str(row["status"]), 0) + 1
        kind_bucket = by_kind.setdefault(
            str(row["kind"]),
            {"kind": row["kind"], "parcels": 0, "charges_cents": 0},
        )
        kind_bucket["parcels"] += 1
        kind_bucket["charges_cents"] += int(row["charge_cents"])
        route = (
            f"{_station_code(store, int(row['from_station_id']))}"
            f"-{_station_code(store, int(row['to_station_id']))}"
        )
        route_bucket = by_route.setdefault(
            route, {"route": route, "parcels": 0, "charges_cents": 0, "weight_g": 0}
        )
        route_bucket["parcels"] += 1
        route_bucket["charges_cents"] += int(row["charge_cents"])
        route_bucket["weight_g"] += int(row["weight_g"])
        if row["arrived_on"]:
            transit_days.append(
                (
                    date.fromisoformat(str(row["arrived_on"]))
                    - date.fromisoformat(str(row["accepted_on"]))
                ).days
            )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "parcels": len(rows),
        "by_status": by_status,
        "charges_cents": sum(int(r["charge_cents"]) for r in rows),
        "storage_fees_cents": sum(int(r["storage_fee_cents"]) for r in rows),
        "refunds_cents": sum(int(r["refund_cents"]) for r in rows),
        "compensation_cents": sum(int(r["compensation_cents"]) for r in rows),
        "net_cents": (
            sum(int(r["paid_cents"]) for r in rows)
            + sum(int(r["storage_fee_cents"]) for r in rows)
            - sum(int(r["refund_cents"]) for r in rows)
            - sum(int(r["compensation_cents"]) for r in rows)
        ),
        "total_weight_g": sum(int(r["weight_g"]) for r in rows),
        "average_transit_days": (
            round(sum(transit_days) / len(transit_days), 2) if transit_days else None
        ),
        "by_kind": sorted(by_kind.values(), key=lambda b: b["kind"]),
        "by_route": sorted(
            by_route.values(), key=lambda b: (-b["parcels"], b["route"])
        ),
    }
