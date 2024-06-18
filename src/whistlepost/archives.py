"""Heritage archive and artefacts: stores, loans and conservation.

The railway's paper and objects live in named storage locations --
a building and room, optionally at a station -- each with an
environment class, a capacity in items, and temperature/humidity
target ranges (class defaults unless set explicitly).  Occupancy is
derived from the items assigned there; an item out on loan keeps
its shelf reserved, so occupancy counts everything except
deaccessioned items.  A location cannot take items past capacity,
sensitive material (photos, textiles, artwork, documents, or
anything fragile) cannot go into an uncontrolled store, and a
location holding items cannot retire.  Environmental readings are
judged against the location's own targets, never asserted: the
excursion flag and its reasons are derived at read time.

An artefact is accessioned, then catalogued (which needs a donor
or a provenance note on record), then it may go on display, out on
loan, or into conservation, and may be withdrawn or, after a
separately approved proposal, deaccessioned.  Poor or fragile
items cannot be displayed or lent; they need conservation first.
Insurance value is derived from valuation with an uplift -- a
quarter, or half for fragile items that need specialist handling
-- rounded up so cover is never a cent short.

Conservation treatments are planned, started (which moves the item
into conservation and freezes its condition before), costed through
a small ledger (labour, materials, external), and completed with a
condition after that may not be worse than before; completion
returns the item to the shelf and updates its condition.  Outward
loans to museums reserve items by period -- no item sits on two
overlapping loans, or travels while displayed or in conservation
-- and cannot be agreed until the borrower's insurance cover meets
the summed insurance values, frozen at agreement.  Every line is
condition-checked out and back in; a damaged return quarantines
the item as withdrawn and automatically plans a follow-up
assessment treatment.  Overdue is derived from the period, never
stored.  Digitisation only touches catalogued items, checksums are
unique across completed jobs, and publishable means completed with
rights cleared.  Deaccession needs a proposer and a different
approver, and a pending proposal freezes the item against loans,
display, moves and revaluation.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from .billing import get_customer
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import (
    format_money,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int
CATEGORIES = ("document", "photo", "object", "textile", "artwork", "audio")
SENSITIVE_CATEGORIES = ("document", "photo", "textile", "artwork")
CONDITIONS = ("excellent", "good", "fair", "poor", "fragile")
CONDITION_RANK = {name: len(CONDITIONS) - i for i, name in enumerate(CONDITIONS)}
NEEDS_CONSERVATION = ("poor", "fragile")
ENV_CLASSES = ("controlled", "standard", "uncontrolled", "cold_store")
# (temp_min, temp_max in tenths of a degree C, humidity min, max %)
ENV_TARGETS: dict[str, tuple[int, int, int, int]] = {
    "controlled": (160, 210, 40, 55),
    "standard": (100, 240, 30, 65),
    "uncontrolled": (0, 300, 20, 80),
    "cold_store": (20, 80, 30, 50),
}
LOCATION_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
ITEM_STATUSES: dict[str, tuple[str, ...]] = {
    "accessioned": ("catalogued", "in_conservation", "withdrawn"),
    "catalogued": ("on_display", "on_loan", "in_conservation", "withdrawn"),
    "on_display": ("catalogued",),
    "on_loan": ("catalogued", "withdrawn"),
    "in_conservation": ("accessioned", "catalogued", "withdrawn"),
    "withdrawn": ("catalogued", "in_conservation", "deaccessioned"),
    "deaccessioned": (),
}
TREATMENT_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
COST_KINDS = ("labour", "materials", "external")
LOAN_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("agreed", "cancelled"),
    "agreed": ("dispatched", "cancelled"),
    "dispatched": ("returned",),
    "returned": (),
    "cancelled": (),
}
OPEN_LOAN_STATUSES = ("draft", "agreed", "dispatched")
DIGITISATION_FORMATS = ("tiff", "jpeg", "pdf", "wav", "mp4")
IMAGE_FORMATS = ("tiff", "jpeg")
AUDIO_VIDEO_FORMATS = ("wav", "mp4")
RIGHTS_STATUSES = ("cleared", "restricted", "unknown", "orphan")
DIGITISATION_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
DEACCESSION_METHODS = ("transfer", "sale", "destruction", "return_to_donor")
INSURANCE_UPLIFT_PERCENT = 25
FRAGILE_UPLIFT_PERCENT = 50
NEAR_CAPACITY_PERCENT = 90
EXCURSION_WINDOW_DAYS = 30
DUE_WINDOW_DAYS = 14
DISPATCH_EARLY_DAYS = 14
DAMAGE_FOLLOWUP_DAYS = 14
_CHECKSUM_RE = re.compile(r"^[0-9a-fA-F]{32,64}$")


def insurance_value_cents(valuation_cents: int, condition: str = "good") -> int:
    """Valuation plus uplift, rounded up so cover is never short."""
    require_choice(condition, CONDITIONS, "condition")
    uplift = (
        FRAGILE_UPLIFT_PERCENT if condition == "fragile" else INSURANCE_UPLIFT_PERCENT
    )
    return -(-valuation_cents * (100 + uplift) // 100)


def format_tenths_c(tenths: int) -> str:
    sign = "-" if tenths < 0 else ""
    whole, part = divmod(abs(tenths), 10)
    return f"{sign}{whole}.{part}C"


def excursion_reasons(
    location: dict[str, Any], temp_tenths_c: int, humidity_pct: int
) -> list[str]:
    """Why a reading is out of range for this location; empty is fine."""
    reasons: list[str] = []
    if temp_tenths_c < int(location["temp_min_tenths_c"]):
        reasons.append(
            f"temperature {format_tenths_c(temp_tenths_c)} below minimum"
            f" {format_tenths_c(int(location['temp_min_tenths_c']))}"
        )
    if temp_tenths_c > int(location["temp_max_tenths_c"]):
        reasons.append(
            f"temperature {format_tenths_c(temp_tenths_c)} above maximum"
            f" {format_tenths_c(int(location['temp_max_tenths_c']))}"
        )
    if humidity_pct < int(location["humidity_min_pct"]):
        reasons.append(
            f"humidity {humidity_pct}% below minimum"
            f" {location['humidity_min_pct']}%"
        )
    if humidity_pct > int(location["humidity_max_pct"]):
        reasons.append(
            f"humidity {humidity_pct}% above maximum"
            f" {location['humidity_max_pct']}%"
        )
    return reasons


def _get(store: Store, table: str, ref: Ref, what: str) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {what}: {ref!r}")
    return row


def get_location(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "archives_locations", ref, "archive location")


def get_item(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "archives_items", ref, "archive item")


def get_treatment(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "archives_treatments", ref, "conservation treatment")


def get_loan(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "archives_loans", ref, "archive loan")


def get_digitisation(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "archives_digitisation_jobs", ref, "digitisation job")


def get_deaccession(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "archives_deaccessions", ref, "deaccession proposal")


def _occupancy(store: Store, location_id: int) -> int:
    row = store.one(
        "SELECT COUNT(*) AS n FROM archives_items"
        " WHERE location_id = ? AND status <> 'deaccessioned'",
        (location_id,),
    )
    return int(row["n"]) if row else 0


def _pending_deaccession(store: Store, item_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM archives_deaccessions"
        " WHERE item_id = ? AND status = 'proposed'",
        (item_id,),
    )


def _active_treatment(store: Store, item_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM archives_treatments WHERE item_id = ?"
        " AND status IN ('planned', 'in_progress') ORDER BY id",
        (item_id,),
    )


def _check_placeable(
    store: Store, location: dict[str, Any], category: str, condition: str
) -> None:
    """Capacity, retirement and environment gates for shelving an item."""
    if location["status"] != "active":
        raise ConflictError(f"location {location['code']} is retired")
    if location["env_class"] == "uncontrolled" and (
        category in SENSITIVE_CATEGORIES or condition == "fragile"
    ):
        raise ConflictError(
            f"{category} material in {condition} condition cannot go"
            f" into uncontrolled store {location['code']}"
        )
    occupied = _occupancy(store, int(location["id"]))
    if occupied >= int(location["capacity_items"]):
        raise ConflictError(
            f"location {location['code']} is full"
            f" ({occupied}/{location['capacity_items']} items)"
        )


def _location_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    occupied = _occupancy(store, int(row["id"]))
    capacity = int(row["capacity_items"])
    percent = round(100.0 * occupied / capacity, 1) if capacity else 0.0
    latest = store.one(
        "SELECT * FROM archives_readings WHERE location_id = ?"
        " ORDER BY taken_on DESC, id DESC",
        (row["id"],),
    )
    window_start = (on - timedelta(days=EXCURSION_WINDOW_DAYS)).isoformat()
    excursions = 0
    for reading in store.all(
        "SELECT * FROM archives_readings WHERE location_id = ?"
        " AND taken_on >= ? AND taken_on <= ?",
        (row["id"], window_start, on.isoformat()),
    ):
        if excursion_reasons(
            row, int(reading["temp_tenths_c"]), int(reading["humidity_pct"])
        ):
            excursions += 1
    station = None
    if row["station_id"] is not None:
        station = get_station(store, int(row["station_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "building": row["building"],
        "room": row["room"],
        "station": station,
        "env_class": row["env_class"],
        "capacity_items": capacity,
        "occupancy": occupied,
        "free_spaces": capacity - occupied,
        "occupancy_percent": percent,
        "near_capacity": percent >= NEAR_CAPACITY_PERCENT,
        "temp_min": format_tenths_c(int(row["temp_min_tenths_c"])),
        "temp_max": format_tenths_c(int(row["temp_max_tenths_c"])),
        "temp_min_tenths_c": row["temp_min_tenths_c"],
        "temp_max_tenths_c": row["temp_max_tenths_c"],
        "humidity_min_pct": row["humidity_min_pct"],
        "humidity_max_pct": row["humidity_max_pct"],
        "status": row["status"],
        "latest_reading_on": latest["taken_on"] if latest else None,
        "latest_excursion": (
            bool(
                excursion_reasons(
                    row, int(latest["temp_tenths_c"]), int(latest["humidity_pct"])
                )
            )
            if latest
            else None
        ),
        "excursions_30d": excursions,
    }


def add_location(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    building: str,
    room: str = "",
    station_ref: Ref | None = None,
    env_class: str = "standard",
    capacity_items: int,
    temp_min_tenths_c: int | None = None,
    temp_max_tenths_c: int | None = None,
    humidity_min_pct: int | None = None,
    humidity_max_pct: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="location code")
    name = require_text(name, what="location name", max_len=120)
    building = require_text(building, what="building", max_len=120)
    require_choice(env_class, ENV_CLASSES, "env_class")
    capacity_items = require_int_range(
        capacity_items, what="capacity_items", low=1, high=100_000
    )
    defaults = ENV_TARGETS[env_class]
    temp_min = defaults[0] if temp_min_tenths_c is None else temp_min_tenths_c
    temp_max = defaults[1] if temp_max_tenths_c is None else temp_max_tenths_c
    hum_min = defaults[2] if humidity_min_pct is None else humidity_min_pct
    hum_max = defaults[3] if humidity_max_pct is None else humidity_max_pct
    temp_min = require_int_range(temp_min, what="temp_min_tenths_c", low=-200, high=600)
    temp_max = require_int_range(temp_max, what="temp_max_tenths_c", low=-200, high=600)
    hum_min = require_int_range(hum_min, what="humidity_min_pct", low=0, high=100)
    hum_max = require_int_range(hum_max, what="humidity_max_pct", low=0, high=100)
    if temp_min > temp_max:
        raise ValidationError("temperature minimum is above the maximum")
    if hum_min > hum_max:
        raise ValidationError("humidity minimum is above the maximum")
    on = on or date.today()
    with store.write():
        station_id = (
            int(get_station(store, station_ref)["id"])
            if station_ref is not None
            else None
        )
        if store.one("SELECT id FROM archives_locations WHERE code = ?", (code,)):
            raise ConflictError(f"archive location {code} already exists")
        location_id = store.execute(
            "INSERT INTO archives_locations (code, name, building, room,"
            " station_id, env_class, capacity_items, temp_min_tenths_c,"
            " temp_max_tenths_c, humidity_min_pct, humidity_max_pct,"
            " status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                name,
                building,
                room.strip()[:80],
                station_id,
                env_class,
                capacity_items,
                temp_min,
                temp_max,
                hum_min,
                hum_max,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "archives.location.add",
            "archives_locations",
            location_id,
            {"code": code, "env_class": env_class},
        )
        return _location_view(store, get_location(store, location_id), on)


def set_location_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="status reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_location(store, ref)
        check_transition(
            "archive location", str(row["status"]), status, LOCATION_STATUSES
        )
        if status == "retired":
            occupied = _occupancy(store, int(row["id"]))
            if occupied:
                raise ConflictError(
                    f"{row['code']} still holds {occupied} items;"
                    " move or deaccession them before retiring it"
                )
        store.execute(
            "UPDATE archives_locations SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "archives.location.status",
            "archives_locations",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _location_view(store, get_location(store, int(row["id"])), on)


def list_locations(
    store: Store,
    *,
    status: str | None = None,
    env_class: str | None = None,
    station_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    for value, column, choices in (
        (status, "status", tuple(LOCATION_STATUSES)),
        (env_class, "env_class", ENV_CLASSES),
    ):
        if value is not None:
            require_choice(value, choices, column)
            clauses.append(f"{column} = ?")
            params.append(value)
    if station_ref is not None:
        clauses.append("station_id = ?")
        params.append(int(get_station(store, station_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM archives_locations{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_location_view(store, row, on) for row in rows]


def _reading_view(
    store: Store, row: dict[str, Any], location: dict[str, Any]
) -> dict[str, Any]:
    reasons = excursion_reasons(
        location, int(row["temp_tenths_c"]), int(row["humidity_pct"])
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "location": location["code"],
        "taken_on": row["taken_on"],
        "temperature": format_tenths_c(int(row["temp_tenths_c"])),
        "temp_tenths_c": row["temp_tenths_c"],
        "humidity_pct": row["humidity_pct"],
        "excursion": bool(reasons),
        "excursion_reasons": reasons,
        "notes": row["notes"],
    }


def record_reading(
    store: Store,
    actor: str | None,
    location_ref: Ref,
    *,
    taken_on: date,
    temp_tenths_c: int,
    humidity_pct: int,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    temp_tenths_c = require_int_range(
        temp_tenths_c, what="temp_tenths_c", low=-200, high=600
    )
    humidity_pct = require_int_range(humidity_pct, what="humidity_pct", low=0, high=100)
    on = on or date.today()
    if taken_on > on:
        raise ValidationError("an environmental reading cannot be in the future")
    with store.write():
        location = get_location(store, location_ref)
        if location["status"] != "active":
            raise ConflictError(f"location {location['code']} is retired")
        code = next_code(store, "archives_readings", "AEV")
        reading_id = store.execute(
            "INSERT INTO archives_readings (code, location_id, taken_on,"
            " temp_tenths_c, humidity_pct, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                location["id"],
                taken_on.isoformat(),
                temp_tenths_c,
                humidity_pct,
                notes.strip()[:300],
                now_iso(),
            ),
        )
        reasons = excursion_reasons(location, temp_tenths_c, humidity_pct)
        store.audit(
            actor,
            "archives.reading.add",
            "archives_readings",
            reading_id,
            {"code": code, "location": location["code"], "excursion": bool(reasons)},
        )
        row = {
            "id": reading_id,
            "code": code,
            "location_id": location["id"],
            "taken_on": taken_on.isoformat(),
            "temp_tenths_c": temp_tenths_c,
            "humidity_pct": humidity_pct,
            "notes": notes.strip()[:300],
        }
        return _reading_view(store, row, location)


def list_readings(
    store: Store,
    *,
    location_ref: Ref | None = None,
    excursions_only: bool = False,
    from_on: date | None = None,
    to_on: date | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if location_ref is not None:
        clauses.append("r.location_id = ?")
        params.append(int(get_location(store, location_ref)["id"]))
    if from_on is not None:
        clauses.append("r.taken_on >= ?")
        params.append(from_on.isoformat())
    if to_on is not None:
        clauses.append("r.taken_on <= ?")
        params.append(to_on.isoformat())
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        "SELECT r.*, l.code AS location_code FROM archives_readings r"  # noqa: S608
        f" JOIN archives_locations l ON l.id = r.location_id{where}"
        " ORDER BY r.taken_on, r.id",
        tuple(params),
    )
    views = []
    for row in rows:
        location = get_location(store, int(row["location_id"]))
        view = _reading_view(store, row, location)
        if excursions_only and not view["excursion"]:
            continue
        views.append(view)
    return views


def show_location(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_location(store, ref)
    view = _location_view(store, row, on)
    view["items"] = [
        _item_view(store, item, on)
        for item in store.all(
            "SELECT * FROM archives_items WHERE location_id = ?"
            " AND status <> 'deaccessioned' ORDER BY code",
            (row["id"],),
        )
    ]
    view["recent_readings"] = list_readings(store, location_ref=int(row["id"]), on=on)[
        -10:
    ]
    return view


def _item_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    location = get_location(store, int(row["location_id"]))
    donor_customer = None
    if row["donor_customer_id"] is not None:
        donor_customer = get_customer(store, int(row["donor_customer_id"]))["code"]
    insurance = insurance_value_cents(
        int(row["valuation_cents"]), str(row["condition"])
    )
    treatment = _active_treatment(store, int(row["id"]))
    open_loan = store.one(
        "SELECT l.code AS code FROM archives_loan_lines ll"
        " JOIN archives_loans l ON l.id = ll.loan_id"
        " WHERE ll.item_id = ? AND ll.status IN ('reserved', 'dispatched')"
        " AND l.status IN ('draft', 'agreed', 'dispatched') ORDER BY l.id",
        (row["id"],),
    )
    digitised_jobs = store.one(
        "SELECT COUNT(*) AS n FROM archives_digitisation_jobs"
        " WHERE item_id = ? AND status = 'completed'",
        (row["id"],),
    )
    pending = _pending_deaccession(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "category": row["category"],
        "donor": donor_customer,
        "donor_name": row["donor_name"],
        "provenance": row["provenance"],
        "condition": row["condition"],
        "needs_conservation": row["condition"] in NEEDS_CONSERVATION
        and row["status"] not in ("deaccessioned", "in_conservation"),
        "valuation_cents": row["valuation_cents"],
        "valuation": format_money(int(row["valuation_cents"])),
        "insurance_cents": insurance,
        "insurance": format_money(insurance),
        "location": location["code"],
        "status": row["status"],
        "status_reason": row["status_reason"],
        "acquired_on": row["acquired_on"],
        "digitised": bool(row["digitised"]),
        "digitisation_jobs_completed": int(digitised_jobs["n"])
        if digitised_jobs
        else 0,
        "active_treatment": treatment["code"] if treatment else None,
        "open_loan": open_loan["code"] if open_loan else None,
        "pending_deaccession": pending["code"] if pending else None,
    }


def accession_item(
    store: Store,
    actor: str | None,
    *,
    title: str,
    category: str,
    location_ref: Ref,
    condition: str = "good",
    valuation_cents: int = 0,
    donor_name: str = "",
    donor_customer_ref: Ref | None = None,
    provenance: str = "",
    acquired_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="item title", max_len=160)
    require_choice(category, CATEGORIES, "category")
    require_choice(condition, CONDITIONS, "condition")
    valuation_cents = require_int_range(
        valuation_cents, what="valuation_cents", low=0, high=1_000_000_000
    )
    on = on or date.today()
    acquired_on = acquired_on or on
    if acquired_on > on:
        raise ValidationError("an item cannot be acquired in the future")
    with store.write():
        location = get_location(store, location_ref)
        _check_placeable(store, location, category, condition)
        donor_customer_id = (
            int(get_customer(store, donor_customer_ref)["id"])
            if donor_customer_ref is not None
            else None
        )
        code = next_code(store, "archives_items", "ARC")
        item_id = store.execute(
            "INSERT INTO archives_items (code, title, category,"
            " donor_customer_id, donor_name, provenance, condition,"
            " valuation_cents, location_id, status, status_reason,"
            " acquired_on, digitised, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'accessioned', '', ?, 0, ?)",
            (
                code,
                title,
                category,
                donor_customer_id,
                donor_name.strip()[:120],
                provenance.strip()[:500],
                condition,
                valuation_cents,
                location["id"],
                acquired_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "archives.item.accession",
            "archives_items",
            item_id,
            {"code": code, "category": category, "location": location["code"]},
        )
        return _item_view(store, get_item(store, item_id), on)


def set_item_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Catalogue, display, return to store or withdraw an item.

    Loan, conservation and deaccession states are entered through
    their own workflows, which carry the checks those states need.
    """
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_item(store, ref)
        check_transition("archive item", str(row["status"]), status, ITEM_STATUSES)
        if status in ("on_loan", "in_conservation", "deaccessioned"):
            route = {
                "on_loan": "agree and dispatch a loan",
                "in_conservation": "start a conservation treatment",
                "deaccessioned": "propose and approve a deaccession",
            }[status]
            raise ConflictError(f"{row['code']} cannot be set {status}; {route}")
        if row["status"] in ("on_loan", "in_conservation"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; finish that workflow"
                " before changing its status"
            )
        pending = _pending_deaccession(store, int(row["id"]))
        if pending is not None and status != "withdrawn":
            raise ConflictError(
                f"{row['code']} has deaccession {pending['code']} pending;"
                " decide it before changing its status"
            )
        status_reason = ""
        if status == "catalogued" and row["status"] == "accessioned":
            if not (row["provenance"] or row["donor_name"] or row["donor_customer_id"]):
                raise ConflictError(
                    f"{row['code']} has no donor or provenance on record;"
                    " it cannot be catalogued yet"
                )
        if status == "on_display":
            if row["condition"] in NEEDS_CONSERVATION:
                raise ConflictError(
                    f"{row['code']} is {row['condition']}; it needs"
                    " conservation before it can go on display"
                )
            treatment = _active_treatment(store, int(row["id"]))
            if treatment is not None:
                raise ConflictError(
                    f"{row['code']} has treatment {treatment['code']}"
                    " planned; it cannot go on display"
                )
        if status == "withdrawn":
            status_reason = require_text(reason, what="withdraw reason", max_len=300)
            open_line = store.one(
                "SELECT ll.code FROM archives_loan_lines ll"
                " JOIN archives_loans l ON l.id = ll.loan_id"
                " WHERE ll.item_id = ? AND ll.status = 'reserved'"
                " AND l.status IN ('draft', 'agreed')",
                (row["id"],),
            )
            if open_line is not None:
                raise ConflictError(
                    f"{row['code']} is reserved on loan line"
                    f" {open_line['code']}; remove it from the loan first"
                )
        store.execute(
            "UPDATE archives_items SET status = ?, status_reason = ? WHERE id = ?",
            (status, status_reason, row["id"]),
        )
        store.audit(
            actor,
            "archives.item.status",
            "archives_items",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": status_reason},
        )
        return _item_view(store, get_item(store, int(row["id"])), on)


def move_item(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    location_ref: Ref,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="move reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_item(store, ref)
        if row["status"] in ("on_loan", "in_conservation", "on_display"):
            raise ConflictError(f"{row['code']} is {row['status']}; it cannot be moved")
        if row["status"] == "deaccessioned":
            raise ConflictError(f"{row['code']} is deaccessioned; it has left")
        pending = _pending_deaccession(store, int(row["id"]))
        if pending is not None:
            raise ConflictError(
                f"{row['code']} has deaccession {pending['code']} pending"
            )
        location = get_location(store, location_ref)
        if int(location["id"]) == int(row["location_id"]):
            raise ValidationError(f"{row['code']} is already in {location['code']}")
        _check_placeable(store, location, str(row["category"]), str(row["condition"]))
        store.execute(
            "UPDATE archives_items SET location_id = ? WHERE id = ?",
            (location["id"], row["id"]),
        )
        store.audit(
            actor,
            "archives.item.move",
            "archives_items",
            int(row["id"]),
            {"code": row["code"], "to": location["code"], "reason": reason},
        )
        return _item_view(store, get_item(store, int(row["id"])), on)


def revalue_item(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    valuation_cents: int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    valuation_cents = require_int_range(
        valuation_cents, what="valuation_cents", low=0, high=1_000_000_000
    )
    reason = require_text(reason, what="revaluation reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_item(store, ref)
        if row["status"] in ("on_loan", "deaccessioned"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; its valuation is frozen"
            )
        pending = _pending_deaccession(store, int(row["id"]))
        if pending is not None:
            raise ConflictError(
                f"{row['code']} has deaccession {pending['code']} pending"
            )
        store.execute(
            "UPDATE archives_items SET valuation_cents = ? WHERE id = ?",
            (valuation_cents, row["id"]),
        )
        store.audit(
            actor,
            "archives.item.revalue",
            "archives_items",
            int(row["id"]),
            {
                "code": row["code"],
                "from_cents": row["valuation_cents"],
                "to_cents": valuation_cents,
                "reason": reason,
            },
        )
        return _item_view(store, get_item(store, int(row["id"])), on)


def list_items(
    store: Store,
    *,
    status: str | None = None,
    category: str | None = None,
    condition: str | None = None,
    location_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    for value, column, choices in (
        (status, "status", tuple(ITEM_STATUSES)),
        (category, "category", CATEGORIES),
        (condition, "condition", CONDITIONS),
    ):
        if value is not None:
            require_choice(value, choices, column)
            clauses.append(f"{column} = ?")
            params.append(value)
    if location_ref is not None:
        clauses.append("location_id = ?")
        params.append(int(get_location(store, location_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM archives_items{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_item_view(store, row, on) for row in rows]


def _treatment_cost_cents(store: Store, treatment_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM archives_treatment_costs WHERE treatment_id = ?",
        (treatment_id,),
    )
    return int(row["total"]) if row else 0


def _treatment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    item = get_item(store, int(row["item_id"]))
    conservator = None
    if row["conservator_id"] is not None:
        conservator = get_person(store, int(row["conservator_id"]))["code"]
    spent = _treatment_cost_cents(store, int(row["id"]))
    estimated = int(row["estimated_cents"])
    return {
        "id": row["id"],
        "code": row["code"],
        "item": item["code"],
        "item_title": item["title"],
        "conservator": conservator,
        "title": row["title"],
        "method": row["method"],
        "status": row["status"],
        "planned_on": row["planned_on"],
        "started_on": row["started_on"],
        "completed_on": row["completed_on"],
        "estimated_cents": estimated,
        "estimated": format_money(estimated),
        "spent_cents": spent,
        "spent": format_money(spent),
        "variance_cents": estimated - spent,
        "over_budget": spent > estimated,
        "condition_before": row["condition_before"],
        "condition_after": row["condition_after"],
        "notes": row["notes"],
        "cancel_reason": row["cancel_reason"],
    }


def plan_treatment(
    store: Store,
    actor: str | None,
    item_ref: Ref,
    *,
    conservator_ref: Ref,
    title: str,
    planned_on: date,
    estimated_cents: int = 0,
    method: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="treatment title", max_len=160)
    estimated_cents = require_int_range(
        estimated_cents, what="estimated_cents", low=0, high=100_000_000
    )
    on = on or date.today()
    if planned_on < on:
        raise ValidationError("a treatment cannot be planned in the past")
    with store.write():
        item = get_item(store, item_ref)
        if item["status"] not in ("accessioned", "catalogued", "withdrawn"):
            raise ConflictError(
                f"{item['code']} is {item['status']}; conservation cannot"
                " be planned for it now"
            )
        active = _active_treatment(store, int(item["id"]))
        if active is not None:
            raise ConflictError(
                f"{item['code']} already has treatment {active['code']}"
                f" {active['status']}"
            )
        person = get_person(store, conservator_ref)
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']}, not active;"
                " they cannot conserve"
            )
        code = next_code(store, "archives_treatments", "ACN")
        treatment_id = store.execute(
            "INSERT INTO archives_treatments (code, item_id,"
            " conservator_id, title, method, status, planned_on,"
            " estimated_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'planned', ?, ?, ?)",
            (
                code,
                item["id"],
                person["id"],
                title,
                method.strip()[:200],
                planned_on.isoformat(),
                estimated_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "archives.treatment.plan",
            "archives_treatments",
            treatment_id,
            {"code": code, "item": item["code"], "conservator": person["code"]},
        )
        return _treatment_view(store, get_treatment(store, treatment_id))


def assign_conservator(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    conservator_ref: Ref,
    on: date | None = None,
) -> dict[str, Any]:
    """Name (or change) the conservator on a planned treatment."""
    actor = require_actor(actor)
    with store.write():
        row = get_treatment(store, ref)
        if row["status"] != "planned":
            raise ConflictError(
                f"treatment {row['code']} is {row['status']}; its"
                " conservator is settled"
            )
        person = get_person(store, conservator_ref)
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']}, not active;"
                " they cannot conserve"
            )
        store.execute(
            "UPDATE archives_treatments SET conservator_id = ? WHERE id = ?",
            (person["id"], row["id"]),
        )
        store.audit(
            actor,
            "archives.treatment.assign",
            "archives_treatments",
            int(row["id"]),
            {"code": row["code"], "conservator": person["code"]},
        )
        return _treatment_view(store, get_treatment(store, int(row["id"])))


def start_treatment(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_treatment(store, ref)
        check_transition(
            "conservation treatment",
            str(row["status"]),
            "in_progress",
            TREATMENT_STATUSES,
        )
        if row["conservator_id"] is None:
            raise ConflictError(
                f"treatment {row['code']} has no conservator assigned yet"
            )
        person = get_person(store, int(row["conservator_id"]))
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']}, not active;"
                " reassign the treatment first"
            )
        item = get_item(store, int(row["item_id"]))
        if item["status"] not in ("accessioned", "catalogued", "withdrawn"):
            raise ConflictError(
                f"{item['code']} is {item['status']}; it cannot enter"
                " conservation now"
            )
        store.execute(
            "UPDATE archives_treatments SET status = 'in_progress',"
            " started_on = ?, prior_status = ?, condition_before = ?"
            " WHERE id = ?",
            (on.isoformat(), item["status"], item["condition"], row["id"]),
        )
        store.execute(
            "UPDATE archives_items SET status = 'in_conservation',"
            " status_reason = '' WHERE id = ?",
            (item["id"],),
        )
        store.audit(
            actor,
            "archives.treatment.start",
            "archives_treatments",
            int(row["id"]),
            {"code": row["code"], "item": item["code"]},
        )
        return _treatment_view(store, get_treatment(store, int(row["id"])))


def record_treatment_cost(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    kind: str,
    amount_cents: int,
    reference: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, COST_KINDS, "cost kind")
    amount_cents = require_int_range(
        amount_cents, what="amount_cents", low=1, high=100_000_000
    )
    on = on or date.today()
    with store.write():
        row = get_treatment(store, ref)
        if row["status"] not in ("planned", "in_progress"):
            raise ConflictError(
                f"treatment {row['code']} is {row['status']}; its costs" " are closed"
            )
        code = next_code(store, "archives_treatment_costs", "ACC")
        cost_id = store.execute(
            "INSERT INTO archives_treatment_costs (code, treatment_id,"
            " kind, amount_cents, reference, on_date, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                kind,
                amount_cents,
                reference.strip()[:80],
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "archives.treatment.cost",
            "archives_treatment_costs",
            cost_id,
            {"code": code, "treatment": row["code"], "amount_cents": amount_cents},
        )
        return _treatment_view(store, get_treatment(store, int(row["id"])))


def complete_treatment(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    condition_after: str,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(condition_after, CONDITIONS, "condition_after")
    on = on or date.today()
    with store.write():
        row = get_treatment(store, ref)
        check_transition(
            "conservation treatment",
            str(row["status"]),
            "completed",
            TREATMENT_STATUSES,
        )
        if on.isoformat() < str(row["started_on"]):
            raise ValidationError("a treatment cannot complete before it started")
        before = str(row["condition_before"])
        if CONDITION_RANK[condition_after] < CONDITION_RANK[before]:
            raise ValidationError(
                f"condition after ({condition_after}) is worse than"
                f" before ({before}); record damage through the loan"
                " or withdrawal route instead"
            )
        item = get_item(store, int(row["item_id"]))
        # A withdrawn (quarantined) item that has been treated goes
        # back on the catalogue; an accessioned one stays uncatalogued.
        return_status = (
            "accessioned" if row["prior_status"] == "accessioned" else "catalogued"
        )
        store.execute(
            "UPDATE archives_treatments SET status = 'completed',"
            " completed_on = ?, condition_after = ?, notes = ? WHERE id = ?",
            (on.isoformat(), condition_after, notes.strip()[:500], row["id"]),
        )
        store.execute(
            "UPDATE archives_items SET status = ?, status_reason = '',"
            " condition = ? WHERE id = ?",
            (return_status, condition_after, item["id"]),
        )
        store.audit(
            actor,
            "archives.treatment.complete",
            "archives_treatments",
            int(row["id"]),
            {
                "code": row["code"],
                "item": item["code"],
                "condition_after": condition_after,
                "spent_cents": _treatment_cost_cents(store, int(row["id"])),
            },
        )
        return _treatment_view(store, get_treatment(store, int(row["id"])))


def cancel_treatment(
    store: Store, actor: str | None, ref: Ref, *, reason: str, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_treatment(store, ref)
        check_transition(
            "conservation treatment",
            str(row["status"]),
            "cancelled",
            TREATMENT_STATUSES,
        )
        item = get_item(store, int(row["item_id"]))
        store.execute(
            "UPDATE archives_treatments SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        if row["status"] == "in_progress":
            prior = str(row["prior_status"] or "catalogued")
            store.execute(
                "UPDATE archives_items SET status = ?,"
                " status_reason = CASE WHEN ? = 'withdrawn'"
                " THEN 'returned from cancelled treatment' ELSE '' END"
                " WHERE id = ?",
                (prior, prior, item["id"]),
            )
        store.audit(
            actor,
            "archives.treatment.cancel",
            "archives_treatments",
            int(row["id"]),
            {"code": row["code"], "item": item["code"], "reason": reason},
        )
        return _treatment_view(store, get_treatment(store, int(row["id"])))


def list_treatments(
    store: Store,
    *,
    status: str | None = None,
    item_ref: Ref | None = None,
    conservator_ref: Ref | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, tuple(TREATMENT_STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if item_ref is not None:
        clauses.append("item_id = ?")
        params.append(int(get_item(store, item_ref)["id"]))
    if conservator_ref is not None:
        clauses.append("conservator_id = ?")
        params.append(int(get_person(store, conservator_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM archives_treatments{where}"  # noqa: S608
        " ORDER BY planned_on, code",
        tuple(params),
    )
    return [_treatment_view(store, row) for row in rows]


def show_treatment(store: Store, ref: Ref) -> dict[str, Any]:
    row = get_treatment(store, ref)
    view = _treatment_view(store, row)
    view["costs"] = [
        {
            "code": cost["code"],
            "kind": cost["kind"],
            "amount_cents": cost["amount_cents"],
            "reference": cost["reference"],
            "on": cost["on_date"],
        }
        for cost in store.all(
            "SELECT * FROM archives_treatment_costs WHERE treatment_id = ?"
            " ORDER BY on_date, id",
            (row["id"],),
        )
    ]
    return view


def _loan_lines(store: Store, loan_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT ll.*, i.code AS item_code, i.title AS item_title,"
        " i.condition AS item_condition, i.valuation_cents AS valuation_cents"
        " FROM archives_loan_lines ll"
        " JOIN archives_items i ON i.id = ll.item_id"
        " WHERE ll.loan_id = ? ORDER BY ll.id",
        (loan_id,),
    )


def _line_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": row["code"],
        "item": row["item_code"],
        "item_title": row["item_title"],
        "status": row["status"],
        "insurance_cents": insurance_value_cents(
            int(row["valuation_cents"]), str(row["item_condition"])
        ),
        "condition_out": row["condition_out"],
        "condition_in": row["condition_in"],
        "checked_out_on": row["checked_out_on"],
        "returned_on": row["returned_on"],
        "damaged": bool(row["damaged"]),
        "damage_notes": row["damage_notes"],
    }


def _loan_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    lines = _loan_lines(store, int(row["id"]))
    derived_required = sum(
        insurance_value_cents(int(line["valuation_cents"]), str(line["item_condition"]))
        for line in lines
    )
    required = (
        int(row["required_insurance_cents"])
        if row["required_insurance_cents"] is not None
        else derived_required
    )
    cover = int(row["insurance_cover_cents"])
    unreturned = [line for line in lines if line["status"] == "dispatched"]
    overdue = (
        row["status"] == "dispatched"
        and bool(unreturned)
        and str(row["ends_on"]) < on.isoformat()
    )
    borrower_customer = None
    if row["borrower_customer_id"] is not None:
        borrower_customer = get_customer(store, int(row["borrower_customer_id"]))[
            "code"
        ]
    return {
        "id": row["id"],
        "code": row["code"],
        "borrower_name": row["borrower_name"],
        "borrower": borrower_customer,
        "purpose": row["purpose"],
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "status": row["status"],
        "items": len(lines),
        "unreturned_items": len(unreturned),
        "insurance_cover_cents": cover,
        "insurance_cover": format_money(cover),
        "required_insurance_cents": required,
        "required_insurance": format_money(required),
        "insurance_shortfall_cents": max(0, required - cover),
        "insurance_ok": cover >= required,
        "dispatched_on": row["dispatched_on"],
        "returned_on": row["returned_on"],
        "cancel_reason": row["cancel_reason"],
        "overdue": overdue,
        "days_overdue": (
            (on - date.fromisoformat(str(row["ends_on"]))).days if overdue else 0
        ),
        "lines": [_line_view(line) for line in lines],
    }


def _overlap(
    store: Store, item_id: int, starts_on: str, ends_on: str, exclude_loan_id: int
) -> dict[str, Any] | None:
    """Another open loan reserving this item over an overlapping period."""
    return store.one(
        "SELECT l.code AS code FROM archives_loan_lines ll"
        " JOIN archives_loans l ON l.id = ll.loan_id"
        " WHERE ll.item_id = ? AND l.id <> ?"
        " AND l.status IN ('draft', 'agreed', 'dispatched')"
        " AND ll.status IN ('reserved', 'dispatched')"
        " AND l.starts_on <= ? AND ? <= l.ends_on ORDER BY l.id",
        (item_id, exclude_loan_id, ends_on, starts_on),
    )


def _check_loanable(store: Store, item: dict[str, Any], loan: dict[str, Any]) -> None:
    if item["status"] != "catalogued":
        raise ConflictError(
            f"{item['code']} is {item['status']}; only catalogued items" " can be lent"
        )
    if item["condition"] in NEEDS_CONSERVATION:
        raise ConflictError(
            f"{item['code']} is {item['condition']}; it needs conservation"
            " before it can travel"
        )
    treatment = _active_treatment(store, int(item["id"]))
    if treatment is not None:
        raise ConflictError(
            f"{item['code']} has treatment {treatment['code']} planned;"
            " it cannot be lent"
        )
    pending = _pending_deaccession(store, int(item["id"]))
    if pending is not None:
        raise ConflictError(f"{item['code']} has deaccession {pending['code']} pending")
    clash = _overlap(
        store,
        int(item["id"]),
        str(loan["starts_on"]),
        str(loan["ends_on"]),
        int(loan["id"]),
    )
    if clash is not None:
        raise ConflictError(
            f"{item['code']} is already reserved on loan {clash['code']}"
            " over an overlapping period"
        )


def create_loan(
    store: Store,
    actor: str | None,
    *,
    borrower_name: str,
    starts_on: date,
    ends_on: date,
    insurance_cover_cents: int = 0,
    borrower_customer_ref: Ref | None = None,
    purpose: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    borrower_name = require_text(borrower_name, what="borrower name", max_len=120)
    insurance_cover_cents = require_int_range(
        insurance_cover_cents, what="insurance_cover_cents", low=0, high=10_000_000_000
    )
    on = on or date.today()
    if ends_on < starts_on:
        raise ValidationError("a loan cannot end before it starts")
    if starts_on < on:
        raise ValidationError("a loan cannot be created for a past period")
    with store.write():
        borrower_customer_id = (
            int(get_customer(store, borrower_customer_ref)["id"])
            if borrower_customer_ref is not None
            else None
        )
        code = next_code(store, "archives_loans", "ARL")
        loan_id = store.execute(
            "INSERT INTO archives_loans (code, borrower_name,"
            " borrower_customer_id, purpose, starts_on, ends_on,"
            " insurance_cover_cents, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', ?)",
            (
                code,
                borrower_name,
                borrower_customer_id,
                purpose.strip()[:300],
                starts_on.isoformat(),
                ends_on.isoformat(),
                insurance_cover_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "archives.loan.create",
            "archives_loans",
            loan_id,
            {"code": code, "borrower": borrower_name},
        )
        return _loan_view(store, get_loan(store, loan_id), on)


def _draft_loan(store: Store, ref: Ref, what: str) -> dict[str, Any]:
    row = get_loan(store, ref)
    if row["status"] != "draft":
        raise ConflictError(f"{row['code']} is {row['status']}; {what} is closed")
    return row


def add_loan_line(
    store: Store,
    actor: str | None,
    loan_ref: Ref,
    *,
    item_ref: Ref,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        loan = _draft_loan(store, loan_ref, "adding items")
        item = get_item(store, item_ref)
        if store.one(
            "SELECT id FROM archives_loan_lines WHERE loan_id = ? AND item_id = ?",
            (loan["id"], item["id"]),
        ):
            raise ConflictError(f"{item['code']} is already on {loan['code']}")
        _check_loanable(store, item, loan)
        code = next_code(store, "archives_loan_lines", "ALN")
        line_id = store.execute(
            "INSERT INTO archives_loan_lines (code, loan_id, item_id,"
            " status, created_at) VALUES (?, ?, ?, 'reserved', ?)",
            (code, loan["id"], item["id"], now_iso()),
        )
        store.audit(
            actor,
            "archives.loan.line_add",
            "archives_loan_lines",
            line_id,
            {"code": code, "loan": loan["code"], "item": item["code"]},
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def remove_loan_line(
    store: Store,
    actor: str | None,
    loan_ref: Ref,
    *,
    item_ref: Ref,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        loan = _draft_loan(store, loan_ref, "removing items")
        item = get_item(store, item_ref)
        line = store.one(
            "SELECT * FROM archives_loan_lines WHERE loan_id = ? AND item_id = ?",
            (loan["id"], item["id"]),
        )
        if line is None:
            raise NotFoundError(f"{item['code']} is not on loan {loan['code']}")
        store.execute("DELETE FROM archives_loan_lines WHERE id = ?", (line["id"],))
        store.audit(
            actor,
            "archives.loan.line_remove",
            "archives_loan_lines",
            int(line["id"]),
            {"loan": loan["code"], "item": item["code"]},
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def set_loan_cover(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    insurance_cover_cents: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    insurance_cover_cents = require_int_range(
        insurance_cover_cents, what="insurance_cover_cents", low=0, high=10_000_000_000
    )
    on = on or date.today()
    with store.write():
        loan = _draft_loan(store, ref, "changing insurance cover")
        store.execute(
            "UPDATE archives_loans SET insurance_cover_cents = ? WHERE id = ?",
            (insurance_cover_cents, loan["id"]),
        )
        store.audit(
            actor,
            "archives.loan.cover",
            "archives_loans",
            int(loan["id"]),
            {"code": loan["code"], "cover_cents": insurance_cover_cents},
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def agree_loan(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        loan = get_loan(store, ref)
        check_transition("archive loan", str(loan["status"]), "agreed", LOAN_STATUSES)
        lines = _loan_lines(store, int(loan["id"]))
        if not lines:
            raise ConflictError(f"{loan['code']} has no items; nothing to agree")
        if str(loan["ends_on"]) < on.isoformat():
            raise ConflictError(f"{loan['code']}'s period has already ended")
        for line in lines:
            _check_loanable(store, get_item(store, int(line["item_id"])), loan)
        required = sum(
            insurance_value_cents(
                int(line["valuation_cents"]), str(line["item_condition"])
            )
            for line in lines
        )
        cover = int(loan["insurance_cover_cents"])
        if cover < required:
            raise ConflictError(
                f"insurance cover {format_money(cover)} is below the"
                f" {format_money(required)} the items require"
            )
        store.execute(
            "UPDATE archives_loans SET status = 'agreed',"
            " required_insurance_cents = ? WHERE id = ?",
            (required, loan["id"]),
        )
        store.audit(
            actor,
            "archives.loan.agree",
            "archives_loans",
            int(loan["id"]),
            {"code": loan["code"], "required_insurance_cents": required},
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def _line_for(
    store: Store, loan: dict[str, Any], item_ref: Ref
) -> tuple[dict[str, Any], dict[str, Any]]:
    item = get_item(store, item_ref)
    line = store.one(
        "SELECT * FROM archives_loan_lines WHERE loan_id = ? AND item_id = ?",
        (loan["id"], item["id"]),
    )
    if line is None:
        raise NotFoundError(f"{item['code']} is not on loan {loan['code']}")
    return line, item


def check_out_line(
    store: Store,
    actor: str | None,
    loan_ref: Ref,
    *,
    item_ref: Ref,
    condition_out: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(condition_out, CONDITIONS, "condition_out")
    on = on or date.today()
    with store.write():
        loan = get_loan(store, loan_ref)
        if loan["status"] != "agreed":
            raise ConflictError(
                f"{loan['code']} is {loan['status']}; condition checks"
                " happen on an agreed loan"
            )
        line, item = _line_for(store, loan, item_ref)
        if line["condition_out"] is not None:
            raise ConflictError(f"{item['code']} is already checked out")
        if condition_out in NEEDS_CONSERVATION:
            raise ConflictError(
                f"{item['code']} checks out as {condition_out}; it is not"
                " fit to travel"
            )
        store.execute(
            "UPDATE archives_loan_lines SET condition_out = ?,"
            " checked_out_on = ? WHERE id = ?",
            (condition_out, on.isoformat(), line["id"]),
        )
        if condition_out != item["condition"]:
            store.execute(
                "UPDATE archives_items SET condition = ? WHERE id = ?",
                (condition_out, item["id"]),
            )
        store.audit(
            actor,
            "archives.loan.check_out",
            "archives_loan_lines",
            int(line["id"]),
            {"loan": loan["code"], "item": item["code"], "condition": condition_out},
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def dispatch_loan(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        loan = get_loan(store, ref)
        check_transition(
            "archive loan", str(loan["status"]), "dispatched", LOAN_STATUSES
        )
        earliest = date.fromisoformat(str(loan["starts_on"])) - timedelta(
            days=DISPATCH_EARLY_DAYS
        )
        if on < earliest:
            raise ConflictError(
                f"{loan['code']} starts {loan['starts_on']}; dispatch is"
                f" at most {DISPATCH_EARLY_DAYS} days early"
            )
        if on.isoformat() > str(loan["ends_on"]):
            raise ConflictError(f"{loan['code']}'s period has already ended")
        lines = _loan_lines(store, int(loan["id"]))
        unchecked = [line["item_code"] for line in lines if not line["condition_out"]]
        if unchecked:
            raise ConflictError("no condition check out for " + ", ".join(unchecked))
        for line in lines:
            item = get_item(store, int(line["item_id"]))
            if item["status"] != "catalogued":
                raise ConflictError(
                    f"{item['code']} is {item['status']}; it cannot travel"
                )
        for line in lines:
            store.execute(
                "UPDATE archives_loan_lines SET status = 'dispatched'" " WHERE id = ?",
                (line["id"],),
            )
            store.execute(
                "UPDATE archives_items SET status = 'on_loan',"
                " status_reason = '' WHERE id = ?",
                (line["item_id"],),
            )
        store.execute(
            "UPDATE archives_loans SET status = 'dispatched',"
            " dispatched_on = ? WHERE id = ?",
            (on.isoformat(), loan["id"]),
        )
        store.audit(
            actor,
            "archives.loan.dispatch",
            "archives_loans",
            int(loan["id"]),
            {"code": loan["code"], "items": len(lines)},
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def extend_loan(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    new_ends_on: date,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="extension reason", max_len=300)
    on = on or date.today()
    with store.write():
        loan = get_loan(store, ref)
        if loan["status"] not in ("agreed", "dispatched"):
            raise ConflictError(
                f"{loan['code']} is {loan['status']}; it cannot be extended"
            )
        if new_ends_on.isoformat() <= str(loan["ends_on"]):
            raise ValidationError(
                f"{loan['code']} already ends {loan['ends_on']}; an"
                " extension must end later"
            )
        for line in _loan_lines(store, int(loan["id"])):
            if line["status"] == "returned":
                continue
            clash = _overlap(
                store,
                int(line["item_id"]),
                str(loan["starts_on"]),
                new_ends_on.isoformat(),
                int(loan["id"]),
            )
            if clash is not None:
                raise ConflictError(
                    f"extending would clash with loan {clash['code']}"
                    f" reserving {line['item_code']}"
                )
        store.execute(
            "UPDATE archives_loans SET ends_on = ? WHERE id = ?",
            (new_ends_on.isoformat(), loan["id"]),
        )
        store.audit(
            actor,
            "archives.loan.extend",
            "archives_loans",
            int(loan["id"]),
            {"code": loan["code"], "to": new_ends_on.isoformat(), "reason": reason},
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def return_line(
    store: Store,
    actor: str | None,
    loan_ref: Ref,
    *,
    item_ref: Ref,
    condition_in: str,
    damaged: bool = False,
    damage_notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(condition_in, CONDITIONS, "condition_in")
    on = on or date.today()
    if damaged:
        damage_notes = require_text(damage_notes, what="damage notes", max_len=500)
    with store.write():
        loan = get_loan(store, loan_ref)
        if loan["status"] != "dispatched":
            raise ConflictError(
                f"{loan['code']} is {loan['status']}; nothing is out on it"
            )
        if on.isoformat() < str(loan["dispatched_on"]):
            raise ValidationError("an item cannot return before it was dispatched")
        line, item = _line_for(store, loan, item_ref)
        if line["status"] != "dispatched":
            raise ConflictError(f"{item['code']} is not out on {loan['code']}")
        worse = (
            CONDITION_RANK[condition_in] < CONDITION_RANK[str(line["condition_out"])]
        )
        if damaged and not worse:
            raise ValidationError(
                "damage is flagged but the condition in is no worse than"
                " the condition out"
            )
        if worse and not damaged:
            raise ValidationError(
                f"{item['code']} came back worse ({line['condition_out']}"
                f" to {condition_in}); flag the damage"
            )
        store.execute(
            "UPDATE archives_loan_lines SET status = 'returned',"
            " condition_in = ?, returned_on = ?, damaged = ?,"
            " damage_notes = ? WHERE id = ?",
            (
                condition_in,
                on.isoformat(),
                1 if damaged else 0,
                damage_notes.strip()[:500] if damaged else "",
                line["id"],
            ),
        )
        followup_code = None
        if damaged:
            store.execute(
                "UPDATE archives_items SET status = 'withdrawn',"
                " status_reason = ?, condition = ? WHERE id = ?",
                (
                    f"damaged on loan {loan['code']}: {damage_notes}",
                    condition_in,
                    item["id"],
                ),
            )
            followup_code = next_code(store, "archives_treatments", "ACN")
            treatment_id = store.execute(
                "INSERT INTO archives_treatments (code, item_id,"
                " conservator_id, title, method, status, planned_on,"
                " estimated_cents, created_at)"
                " VALUES (?, ?, NULL, ?, 'condition assessment',"
                " 'planned', ?, 0, ?)",
                (
                    followup_code,
                    item["id"],
                    f"Assess loan damage to {item['code']}",
                    (on + timedelta(days=DAMAGE_FOLLOWUP_DAYS)).isoformat(),
                    now_iso(),
                ),
            )
            store.audit(
                actor,
                "archives.treatment.plan",
                "archives_treatments",
                treatment_id,
                {"code": followup_code, "item": item["code"], "loan": loan["code"]},
            )
        else:
            store.execute(
                "UPDATE archives_items SET status = 'catalogued',"
                " status_reason = '', condition = ? WHERE id = ?",
                (condition_in, item["id"]),
            )
        remaining = store.one(
            "SELECT COUNT(*) AS n FROM archives_loan_lines"
            " WHERE loan_id = ? AND status = 'dispatched'",
            (loan["id"],),
        )
        if remaining is not None and int(remaining["n"]) == 0:
            store.execute(
                "UPDATE archives_loans SET status = 'returned',"
                " returned_on = ? WHERE id = ?",
                (on.isoformat(), loan["id"]),
            )
        store.audit(
            actor,
            "archives.loan.return",
            "archives_loan_lines",
            int(line["id"]),
            {
                "loan": loan["code"],
                "item": item["code"],
                "damaged": damaged,
                "followup_treatment": followup_code,
            },
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def cancel_loan(
    store: Store, actor: str | None, ref: Ref, *, reason: str, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        loan = get_loan(store, ref)
        check_transition(
            "archive loan", str(loan["status"]), "cancelled", LOAN_STATUSES
        )
        checked = [
            line["item_code"]
            for line in _loan_lines(store, int(loan["id"]))
            if line["condition_out"]
        ]
        if checked:
            raise ConflictError(
                "already checked out: "
                + ", ".join(checked)
                + "; dispatch the loan instead of cancelling it"
            )
        store.execute(
            "UPDATE archives_loans SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, loan["id"]),
        )
        store.audit(
            actor,
            "archives.loan.cancel",
            "archives_loans",
            int(loan["id"]),
            {"code": loan["code"], "reason": reason},
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def list_loans(
    store: Store,
    *,
    status: str | None = None,
    borrower_customer_ref: Ref | None = None,
    overdue_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, tuple(LOAN_STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if borrower_customer_ref is not None:
        clauses.append("borrower_customer_id = ?")
        params.append(int(get_customer(store, borrower_customer_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM archives_loans{where} ORDER BY starts_on, code",  # noqa: S608
        tuple(params),
    )
    views = [_loan_view(store, row, on) for row in rows]
    return [view for view in views if view["overdue"]] if overdue_only else views


def show_loan(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return _loan_view(store, get_loan(store, ref), on)


def _digitisation_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    item = get_item(store, int(row["item_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "item": item["code"],
        "item_title": item["title"],
        "file_format": row["file_format"],
        "resolution_dpi": row["resolution_dpi"],
        "checksum": row["checksum"],
        "rights_status": row["rights_status"],
        "status": row["status"],
        "planned_on": row["planned_on"],
        "started_on": row["started_on"],
        "completed_on": row["completed_on"],
        "publishable": row["status"] == "completed"
        and row["rights_status"] == "cleared",
        "cancel_reason": row["cancel_reason"],
    }


def plan_digitisation(
    store: Store,
    actor: str | None,
    item_ref: Ref,
    *,
    file_format: str,
    planned_on: date,
    resolution_dpi: int | None = None,
    rights_status: str = "unknown",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(file_format, DIGITISATION_FORMATS, "file_format")
    require_choice(rights_status, RIGHTS_STATUSES, "rights_status")
    if file_format in IMAGE_FORMATS and resolution_dpi is None:
        raise ValidationError(f"a {file_format} job names its resolution_dpi")
    if file_format in AUDIO_VIDEO_FORMATS and resolution_dpi is not None:
        raise ValidationError(f"a {file_format} job has no resolution_dpi")
    if resolution_dpi is not None:
        resolution_dpi = require_int_range(
            resolution_dpi, what="resolution_dpi", low=72, high=2400
        )
    on = on or date.today()
    if planned_on < on:
        raise ValidationError("digitisation cannot be planned in the past")
    with store.write():
        item = get_item(store, item_ref)
        if item["status"] != "catalogued":
            raise ConflictError(
                f"{item['code']} is {item['status']}; only catalogued"
                " items are digitised"
            )
        active = store.one(
            "SELECT code FROM archives_digitisation_jobs WHERE item_id = ?"
            " AND file_format = ? AND status IN ('planned', 'in_progress')",
            (item["id"], file_format),
        )
        if active is not None:
            raise ConflictError(
                f"{item['code']} already has {file_format} job"
                f" {active['code']} open"
            )
        code = next_code(store, "archives_digitisation_jobs", "ADG")
        job_id = store.execute(
            "INSERT INTO archives_digitisation_jobs (code, item_id,"
            " file_format, resolution_dpi, rights_status, status,"
            " planned_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'planned', ?, ?)",
            (
                code,
                item["id"],
                file_format,
                resolution_dpi,
                rights_status,
                planned_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "archives.digitisation.plan",
            "archives_digitisation_jobs",
            job_id,
            {"code": code, "item": item["code"], "format": file_format},
        )
        return _digitisation_view(store, get_digitisation(store, job_id))


def start_digitisation(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_digitisation(store, ref)
        check_transition(
            "digitisation job", str(row["status"]), "in_progress", DIGITISATION_STATUSES
        )
        item = get_item(store, int(row["item_id"]))
        if item["status"] != "catalogued":
            raise ConflictError(
                f"{item['code']} is {item['status']}; only catalogued"
                " items are digitised"
            )
        store.execute(
            "UPDATE archives_digitisation_jobs SET status = 'in_progress',"
            " started_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "archives.digitisation.start",
            "archives_digitisation_jobs",
            int(row["id"]),
            {"code": row["code"], "item": item["code"]},
        )
        return _digitisation_view(store, get_digitisation(store, int(row["id"])))


def complete_digitisation(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    checksum: str,
    rights_status: str | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    checksum = checksum.strip().lower()
    if not _CHECKSUM_RE.match(checksum):
        raise ValidationError("checksum must be 32-64 hexadecimal characters")
    if rights_status is not None:
        require_choice(rights_status, RIGHTS_STATUSES, "rights_status")
    on = on or date.today()
    with store.write():
        row = get_digitisation(store, ref)
        check_transition(
            "digitisation job", str(row["status"]), "completed", DIGITISATION_STATUSES
        )
        if on.isoformat() < str(row["started_on"]):
            raise ValidationError("a job cannot complete before it started")
        duplicate = store.one(
            "SELECT code FROM archives_digitisation_jobs"
            " WHERE checksum = ? AND status = 'completed' AND id <> ?",
            (checksum, row["id"]),
        )
        if duplicate is not None:
            raise ConflictError(
                f"checksum already recorded on job {duplicate['code']};"
                " the same file cannot be digitised twice"
            )
        item = get_item(store, int(row["item_id"]))
        store.execute(
            "UPDATE archives_digitisation_jobs SET status = 'completed',"
            " completed_on = ?, checksum = ?, rights_status = ?"
            " WHERE id = ?",
            (
                on.isoformat(),
                checksum,
                rights_status or row["rights_status"],
                row["id"],
            ),
        )
        store.execute(
            "UPDATE archives_items SET digitised = 1 WHERE id = ?", (item["id"],)
        )
        store.audit(
            actor,
            "archives.digitisation.complete",
            "archives_digitisation_jobs",
            int(row["id"]),
            {"code": row["code"], "item": item["code"]},
        )
        return _digitisation_view(store, get_digitisation(store, int(row["id"])))


def cancel_digitisation(
    store: Store, actor: str | None, ref: Ref, *, reason: str, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    with store.write():
        row = get_digitisation(store, ref)
        check_transition(
            "digitisation job", str(row["status"]), "cancelled", DIGITISATION_STATUSES
        )
        store.execute(
            "UPDATE archives_digitisation_jobs SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "archives.digitisation.cancel",
            "archives_digitisation_jobs",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _digitisation_view(store, get_digitisation(store, int(row["id"])))


def list_digitisation(
    store: Store, *, status: str | None = None, item_ref: Ref | None = None
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, tuple(DIGITISATION_STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if item_ref is not None:
        clauses.append("item_id = ?")
        params.append(int(get_item(store, item_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM archives_digitisation_jobs{where}"  # noqa: S608
        " ORDER BY planned_on, code",
        tuple(params),
    )
    return [_digitisation_view(store, row) for row in rows]


def _deaccession_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    item = get_item(store, int(row["item_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "item": item["code"],
        "item_title": item["title"],
        "item_status": item["status"],
        "proposer": row["proposer"],
        "reason": row["reason"],
        "method": row["method"],
        "status": row["status"],
        "proposed_on": row["proposed_on"],
        "approver": row["approver"],
        "decision_reason": row["decision_reason"],
        "decided_on": row["decided_on"],
    }


def _check_deaccessionable(store: Store, item: dict[str, Any]) -> None:
    if item["status"] not in ("accessioned", "catalogued", "withdrawn"):
        raise ConflictError(
            f"{item['code']} is {item['status']}; it cannot be"
            " deaccessioned from there"
        )
    open_line = store.one(
        "SELECT l.code AS code FROM archives_loan_lines ll"
        " JOIN archives_loans l ON l.id = ll.loan_id"
        " WHERE ll.item_id = ? AND ll.status IN ('reserved', 'dispatched')"
        " AND l.status IN ('draft', 'agreed', 'dispatched')",
        (item["id"],),
    )
    if open_line is not None:
        raise ConflictError(
            f"{item['code']} is on loan {open_line['code']}; settle the"
            " loan before deaccessioning it"
        )
    treatment = _active_treatment(store, int(item["id"]))
    if treatment is not None:
        raise ConflictError(f"{item['code']} has treatment {treatment['code']} open")


def propose_deaccession(
    store: Store,
    actor: str | None,
    item_ref: Ref,
    *,
    reason: str,
    method: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="deaccession reason", max_len=500)
    require_choice(method, DEACCESSION_METHODS, "method")
    on = on or date.today()
    with store.write():
        item = get_item(store, item_ref)
        _check_deaccessionable(store, item)
        pending = _pending_deaccession(store, int(item["id"]))
        if pending is not None:
            raise ConflictError(
                f"{item['code']} already has deaccession" f" {pending['code']} pending"
            )
        code = next_code(store, "archives_deaccessions", "ADE")
        proposal_id = store.execute(
            "INSERT INTO archives_deaccessions (code, item_id, proposer,"
            " reason, method, status, proposed_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'proposed', ?, ?)",
            (code, item["id"], actor, reason, method, on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "archives.deaccession.propose",
            "archives_deaccessions",
            proposal_id,
            {"code": code, "item": item["code"], "method": method},
        )
        return _deaccession_view(store, get_deaccession(store, proposal_id))


def _decide_deaccession(
    store: Store,
    actor: str | None,
    ref: Ref,
    decision: str,
    reason: str,
    on: date | None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if decision == "rejected":
        reason = require_text(reason, what="rejection reason", max_len=500)
    with store.write():
        row = get_deaccession(store, ref)
        if row["status"] != "proposed":
            raise ConflictError(f"deaccession {row['code']} is already {row['status']}")
        if actor.strip().lower() == str(row["proposer"]).strip().lower():
            raise ConflictError(
                "the proposer cannot decide their own deaccession;"
                " a second person must approve or reject it"
            )
        if on.isoformat() < str(row["proposed_on"]):
            raise ValidationError("a proposal cannot be decided before it is made")
        item = get_item(store, int(row["item_id"]))
        if decision == "approved":
            _check_deaccessionable(store, item)
        store.execute(
            "UPDATE archives_deaccessions SET status = ?, approver = ?,"
            " decision_reason = ?, decided_on = ? WHERE id = ?",
            (decision, actor, reason.strip()[:500], on.isoformat(), row["id"]),
        )
        if decision == "approved":
            store.execute(
                "UPDATE archives_items SET status = 'deaccessioned',"
                " status_reason = ? WHERE id = ?",
                (f"{row['method']}: {row['reason']}"[:500], item["id"]),
            )
        store.audit(
            actor,
            f"archives.deaccession.{decision}",
            "archives_deaccessions",
            int(row["id"]),
            {"code": row["code"], "item": item["code"], "proposer": row["proposer"]},
        )
        return _deaccession_view(store, get_deaccession(store, int(row["id"])))


def approve_deaccession(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    return _decide_deaccession(store, actor, ref, "approved", reason, on)


def reject_deaccession(
    store: Store, actor: str | None, ref: Ref, *, reason: str, on: date | None = None
) -> dict[str, Any]:
    return _decide_deaccession(store, actor, ref, "rejected", reason, on)


def list_deaccessions(
    store: Store, *, status: str | None = None, item_ref: Ref | None = None
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, ("proposed", "approved", "rejected"), "status")
        clauses.append("status = ?")
        params.append(status)
    if item_ref is not None:
        clauses.append("item_id = ?")
        params.append(int(get_item(store, item_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM archives_deaccessions{where}"  # noqa: S608
        " ORDER BY proposed_on, code",
        tuple(params),
    )
    return [_deaccession_view(store, row) for row in rows]


def show_item(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_item(store, ref)
    view = _item_view(store, row, on)
    view["treatments"] = list_treatments(store, item_ref=int(row["id"]))
    view["digitisation"] = list_digitisation(store, item_ref=int(row["id"]))
    view["deaccessions"] = list_deaccessions(store, item_ref=int(row["id"]))
    view["loans"] = [
        {
            "loan": line["loan_code"],
            "borrower_name": line["borrower_name"],
            "loan_status": line["loan_status"],
            "line_status": line["status"],
            "starts_on": line["starts_on"],
            "ends_on": line["ends_on"],
            "damaged": bool(line["damaged"]),
        }
        for line in store.all(
            "SELECT ll.*, l.code AS loan_code, l.borrower_name,"
            " l.status AS loan_status, l.starts_on, l.ends_on"
            " FROM archives_loan_lines ll"
            " JOIN archives_loans l ON l.id = ll.loan_id"
            " WHERE ll.item_id = ? ORDER BY l.starts_on, ll.id",
            (row["id"],),
        )
    ]
    return view


def _recent_excursions(store: Store, on: date, days: int) -> list[dict[str, Any]]:
    return [
        reading
        for reading in list_readings(
            store,
            excursions_only=True,
            from_on=on - timedelta(days=days),
            to_on=on,
            on=on,
        )
    ]


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    horizon = (on + timedelta(days=DUE_WINDOW_DAYS)).isoformat()
    loans = list_loans(store, on=on)
    overdue = [
        {
            "loan": loan["code"],
            "borrower_name": loan["borrower_name"],
            "ends_on": loan["ends_on"],
            "days_overdue": loan["days_overdue"],
            "unreturned_items": loan["unreturned_items"],
        }
        for loan in loans
        if loan["overdue"]
    ]
    starting = [
        {
            "loan": loan["code"],
            "borrower_name": loan["borrower_name"],
            "starts_on": loan["starts_on"],
            "items": loan["items"],
        }
        for loan in loans
        if loan["status"] == "agreed"
        and on.isoformat() <= str(loan["starts_on"]) <= horizon
    ]
    needing = [
        {
            "item": item["code"],
            "title": item["title"],
            "condition": item["condition"],
            "status": item["status"],
        }
        for item in list_items(store, on=on)
        if item["needs_conservation"] and item["active_treatment"] is None
    ]
    treatments_due = [
        {
            "treatment": treatment["code"],
            "item": treatment["item"],
            "conservator": treatment["conservator"],
            "planned_on": treatment["planned_on"],
            "status": treatment["status"],
        }
        for treatment in list_treatments(store, status="planned")
        if str(treatment["planned_on"]) <= horizon
    ]
    digitisation_due = [
        {
            "job": job["code"],
            "item": job["item"],
            "file_format": job["file_format"],
            "planned_on": job["planned_on"],
        }
        for job in list_digitisation(store, status="planned")
        if str(job["planned_on"]) <= horizon
    ]
    pending = [
        {
            "deaccession": proposal["code"],
            "item": proposal["item"],
            "proposer": proposal["proposer"],
            "proposed_on": proposal["proposed_on"],
        }
        for proposal in list_deaccessions(store, status="proposed")
    ]
    excursions = _recent_excursions(store, on, 7)
    near = [
        {
            "location": location["code"],
            "occupancy": location["occupancy"],
            "capacity_items": location["capacity_items"],
            "occupancy_percent": location["occupancy_percent"],
        }
        for location in list_locations(store, status="active", on=on)
        if location["near_capacity"]
    ]
    return {
        "on": on.isoformat(),
        "overdue_loans": overdue,
        "loans_starting_soon": starting,
        "items_needing_conservation": needing,
        "treatments_due": treatments_due,
        "digitisation_due": digitisation_due,
        "pending_deaccessions": pending,
        "recent_excursions": excursions,
        "locations_near_capacity": near,
        "count": (
            len(overdue)
            + len(starting)
            + len(needing)
            + len(treatments_due)
            + len(digitisation_due)
            + len(pending)
            + len(excursions)
            + len(near)
        ),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    items = list_items(store, on=on)
    live = [item for item in items if item["status"] != "deaccessioned"]
    by_status: dict[str, int] = {}
    by_category: dict[str, int] = {}
    by_condition: dict[str, int] = {}
    for item in items:
        by_status[item["status"]] = by_status.get(item["status"], 0) + 1
        by_category[item["category"]] = by_category.get(item["category"], 0) + 1
        by_condition[item["condition"]] = by_condition.get(item["condition"], 0) + 1
    eligible = [
        item
        for item in live
        if item["status"] in ("catalogued", "on_display", "on_loan", "in_conservation")
    ]
    digitised = [item for item in eligible if item["digitised"]]
    loans = list_loans(store, on=on)
    loans_by_status: dict[str, int] = {}
    for loan in loans:
        loans_by_status[loan["status"]] = loans_by_status.get(loan["status"], 0) + 1
    spend = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM archives_treatment_costs"
    )
    locations = list_locations(store, on=on)
    return {
        "on": on.isoformat(),
        "locations": len(locations),
        "items": len(items),
        "by_status": by_status,
        "by_category": by_category,
        "by_condition": by_condition,
        "total_valuation_cents": sum(int(item["valuation_cents"]) for item in live),
        "total_insurance_cents": sum(int(item["insurance_cents"]) for item in live),
        "on_loan_items": sum(1 for item in live if item["status"] == "on_loan"),
        "overdue_loans": [
            {
                "loan": loan["code"],
                "borrower_name": loan["borrower_name"],
                "ends_on": loan["ends_on"],
                "days_overdue": loan["days_overdue"],
            }
            for loan in loans
            if loan["overdue"]
        ],
        "items_needing_conservation": [
            item["code"] for item in live if item["needs_conservation"]
        ],
        "digitised_items": len(digitised),
        "digitisation_eligible": len(eligible),
        "digitisation_coverage_percent": (
            round(100.0 * len(digitised) / len(eligible), 1) if eligible else 0.0
        ),
        "locations_near_capacity": [
            location["code"]
            for location in locations
            if location["near_capacity"] and location["status"] == "active"
        ],
        "recent_excursions": _recent_excursions(store, on, EXCURSION_WINDOW_DAYS),
        "conservation_spend_cents": int(spend["total"]) if spend else 0,
        "open_treatments": len(
            [
                treatment
                for treatment in list_treatments(store)
                if treatment["status"] in ("planned", "in_progress")
            ]
        ),
        "pending_deaccessions": len(list_deaccessions(store, status="proposed")),
        "loans_by_status": loans_by_status,
    }
