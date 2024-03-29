"""Waste: what leaves the railway, in what, and with whom.

A heritage railway makes waste of very different kinds: ash from the
locomotives, waste oil from the shed, batteries, scrap metal, glass
from the buffet car, green waste from the lineside, and the general
rubbish of a busy station.  The law cares about the differences even
when the yard does not.  Hazardous waste -- oil, batteries, asbestos
cement, contaminated soil -- moves only with a consignment note, in
sealed containers, carried by a licensed carrier whose licence is in
date on the day.  Everything else still has a duty of care: who took
it, where it went, and what it weighed.

Each stream is a container at a station with a capacity and a clock.
Deposits fill it; collections empty it; a container may not be filled
past its capacity, and waste may not sit past its storage limit --
ash and general waste are collected monthly, oil may sit a quarter,
but nothing sits forever because nobody looked.  A contaminated
deposit in a recycling stream -- food in the glass bin, oil in the
scrap skip -- is recorded as what it is and flags the whole load:
the collection that takes it is charged as general waste and the
recycling rate tells the truth about it.

Carriers are registered with their licence number and its expiry;
a collection by a carrier whose licence has lapsed is refused at the
gate, in the book if not in the yard.  The report derives what the
railway actually recycled -- clean recycling, glass, metal, wood and
green waste collected, over everything collected -- so the figure
quoted to grant funders is arithmetic, not optimism.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import normalize_code, require_int_range, require_text

CATEGORIES = (
    "general",
    "recycling",
    "glass",
    "metal",
    "wood",
    "green",
    "food",
    "ash",
    "oil",
    "batteries",
    "electrical",
    "hazardous",
)
HAZARDOUS_CATEGORIES = ("oil", "batteries", "hazardous")
RECYCLABLE_CATEGORIES = ("recycling", "glass", "metal", "wood", "green")
CONTAINERS = ("skip", "bin", "drum", "tank", "cage", "bay")
# category -> default maximum storage days before collection is owed
STORAGE_LIMITS: dict[str, int] = {
    "general": 30,
    "recycling": 60,
    "glass": 60,
    "metal": 90,
    "wood": 90,
    "green": 45,
    "food": 14,
    "ash": 30,
    "oil": 90,
    "batteries": 90,
    "electrical": 90,
    "hazardous": 90,
}
STREAM_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("closed",),
    "closed": ("active",),
}
CARRIER_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
FULL_THRESHOLD_PERCENT = 85


def _require_choice(value: str, choices: tuple[str, ...], what: str) -> str:
    if value not in choices:
        raise ValidationError(f"{what} must be one of {', '.join(choices)}")
    return value


def get_stream(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "waste_streams", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such waste stream: {ref!r}")
    return row


def get_carrier(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "waste_carriers", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such waste carrier: {ref!r}")
    return row


def _stored(store: Store, stream_id: int) -> tuple[int, str | None, bool]:
    """Kilograms in the container, oldest uncollected deposit, taint."""
    deposited = store.one(
        "SELECT COALESCE(SUM(kg), 0) AS kg FROM waste_deposits WHERE stream_id = ?",
        (stream_id,),
    )
    collected = store.one(
        "SELECT COALESCE(SUM(kg), 0) AS kg, MAX(on_date) AS last"
        " FROM waste_collections WHERE stream_id = ?",
        (stream_id,),
    )
    stored = int(deposited["kg"] if deposited else 0) - int(
        collected["kg"] if collected else 0
    )
    last_collection = collected["last"] if collected else None
    oldest = store.one(
        "SELECT MIN(on_date) AS oldest,"
        " COALESCE(MAX(contaminated), 0) AS tainted FROM waste_deposits"
        " WHERE stream_id = ? AND (? IS NULL OR on_date > ?)",
        (stream_id, last_collection, last_collection),
    )
    return (
        stored,
        oldest["oldest"] if oldest and stored > 0 else None,
        bool(oldest["tainted"]) if oldest and stored > 0 else False,
    )


def _stream_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    stored, oldest, tainted = _stored(store, int(row["id"]))
    capacity = int(row["capacity_kg"])
    fill = round(100 * stored / capacity) if capacity else 0
    limit_days = int(row["max_storage_days"])
    storage_due = (
        date.fromisoformat(oldest) + timedelta(days=limit_days) if oldest else None
    )
    reasons: list[str] = []
    if row["status"] == "active" and fill >= FULL_THRESHOLD_PERCENT:
        reasons.append(f"container {fill}% full")
    if row["status"] == "active" and storage_due is not None and storage_due < on:
        reasons.append(
            f"oldest waste deposited {oldest} passed its {limit_days}-day limit"
        )
    if tainted:
        reasons.append("load is contaminated and will not count as recycling")
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "category": row["category"],
        "hazardous": row["category"] in HAZARDOUS_CATEGORIES,
        "station": get_station(store, int(row["station_id"]))["code"],
        "container": row["container"],
        "capacity_kg": capacity,
        "stored_kg": stored,
        "fill_percent": fill,
        "max_storage_days": limit_days,
        "oldest_deposit_on": oldest,
        "storage_due_on": storage_due.isoformat() if storage_due else None,
        "storage_overdue": bool(
            row["status"] == "active" and storage_due is not None and storage_due < on
        ),
        "contaminated": tainted,
        "status": row["status"],
        "attention_reasons": reasons,
    }


def add_stream(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    category: str,
    station_ref: str | int,
    container: str = "skip",
    capacity_kg: int,
    max_storage_days: int | None = None,
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="waste stream code")
    name = require_text(name, what="name", max_len=200)
    _require_choice(category, CATEGORIES, "category")
    _require_choice(container, CONTAINERS, "container")
    capacity_kg = require_int_range(
        capacity_kg, what="capacity_kg", low=1, high=100_000
    )
    if category in HAZARDOUS_CATEGORIES and container not in ("drum", "tank", "cage"):
        raise ValidationError(
            f"{category} waste is kept sealed in a drum, tank or cage,"
            f" not an open {container}"
        )
    if category == "food" and container not in ("bin", "drum"):
        raise ValidationError("food waste goes in a lidded bin or drum")
    limit = (
        max_storage_days if max_storage_days is not None else STORAGE_LIMITS[category]
    )
    limit = require_int_range(limit, what="max_storage_days", low=1, high=365)
    registered_on = registered_on or date.today()
    with store.write():
        station_id = int(get_station(store, station_ref)["id"])
        if store.one("SELECT id FROM waste_streams WHERE code = ?", (code,)):
            raise ConflictError(f"waste stream {code} already exists")
        stream_id = store.execute(
            "INSERT INTO waste_streams (code, name, category, station_id,"
            " container, capacity_kg, max_storage_days, status,"
            " registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                category,
                station_id,
                container,
                capacity_kg,
                limit,
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "waste.stream.add",
            "waste_streams",
            stream_id,
            {"code": code, "category": category},
        )
        return _stream_view(store, get_stream(store, stream_id), registered_on)


def set_stream_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="status reason", max_len=300)
    with store.write():
        row = get_stream(store, ref)
        check_transition("waste stream", str(row["status"]), status, STREAM_STATUSES)
        if status == "closed":
            stored, _, _ = _stored(store, int(row["id"]))
            if stored > 0:
                raise ConflictError(
                    f"{row['code']} still holds {stored} kg; collect it before"
                    " closing the stream"
                )
        store.execute(
            "UPDATE waste_streams SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "waste.stream.status",
            "waste_streams",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _stream_view(store, get_stream(store, int(row["id"])), on)


def add_carrier(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    licence_no: str,
    licence_expires: date,
    hazardous_licensed: bool = False,
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="carrier code")
    name = require_text(name, what="carrier name", max_len=200)
    licence_no = require_text(licence_no, what="licence number", max_len=60)
    registered_on = registered_on or date.today()
    if licence_expires < registered_on:
        raise ValidationError("that carrier licence has already expired")
    with store.write():
        if store.one("SELECT id FROM waste_carriers WHERE code = ?", (code,)):
            raise ConflictError(f"waste carrier {code} already exists")
        carrier_id = store.execute(
            "INSERT INTO waste_carriers (code, name, licence_no,"
            " licence_expires, hazardous_licensed, status, registered_on,"
            " created_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                licence_no,
                licence_expires.isoformat(),
                1 if hazardous_licensed else 0,
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "waste.carrier.add",
            "waste_carriers",
            carrier_id,
            {"code": code, "licence_no": licence_no},
        )
        return _carrier_view(store, get_carrier(store, carrier_id), registered_on)


def _carrier_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    collections = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(kg), 0) AS kg,"
        " COALESCE(SUM(cost_cents), 0) AS cost FROM waste_collections"
        " WHERE carrier_id = ?",
        (row["id"],),
    )
    expires = date.fromisoformat(str(row["licence_expires"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "licence_no": row["licence_no"],
        "licence_expires": row["licence_expires"],
        "licence_valid": row["status"] == "active" and expires >= on,
        "licence_days_left": (expires - on).days,
        "hazardous_licensed": bool(row["hazardous_licensed"]),
        "status": row["status"],
        "collections": int(collections["n"]) if collections else 0,
        "collected_kg": int(collections["kg"]) if collections else 0,
        "charged_cents": int(collections["cost"]) if collections else 0,
    }


def set_carrier_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="status reason", max_len=300)
    with store.write():
        row = get_carrier(store, ref)
        check_transition("waste carrier", str(row["status"]), status, CARRIER_STATUSES)
        store.execute(
            "UPDATE waste_carriers SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "waste.carrier.status",
            "waste_carriers",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _carrier_view(store, get_carrier(store, int(row["id"])), on)


def renew_licence(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    licence_no: str,
    licence_expires: date,
    hazardous_licensed: bool | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    licence_no = require_text(licence_no, what="licence number", max_len=60)
    on = on or date.today()
    if licence_expires < on:
        raise ValidationError("the renewed licence is already out of date")
    with store.write():
        row = get_carrier(store, ref)
        if row["status"] == "closed":
            raise ConflictError(f"carrier {row['code']} is closed")
        if licence_expires.isoformat() <= str(row["licence_expires"]):
            raise ValidationError(
                "a renewal extends the licence; the new expiry is not later"
                " than the old"
            )
        store.execute(
            "UPDATE waste_carriers SET licence_no = ?, licence_expires = ?,"
            " hazardous_licensed = ? WHERE id = ?",
            (
                licence_no,
                licence_expires.isoformat(),
                (
                    int(row["hazardous_licensed"])
                    if hazardous_licensed is None
                    else 1
                    if hazardous_licensed
                    else 0
                ),
                row["id"],
            ),
        )
        store.audit(
            actor,
            "waste.carrier.licence",
            "waste_carriers",
            int(row["id"]),
            {"code": row["code"], "licence_expires": licence_expires.isoformat()},
        )
        return _carrier_view(store, get_carrier(store, int(row["id"])), on)


def deposit(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kg: int,
    by_ref: str | int,
    on: date | None = None,
    source_note: str = "",
    contaminated: bool = False,
) -> dict[str, Any]:
    actor = require_actor(actor)
    kg = require_int_range(kg, what="kg", low=1, high=100_000)
    on = on or date.today()
    if contaminated and not source_note.strip():
        raise ValidationError("a contaminated deposit says what contaminated it")
    with store.write():
        row = get_stream(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"waste stream {row['code']} is {row['status']}")
        stored, _, _ = _stored(store, int(row["id"]))
        if stored + kg > int(row["capacity_kg"]):
            raise ConflictError(
                f"{row['code']} holds {stored} of {row['capacity_kg']} kg;"
                f" another {kg} kg will not fit -- book a collection"
            )
        by_id = int(get_person(store, by_ref)["id"])
        code = next_code(store, "waste_deposits", "DEP")
        deposit_id = store.execute(
            "INSERT INTO waste_deposits (code, stream_id, kg, deposited_by_id,"
            " on_date, source_note, contaminated, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                kg,
                by_id,
                on.isoformat(),
                source_note.strip()[:300],
                1 if contaminated else 0,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "waste.deposit",
            "waste_deposits",
            deposit_id,
            {"code": code, "stream": row["code"], "kg": kg},
        )
        return _stream_view(store, get_stream(store, int(row["id"])), on)


def collect(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    carrier_ref: str | int,
    kg: int | None = None,
    on: date | None = None,
    consignment_note: str = "",
    destination: str = "",
    cost_cents: int = 0,
    ticket_ref: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    cost_cents = require_int_range(
        cost_cents, what="cost_cents", low=0, high=10_000_000
    )
    destination = require_text(destination, what="destination", max_len=200)
    with store.write():
        row = get_stream(store, ref)
        carrier = get_carrier(store, carrier_ref)
        if carrier["status"] != "active":
            raise ConflictError(f"carrier {carrier['code']} is {carrier['status']}")
        if str(carrier["licence_expires"]) < on.isoformat():
            raise ConflictError(
                f"carrier {carrier['code']} licence expired"
                f" {carrier['licence_expires']}; waste does not leave with them"
            )
        hazardous = row["category"] in HAZARDOUS_CATEGORIES
        if hazardous:
            if not carrier["hazardous_licensed"]:
                raise ConflictError(
                    f"{carrier['code']} is not licensed for hazardous waste"
                )
            if not consignment_note.strip():
                raise ValidationError(
                    "hazardous waste moves only with a consignment note number"
                )
        stored, _, tainted = _stored(store, int(row["id"]))
        if stored <= 0:
            raise ConflictError(f"{row['code']} is empty; there is nothing to collect")
        take = (
            stored
            if kg is None
            else require_int_range(kg, what="kg", low=1, high=100_000)
        )
        if take > stored:
            raise ValidationError(
                f"cannot collect {take} kg from {row['code']}, which holds"
                f" {stored} kg"
            )
        code = next_code(store, "waste_collections", "COL")
        collection_id = store.execute(
            "INSERT INTO waste_collections (code, stream_id, carrier_id, kg,"
            " on_date, consignment_note, destination, cost_cents, ticket_ref,"
            " contaminated, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                carrier["id"],
                take,
                on.isoformat(),
                consignment_note.strip()[:60],
                destination,
                cost_cents,
                ticket_ref.strip()[:60],
                1 if tainted else 0,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "waste.collect",
            "waste_collections",
            collection_id,
            {
                "code": code,
                "stream": row["code"],
                "carrier": carrier["code"],
                "kg": take,
                "contaminated": tainted,
            },
        )
        view = _stream_view(store, get_stream(store, int(row["id"])), on)
        view["collection"] = {
            "code": code,
            "kg": take,
            "carrier": carrier["code"],
            "destination": destination,
            "cost_cents": cost_cents,
            "contaminated": tainted,
        }
        return view


def list_streams(
    store: Store,
    *,
    status: str | None = None,
    category: str | None = None,
    station_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        _require_choice(status, tuple(STREAM_STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if category is not None:
        _require_choice(category, CATEGORIES, "category")
        clauses.append("category = ?")
        params.append(category)
    if station_ref is not None:
        clauses.append("station_id = ?")
        params.append(int(get_station(store, station_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM waste_streams{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_stream_view(store, row, on) for row in rows]


def list_carriers(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        _require_choice(status, tuple(CARRIER_STATUSES), "status")
        rows = store.all(
            "SELECT * FROM waste_carriers WHERE status = ? ORDER BY code", (status,)
        )
    else:
        rows = store.all("SELECT * FROM waste_carriers ORDER BY code")
    return [_carrier_view(store, row, on) for row in rows]


def show_stream(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_stream(store, ref)
    view = _stream_view(store, row, on)
    view["deposits"] = [
        {
            "code": d["code"],
            "kg": d["kg"],
            "on": d["on_date"],
            "by": d["by_code"],
            "source_note": d["source_note"],
            "contaminated": bool(d["contaminated"]),
        }
        for d in store.all(
            "SELECT d.*, p.code AS by_code FROM waste_deposits d"
            " JOIN people p ON p.id = d.deposited_by_id"
            " WHERE d.stream_id = ? ORDER BY d.on_date, d.id",
            (row["id"],),
        )
    ]
    view["collections"] = [
        {
            "code": c["code"],
            "kg": c["kg"],
            "on": c["on_date"],
            "carrier": c["carrier_code"],
            "destination": c["destination"],
            "cost_cents": c["cost_cents"],
            "consignment_note": c["consignment_note"],
            "contaminated": bool(c["contaminated"]),
        }
        for c in store.all(
            "SELECT c.*, w.code AS carrier_code FROM waste_collections c"
            " JOIN waste_carriers w ON w.id = c.carrier_id"
            " WHERE c.stream_id = ? ORDER BY c.on_date, c.id",
            (row["id"],),
        )
    ]
    return view


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    streams = list_streams(store, status="active", on=on)
    collections_due = [
        {
            "stream": v["code"],
            "category": v["category"],
            "station": v["station"],
            "stored_kg": v["stored_kg"],
            "fill_percent": v["fill_percent"],
            "reasons": v["attention_reasons"],
        }
        for v in streams
        if v["fill_percent"] >= FULL_THRESHOLD_PERCENT or v["storage_overdue"]
    ]
    licences = [
        {
            "carrier": c["code"],
            "licence_expires": c["licence_expires"],
            "days_left": c["licence_days_left"],
        }
        for c in list_carriers(store, status="active", on=on)
        if c["licence_days_left"] <= 60
    ]
    return {
        "on": on.isoformat(),
        "collections_due": collections_due,
        "licences_expiring": licences,
        "count": len(collections_due) + len(licences),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    streams = list_streams(store, on=on)
    by_category: dict[str, dict[str, int]] = {}
    for row in store.all(
        "SELECT s.category AS category, COALESCE(SUM(d.kg), 0) AS kg"
        " FROM waste_streams s LEFT JOIN waste_deposits d ON d.stream_id = s.id"
        " GROUP BY s.category"
    ):
        by_category[row["category"]] = {
            "deposited_kg": int(row["kg"]),
            "collected_kg": 0,
            "cost_cents": 0,
        }
    total_collected = 0
    recycled = 0
    total_cost = 0
    hazardous_collections = 0
    for row in store.all(
        "SELECT s.category AS category, c.kg AS kg, c.cost_cents AS cost,"
        " c.contaminated AS contaminated FROM waste_collections c"
        " JOIN waste_streams s ON s.id = c.stream_id"
    ):
        entry = by_category.setdefault(
            row["category"], {"deposited_kg": 0, "collected_kg": 0, "cost_cents": 0}
        )
        entry["collected_kg"] += int(row["kg"])
        entry["cost_cents"] += int(row["cost"])
        total_collected += int(row["kg"])
        total_cost += int(row["cost"])
        if row["category"] in RECYCLABLE_CATEGORIES and not row["contaminated"]:
            recycled += int(row["kg"])
        if row["category"] in HAZARDOUS_CATEGORIES:
            hazardous_collections += 1
    return {
        "on": on.isoformat(),
        "streams": len(streams),
        "active_streams": sum(1 for v in streams if v["status"] == "active"),
        "stored_kg": sum(int(v["stored_kg"]) for v in streams),
        "by_category": by_category,
        "collected_kg": total_collected,
        "recycled_kg": recycled,
        "recycling_rate_percent": (
            round(100 * recycled / total_collected) if total_collected else 0
        ),
        "collection_cost_cents": total_cost,
        "hazardous_collections": hazardous_collections,
        "storage_overdue": sum(1 for v in streams if v["storage_overdue"]),
    }
