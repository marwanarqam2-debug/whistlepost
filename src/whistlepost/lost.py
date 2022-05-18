"""Lost property: found items, enquiries, claims and disposal.

An item is logged where it was found — at a station, on a service, or
in a named carriage — and where it is stored, which may differ (the
guard hands it in at the terminus, and it can be transferred between
stations as it moves to the lost-property office). Retention depends
on category and is snapshotted at logging: perishables are disposed
of in days, valuables and documents are kept far longer than an
umbrella. Nothing may be disposed of before its retention expires,
and the method is constrained by what the thing is: documents are
destroyed, perishables are destroyed, valuables are never simply
given to charity, and return to the finder needs a finder contact on
record.

Enquiries are the other half: someone describes what they lost,
where and when, and ``matches`` scores every stored item against it —
category, same service, station on the service's route or the storage
station, how soon after the loss it was found, and shared words in
the descriptions. An item found before the day it was lost cannot be
the same item and is never suggested. A claim records who took it and
what identity document was checked (the type only, never the number),
optionally linking the customer and closing the enquiry that found
it.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import get_customer, next_code
from .errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_station
from .mutations import require_actor
from .stock import get_vehicle
from .store import Store, lookup_code_or_id, now_iso
from .trains import get_service
from .values import format_money, normalize_code, require_int_range, require_text

CATEGORIES = (
    "umbrella",
    "clothing",
    "bag",
    "electronics",
    "documents",
    "jewellery",
    "keys",
    "toy",
    "perishable",
    "other",
)
# Days an item is kept before it may be disposed of, by category.
RETENTION_DAYS: dict[str, int] = {
    "perishable": 2,
    "umbrella": 60,
    "clothing": 90,
    "toy": 90,
    "keys": 90,
    "bag": 120,
    "other": 120,
    "electronics": 180,
    "documents": 180,
    "jewellery": 270,
}
VALUABLE_CATEGORIES = ("electronics", "documents", "jewellery")
FOUND_WHERE = ("station", "service", "carriage")
DISPOSAL_METHODS = ("charity", "destroyed", "returned_to_finder", "auction")
ID_TYPES = ("passport", "driving_licence", "railcard", "membership_card", "other")
ITEM_STATUSES = ("stored", "claimed", "disposed")
ENQUIRY_STATUSES = ("open", "matched", "closed")
# Words too common to say anything about a description match.
_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "with",
        "in",
        "on",
        "of",
        "my",
        "it",
        "is",
        "was",
        "lost",
        "left",
        "black",
        "brown",
        "blue",
        "red",
        "green",
        "white",
        "grey",
        "gray",
    }
)


def get_item(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "lost_items",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="lost item code"),
    )
    if row is None:
        raise NotFoundError(f"no such lost item: {ref!r}")
    return row


def get_enquiry(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "lost_enquiries",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="enquiry code"),
    )
    if row is None:
        raise NotFoundError(f"no such lost-property enquiry: {ref!r}")
    return row


def _item_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    claim = store.one("SELECT * FROM lost_claims WHERE item_id = ?", (row["id"],))
    return {
        "id": row["id"],
        "code": row["code"],
        "category": row["category"],
        "valuable": row["category"] in VALUABLE_CATEGORIES,
        "description": row["description"],
        "found_on": row["found_on"],
        "found_by": row["found_by"],
        "finder_contact": row["finder_contact"] or None,
        "found_where": row["found_where"],
        "storage_station": get_station(store, int(row["storage_station_id"]))["code"],
        "service": (
            get_service(store, int(row["service_id"]))["code"]
            if row["service_id"] is not None
            else None
        ),
        "vehicle": (
            get_vehicle(store, int(row["vehicle_id"]))["number"]
            if row["vehicle_id"] is not None
            else None
        ),
        "retention_days": row["retention_days"],
        "dispose_after": row["dispose_after"],
        "disposal_due": row["status"] == "stored"
        and row["dispose_after"] <= on.isoformat(),
        "status": row["status"],
        "claimed_by": claim["claimant_name"] if claim else None,
        "claimed_on": claim["claimed_on"] if claim else None,
        "disposed_on": row["disposed_on"],
        "disposal_method": row["disposal_method"] or None,
        "disposal_proceeds_cents": row["disposal_proceeds_cents"],
    }


def log_item(
    store: Store,
    actor: str | None,
    *,
    category: str,
    description: str,
    found_by: str,
    storage_station_ref: str | int,
    found_on: date | None = None,
    found_where: str = "station",
    service_ref: str | int | None = None,
    service_on: date | None = None,
    vehicle_ref: str | int | None = None,
    finder_contact: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if category not in CATEGORIES:
        raise ValidationError(f"category must be one of {CATEGORIES}")
    if found_where not in FOUND_WHERE:
        raise ValidationError(f"found-where must be one of {FOUND_WHERE}")
    description = require_text(description, what="description", max_len=300)
    found_by = require_text(found_by, what="found by", max_len=120)
    found_on = found_on or date.today()
    if found_where == "service" and service_ref is None:
        raise ValidationError("an item found on a service needs the service")
    if found_where == "carriage" and vehicle_ref is None:
        raise ValidationError("an item found in a carriage needs the vehicle")
    if found_where == "station" and (
        service_ref is not None or vehicle_ref is not None
    ):
        raise ValidationError("an item found at a station takes no service or vehicle")
    retention = RETENTION_DAYS[category]
    with store.write():
        storage = get_station(store, storage_station_ref)
        service = (
            get_service(store, service_ref, on=service_on)
            if service_ref is not None
            else None
        )
        if service is not None and service["service_date"] > found_on.isoformat():
            raise ValidationError(
                f"service {service['code']} runs {service['service_date']},"
                f" after the item was found ({found_on.isoformat()})"
            )
        vehicle = get_vehicle(store, vehicle_ref) if vehicle_ref is not None else None
        code = next_code(store, "lost_items", "LOST")
        try:
            item_id = store.execute(
                "INSERT INTO lost_items (code, category, description, found_on,"
                " found_by, finder_contact, found_where, storage_station_id,"
                " service_id, vehicle_id, retention_days, dispose_after,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    category,
                    description,
                    found_on.isoformat(),
                    found_by,
                    finder_contact.strip(),
                    found_where,
                    storage["id"],
                    service["id"] if service else None,
                    vehicle["id"] if vehicle else None,
                    retention,
                    (found_on + timedelta(days=retention)).isoformat(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"lost item code already exists: {code}"
            ) from exc
        store.audit(
            actor,
            "lost.log",
            "lost_item",
            item_id,
            {"code": code, "category": category},
        )
        return _item_view(store, get_item(store, item_id), found_on)


def list_items(
    store: Store,
    *,
    status: str | None = None,
    category: str | None = None,
    storage_station_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in ITEM_STATUSES:
        raise ValidationError(f"unknown item status: {status!r}")
    if category is not None and category not in CATEGORIES:
        raise ValidationError(f"unknown category: {category!r}")
    sql = "SELECT * FROM lost_items WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if category is not None:
        sql += " AND category = ?"
        params.append(category)
    if storage_station_ref is not None:
        sql += " AND storage_station_id = ?"
        params.append(int(get_station(store, storage_station_ref)["id"]))
    sql += " ORDER BY found_on, code"
    return [_item_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_item(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _item_view(store, get_item(store, ref), on)


def transfer_item(
    store: Store,
    actor: str | None,
    ref: str | int,
    station_ref: str | int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Move a stored item to another station's lost-property shelf."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_item(store, ref)
        if row["status"] != "stored":
            raise ConflictError(f"item {row['code']} is {row['status']}")
        station = get_station(store, station_ref)
        if int(station["id"]) == int(row["storage_station_id"]):
            raise ConflictError(f"item {row['code']} is already at {station['code']}")
        store.execute(
            "UPDATE lost_items SET storage_station_id = ? WHERE id = ?",
            (station["id"], row["id"]),
        )
        store.audit(
            actor,
            "lost.transfer",
            "lost_item",
            int(row["id"]),
            {"to": station["code"]},
        )
        return _item_view(store, get_item(store, int(row["id"])), on)


def _enquiry_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "enquirer_name": row["enquirer_name"],
        "contact": row["contact"] or None,
        "customer": (
            get_customer(store, int(row["customer_id"]))["code"]
            if row["customer_id"] is not None
            else None
        ),
        "category": row["category"],
        "description": row["description"],
        "lost_on": row["lost_on"],
        "station": (
            get_station(store, int(row["station_id"]))["code"]
            if row["station_id"] is not None
            else None
        ),
        "service": (
            get_service(store, int(row["service_id"]))["code"]
            if row["service_id"] is not None
            else None
        ),
        "status": row["status"],
        "matched_item": (
            get_item(store, int(row["matched_item_id"]))["code"]
            if row["matched_item_id"] is not None
            else None
        ),
        "closed_reason": row["closed_reason"] or None,
    }


def log_enquiry(
    store: Store,
    actor: str | None,
    *,
    enquirer_name: str,
    category: str,
    description: str,
    lost_on: date,
    contact: str = "",
    customer_ref: str | int | None = None,
    station_ref: str | int | None = None,
    service_ref: str | int | None = None,
    service_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if category not in CATEGORIES:
        raise ValidationError(f"category must be one of {CATEGORIES}")
    enquirer_name = require_text(enquirer_name, what="enquirer name", max_len=120)
    description = require_text(description, what="description", max_len=300)
    with store.write():
        customer = (
            get_customer(store, customer_ref) if customer_ref is not None else None
        )
        station = get_station(store, station_ref) if station_ref is not None else None
        service = (
            get_service(store, service_ref, on=service_on)
            if service_ref is not None
            else None
        )
        if service is not None and service["service_date"] != lost_on.isoformat():
            raise ValidationError(
                f"service {service['code']} runs {service['service_date']},"
                f" not on the day it was lost ({lost_on.isoformat()})"
            )
        code = next_code(store, "lost_enquiries", "ENQ")
        enquiry_id = store.execute(
            "INSERT INTO lost_enquiries (code, enquirer_name, contact,"
            " customer_id, category, description, lost_on, station_id,"
            " service_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                enquirer_name,
                contact.strip(),
                customer["id"] if customer else None,
                category,
                description,
                lost_on.isoformat(),
                station["id"] if station else None,
                service["id"] if service else None,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "lost.enquiry",
            "lost_enquiry",
            enquiry_id,
            {"code": code, "category": category},
        )
        return _enquiry_view(store, get_enquiry(store, enquiry_id))


def list_enquiries(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in ENQUIRY_STATUSES:
        raise ValidationError(f"unknown enquiry status: {status!r}")
    sql = "SELECT * FROM lost_enquiries"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY lost_on, code"
    return [_enquiry_view(store, r) for r in store.all(sql, params)]


def close_enquiry(
    store: Store, actor: str | None, ref: str | int, *, reason: str = ""
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_enquiry(store, ref)
        if row["status"] != "open":
            raise ConflictError(f"enquiry {row['code']} is {row['status']}")
        store.execute(
            "UPDATE lost_enquiries SET status = 'closed', closed_reason = ?"
            " WHERE id = ?",
            (reason.strip(), row["id"]),
        )
        store.audit(
            actor,
            "lost.enquiry_close",
            "lost_enquiry",
            int(row["id"]),
            {"reason": reason.strip()},
        )
        return _enquiry_view(store, get_enquiry(store, int(row["id"])))


def _keywords(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if len(w) > 2 and w not in _STOPWORDS}


def _route_station_ids(store: Store, service_id: int) -> set[int]:
    service = get_service(store, service_id)
    start = get_station(store, int(service["from_station_id"]))
    end = get_station(store, int(service["to_station_id"]))
    low = min(int(start["milepost_m"]), int(end["milepost_m"]))
    high = max(int(start["milepost_m"]), int(end["milepost_m"]))
    rows = store.all(
        "SELECT id FROM stations WHERE milepost_m BETWEEN ? AND ?", (low, high)
    )
    return {int(r["id"]) for r in rows}


def match_score(
    store: Store, enquiry: dict[str, Any], item: dict[str, Any]
) -> tuple[int, list[str]]:
    """How likely a stored item is the thing an enquiry describes."""
    score = 0
    reasons: list[str] = []
    if item["category"] == enquiry["category"]:
        score += 40
        reasons.append("same category")
    if (
        enquiry["service_id"] is not None
        and item["service_id"] is not None
        and int(item["service_id"]) == int(enquiry["service_id"])
    ):
        score += 30
        reasons.append("found on the same service")
    elif enquiry["station_id"] is not None:
        station_id = int(enquiry["station_id"])
        if int(item["storage_station_id"]) == station_id:
            score += 20
            reasons.append("stored at the station named")
        elif item["service_id"] is not None and station_id in _route_station_ids(
            store, int(item["service_id"])
        ):
            score += 15
            reasons.append("found on a train through that station")
    gap = (
        date.fromisoformat(item["found_on"]) - date.fromisoformat(enquiry["lost_on"])
    ).days
    if gap <= 1:
        score += 20
        reasons.append("found the day it was lost" if gap == 0 else "found next day")
    elif gap <= 7:
        score += 10
        reasons.append(f"found {gap} days later")
    elif gap <= 30:
        score += 5
        reasons.append(f"found {gap} days later")
    shared = _keywords(enquiry["description"]) & _keywords(item["description"])
    if shared:
        score += min(20, 5 * len(shared))
        reasons.append("shared words: " + ", ".join(sorted(shared)))
    return score, reasons


def matches(
    store: Store, enquiry_ref: str | int, *, minimum_score: int = 40
) -> dict[str, Any]:
    """Ranked suggestions for an enquiry, best first."""
    require_int_range(minimum_score, what="minimum score", low=0, high=130)
    enquiry = get_enquiry(store, enquiry_ref)
    suggestions = []
    for item in store.all(
        "SELECT * FROM lost_items WHERE status = 'stored' AND found_on >= ?",
        (enquiry["lost_on"],),
    ):
        score, reasons = match_score(store, enquiry, item)
        if score >= minimum_score:
            view = _item_view(store, item)
            view["score"] = score
            view["reasons"] = reasons
            suggestions.append(view)
    suggestions.sort(key=lambda v: (-int(v["score"]), str(v["code"])))
    return {
        "enquiry": _enquiry_view(store, enquiry),
        "suggestions": suggestions,
        "suggestion_count": len(suggestions),
    }


def claim_item(
    store: Store,
    actor: str | None,
    item_ref: str | int,
    *,
    claimant_name: str,
    id_type: str,
    claimed_on: date | None = None,
    customer_ref: str | int | None = None,
    enquiry_ref: str | int | None = None,
) -> dict[str, Any]:
    """Hand an item back, recording whose identity was checked."""
    actor = require_actor(actor)
    claimant_name = require_text(claimant_name, what="claimant name", max_len=120)
    if id_type not in ID_TYPES:
        raise ValidationError(f"id type must be one of {ID_TYPES}")
    claimed_on = claimed_on or date.today()
    with store.write():
        item = get_item(store, item_ref)
        if item["status"] != "stored":
            raise ConflictError(f"item {item['code']} is {item['status']}")
        if claimed_on.isoformat() < item["found_on"]:
            raise ValidationError(
                f"item {item['code']} was found {item['found_on']};"
                " it cannot be claimed before then"
            )
        enquiry = get_enquiry(store, enquiry_ref) if enquiry_ref is not None else None
        if enquiry is not None:
            if enquiry["status"] != "open":
                raise ConflictError(f"enquiry {enquiry['code']} is {enquiry['status']}")
            if enquiry["category"] != item["category"]:
                raise FitnessError(
                    f"enquiry {enquiry['code']} is about a"
                    f" {enquiry['category']}, item {item['code']} is a"
                    f" {item['category']}"
                )
        customer = (
            get_customer(store, customer_ref) if customer_ref is not None else None
        )
        if customer is None and enquiry is not None and enquiry["customer_id"]:
            customer = get_customer(store, int(enquiry["customer_id"]))
        store.execute(
            "INSERT INTO lost_claims (item_id, enquiry_id, customer_id,"
            " claimant_name, id_type, claimed_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                item["id"],
                enquiry["id"] if enquiry else None,
                customer["id"] if customer else None,
                claimant_name,
                id_type,
                claimed_on.isoformat(),
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE lost_items SET status = 'claimed' WHERE id = ?", (item["id"],)
        )
        if enquiry is not None:
            store.execute(
                "UPDATE lost_enquiries SET status = 'matched',"
                " matched_item_id = ? WHERE id = ?",
                (item["id"], enquiry["id"]),
            )
        store.audit(
            actor,
            "lost.claim",
            "lost_item",
            int(item["id"]),
            {"claimant": claimant_name, "id_type": id_type},
        )
        view = _item_view(store, get_item(store, int(item["id"])), claimed_on)
        view["id_type"] = id_type
        view["customer"] = customer["code"] if customer else None
        view["enquiry"] = enquiry["code"] if enquiry else None
        view["days_to_claim"] = (claimed_on - date.fromisoformat(item["found_on"])).days
        return view


def _disposal_problems(
    item: dict[str, Any], method: str, on: date, proceeds_cents: int
) -> list[str]:
    problems: list[str] = []
    if on.isoformat() < item["dispose_after"]:
        problems.append(
            f"retention runs to {item['dispose_after']}"
            f" ({item['retention_days']} days for a {item['category']})"
        )
    category = item["category"]
    if category == "documents" and method != "destroyed":
        problems.append("documents are destroyed, never given away or sold")
    if category == "perishable" and method != "destroyed":
        problems.append("perishables are destroyed")
    if category in VALUABLE_CATEGORIES and method == "charity":
        problems.append(f"a valuable ({category}) is not given to charity")
    if method == "returned_to_finder" and not item["finder_contact"]:
        problems.append("no finder contact on record to return it to")
    if method == "auction" and category in ("documents", "perishable"):
        problems.append(f"a {category} item is never auctioned")
    if method != "auction" and proceeds_cents:
        problems.append("only an auction raises proceeds")
    return problems


def dispose_item(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    method: str,
    on: date | None = None,
    proceeds_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if method not in DISPOSAL_METHODS:
        raise ValidationError(f"disposal method must be one of {DISPOSAL_METHODS}")
    require_int_range(proceeds_cents, what="proceeds cents", low=0, high=10_000_000)
    on = on or date.today()
    with store.write():
        item = get_item(store, ref)
        if item["status"] != "stored":
            raise ConflictError(f"item {item['code']} is {item['status']}")
        problems = _disposal_problems(item, method, on, proceeds_cents)
        if problems:
            raise FitnessError(
                f"cannot dispose of {item['code']} by {method}: " + "; ".join(problems)
            )
        store.execute(
            "UPDATE lost_items SET status = 'disposed', disposed_on = ?,"
            " disposal_method = ?, disposal_proceeds_cents = ?,"
            " disposal_notes = ? WHERE id = ?",
            (on.isoformat(), method, proceeds_cents, notes.strip(), item["id"]),
        )
        store.audit(
            actor,
            "lost.dispose",
            "lost_item",
            int(item["id"]),
            {"method": method, "proceeds_cents": proceeds_cents},
        )
        return _item_view(store, get_item(store, int(item["id"])), on)


def disposal_due(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Stored items past retention — the disposal chase list."""
    on = on or date.today()
    rows = store.all(
        "SELECT * FROM lost_items WHERE status = 'stored'"
        " AND dispose_after <= ? ORDER BY dispose_after, code",
        (on.isoformat(),),
    )
    return {
        "on": on.isoformat(),
        "due": [_item_view(store, r, on) for r in rows],
        "due_count": len(rows),
    }


def lost_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    window = (from_date.isoformat(), to_date.isoformat())
    found = store.all("SELECT * FROM lost_items WHERE found_on BETWEEN ? AND ?", window)
    claimed = [r for r in found if r["status"] == "claimed"]
    disposed = [r for r in found if r["status"] == "disposed"]
    claim_days = store.all(
        "SELECT c.claimed_on AS claimed_on, i.found_on AS found_on"
        " FROM lost_claims c JOIN lost_items i ON i.id = c.item_id"
        " WHERE i.found_on BETWEEN ? AND ?",
        window,
    )
    gaps = [
        (date.fromisoformat(r["claimed_on"]) - date.fromisoformat(r["found_on"])).days
        for r in claim_days
    ]
    by_category: dict[str, dict[str, Any]] = {}
    for row in found:
        entry = by_category.setdefault(
            row["category"],
            {"category": row["category"], "found": 0, "claimed": 0, "disposed": 0},
        )
        entry["found"] += 1
        if row["status"] in ("claimed", "disposed"):
            entry[row["status"]] += 1
    by_method: dict[str, int] = {}
    for row in disposed:
        by_method[row["disposal_method"]] = by_method.get(row["disposal_method"], 0) + 1
    proceeds = sum(int(r["disposal_proceeds_cents"]) for r in disposed)
    enquiries = store.one(
        "SELECT COUNT(*) AS n FROM lost_enquiries WHERE lost_on BETWEEN ? AND ?",
        window,
    )
    due = disposal_due(store, on=to_date)
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "found": len(found),
        "claimed": len(claimed),
        "claimed_rate_percent": round(100 * len(claimed) / len(found), 1)
        if found
        else 0.0,
        "disposed": len(disposed),
        "still_stored": len(found) - len(claimed) - len(disposed),
        "enquiries": int(enquiries["n"]) if enquiries else 0,
        "average_days_to_claim": round(sum(gaps) / len(gaps), 1) if gaps else None,
        "auction_proceeds_cents": proceeds,
        "auction_proceeds": format_money(proceeds),
        "overdue_disposal": due["due_count"],
        "by_category": sorted(
            by_category.values(), key=lambda e: (-int(e["found"]), str(e["category"]))
        ),
        "by_disposal_method": [
            {"method": method, "items": count}
            for method, count in sorted(by_method.items())
        ],
    }
