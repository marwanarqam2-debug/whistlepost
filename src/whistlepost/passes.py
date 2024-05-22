"""Season tickets and travel passes.

A pass type fixes who it is for (adult/child/senior/member), how long
it lasts, what it costs and — optionally — the stretch of line it
covers, named by its two end stations. A whole-line pass has no zone.
Issuing snapshots the price, fees, duration and zone onto the pass, so
repricing or retiring a type never rewrites a pass already in a
pocket. A member in date on the first day of validity earns the
type's member discount (member-category types are already priced for
members and carry no second discount).

Use is recorded against a real service: the pass must be active, the
service must be a passenger train (not empty stock or a charter) on a
date inside the validity window, and the journey actually made —
boarding to alighting station, defaulting to the service's own ends —
must lie inside the zone. One use per pass per service, so a guard's
check cannot be double-counted.

A lost, stolen or damaged pass is blocked at once and can be replaced
for the snapshot fee: the replacement carries the same holder, zone
and remaining validity, and the old pass can never be used again. A
blocked pass that turns up can be reinstated instead. Surrender pays
a pro-rata refund for the whole unused days after the surrender day,
less the snapshot admin fee, never below zero. Money movements are
kept in a payments ledger (issue, replacement fee, refund) so the
report's revenue is what actually changed hands, not the sum of
snapshot prices across replacements.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import get_customer
from .errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_station
from .membership import get_member
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .trains import get_service
from .values import format_money, normalize_code, require_int_range, require_text

PASS_CATEGORIES = ("adult", "child", "senior", "member")
BLOCK_REASONS = ("lost", "stolen", "damaged")
TYPE_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
PASS_STATUSES = ("active", "blocked", "surrendered", "expired", "replaced")
# Kinds of train a pass may be used on; charters are hired whole and
# empty stock carries nobody.
PASS_SERVICE_KINDS = ("timetabled", "special")
MAX_PRICE_CENTS = 10_000_000


def get_pass_type(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "pass_types",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="pass type code"),
    )
    if row is None:
        raise NotFoundError(f"no such pass type: {ref!r}")
    return row


def get_pass(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "travel_passes",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="pass code"),
    )
    if row is None:
        raise NotFoundError(f"no such travel pass: {ref!r}")
    return row


def _zone_codes(
    store: Store, from_id: int | None, to_id: int | None
) -> tuple[str | None, str | None]:
    if from_id is None or to_id is None:
        return None, None
    return (
        str(get_station(store, from_id)["code"]),
        str(get_station(store, to_id)["code"]),
    )


def _type_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    zone_from, zone_to = _zone_codes(
        store, row["zone_from_station_id"], row["zone_to_station_id"]
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "category": row["category"],
        "duration_days": row["duration_days"],
        "price_cents": row["price_cents"],
        "price": format_money(int(row["price_cents"])),
        "member_discount_percent": row["member_discount_percent"],
        "replacement_fee_cents": row["replacement_fee_cents"],
        "admin_fee_cents": row["admin_fee_cents"],
        "zone_from": zone_from,
        "zone_to": zone_to,
        "whole_line": zone_from is None,
        "status": row["status"],
    }


def add_pass_type(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    category: str,
    duration_days: int,
    price_cents: int,
    member_discount_percent: int = 0,
    replacement_fee_cents: int = 0,
    admin_fee_cents: int = 0,
    zone_from_ref: str | int | None = None,
    zone_to_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="pass type code")
    name = require_text(name, what="pass type name", max_len=120)
    if category not in PASS_CATEGORIES:
        raise ValidationError(f"category must be one of {PASS_CATEGORIES}")
    require_int_range(duration_days, what="duration days", low=1, high=1095)
    require_int_range(price_cents, what="price cents", low=0, high=MAX_PRICE_CENTS)
    require_int_range(
        member_discount_percent, what="member discount percent", low=0, high=90
    )
    require_int_range(
        replacement_fee_cents, what="replacement fee cents", low=0, high=MAX_PRICE_CENTS
    )
    require_int_range(
        admin_fee_cents, what="admin fee cents", low=0, high=MAX_PRICE_CENTS
    )
    if category == "member" and member_discount_percent:
        raise ValidationError(
            "a member pass is already priced for members; "
            "it cannot also carry a member discount"
        )
    if (zone_from_ref is None) != (zone_to_ref is None):
        raise ValidationError("a zone needs both its end stations, or neither")
    with store.write():
        zone_from_id = zone_to_id = None
        if zone_from_ref is not None and zone_to_ref is not None:
            start = get_station(store, zone_from_ref)
            end = get_station(store, zone_to_ref)
            if start["id"] == end["id"]:
                raise ValidationError("a zone needs two different stations")
            # Store the zone in line order whatever order it was given.
            low, high = sorted((start, end), key=lambda s: int(s["milepost_m"]))
            zone_from_id, zone_to_id = int(low["id"]), int(high["id"])
        try:
            type_id = store.execute(
                "INSERT INTO pass_types (code, name, category, duration_days,"
                " price_cents, member_discount_percent, replacement_fee_cents,"
                " admin_fee_cents, zone_from_station_id, zone_to_station_id,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    category,
                    duration_days,
                    price_cents,
                    member_discount_percent,
                    replacement_fee_cents,
                    admin_fee_cents,
                    zone_from_id,
                    zone_to_id,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"pass type code already exists: {code}"
            ) from exc
        store.audit(actor, "pass_type.add", "pass_type", type_id, {"code": code})
        return _type_view(store, get_pass_type(store, type_id))


def set_pass_type_price(
    store: Store, actor: str | None, ref: str | int, price_cents: int
) -> dict[str, Any]:
    """Reprice a type; issued passes keep their snapshot price."""
    actor = require_actor(actor)
    require_int_range(price_cents, what="price cents", low=0, high=MAX_PRICE_CENTS)
    with store.write():
        row = get_pass_type(store, ref)
        store.execute(
            "UPDATE pass_types SET price_cents = ? WHERE id = ?",
            (price_cents, row["id"]),
        )
        store.audit(
            actor,
            "pass_type.price",
            "pass_type",
            int(row["id"]),
            {"from_cents": row["price_cents"], "to_cents": price_cents},
        )
        return _type_view(store, get_pass_type(store, int(row["id"])))


def set_pass_type_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_pass_type(store, ref)
        check_transition("pass type", row["status"], status, TYPE_STATUSES)
        store.execute(
            "UPDATE pass_types SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "pass_type.status",
            "pass_type",
            int(row["id"]),
            {"from": row["status"], "to": status},
        )
        return _type_view(store, get_pass_type(store, int(row["id"])))


def list_pass_types(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in TYPE_STATUSES:
        raise ValidationError(f"unknown pass type status: {status!r}")
    sql = "SELECT * FROM pass_types"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY category, duration_days, code"
    return [_type_view(store, r) for r in store.all(sql, params)]


def _member_in_date(member: dict[str, Any], on: date) -> bool:
    return member["status"] == "active" and (
        member["expires_on"] is None or member["expires_on"] >= on.isoformat()
    )


def _pass_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    zone_from, zone_to = _zone_codes(
        store, row["zone_from_station_id"], row["zone_to_station_id"]
    )
    uses = store.one(
        "SELECT COUNT(*) AS n FROM pass_uses WHERE pass_id = ?", (row["id"],)
    )
    member_code = (
        get_member(store, int(row["member_id"]))["code"]
        if row["member_id"] is not None
        else None
    )
    customer_code = (
        get_customer(store, int(row["customer_id"]))["code"]
        if row["customer_id"] is not None
        else None
    )
    replaces = (
        get_pass(store, int(row["replaces_pass_id"]))["code"]
        if row["replaces_pass_id"] is not None
        else None
    )
    valid_to = date.fromisoformat(row["valid_to"])
    return {
        "id": row["id"],
        "code": row["code"],
        "type": get_pass_type(store, int(row["pass_type_id"]))["code"],
        "holder_name": row["holder_name"],
        "holder_category": row["holder_category"],
        "member": member_code,
        "customer": customer_code,
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "duration_days": row["duration_days"],
        "days_remaining": max(0, (valid_to - on).days + 1)
        if on.isoformat() >= row["valid_from"]
        else int(row["duration_days"]),
        "zone_from": zone_from,
        "zone_to": zone_to,
        "whole_line": zone_from is None,
        "list_price_cents": row["list_price_cents"],
        "discount_cents": row["discount_cents"],
        "price_paid_cents": row["price_paid_cents"],
        "price_paid": format_money(int(row["price_paid_cents"])),
        "replacement_fee_cents": row["replacement_fee_cents"],
        "admin_fee_cents": row["admin_fee_cents"],
        "status": row["status"],
        "in_date": row["status"] == "active"
        and row["valid_from"] <= on.isoformat() <= row["valid_to"],
        "issued_on": row["issued_on"],
        "replaces": replaces,
        "blocked_on": row["blocked_on"],
        "block_reason": row["block_reason"] or None,
        "surrendered_on": row["surrendered_on"],
        "refund_cents": row["refund_cents"],
        "uses": int(uses["n"]) if uses else 0,
    }


def _record_payment(
    store: Store, pass_id: int, kind: str, amount_cents: int, on: date
) -> None:
    if amount_cents == 0:
        return  # a waived fee / nil refund moves no money; no ledger row
    store.execute(
        "INSERT INTO pass_payments (pass_id, kind, amount_cents, on_date,"
        " created_at) VALUES (?, ?, ?, ?, ?)",
        (pass_id, kind, amount_cents, on.isoformat(), now_iso()),
    )


def issue_pass(
    store: Store,
    actor: str | None,
    *,
    type_ref: str | int,
    holder_name: str,
    holder_category: str | None = None,
    member_ref: str | int | None = None,
    customer_ref: str | int | None = None,
    valid_from: date | None = None,
    issued_on: date | None = None,
) -> dict[str, Any]:
    """Issue a pass, snapshotting price, fees, duration and zone."""
    actor = require_actor(actor)
    holder_name = require_text(holder_name, what="holder name", max_len=120)
    issued_on = issued_on or date.today()
    valid_from = valid_from or issued_on
    if valid_from < issued_on:
        raise ValidationError("a pass cannot start before the day it is issued")
    with store.write():
        pass_type = get_pass_type(store, type_ref)
        if pass_type["status"] != "active":
            raise ConflictError(f"pass type {pass_type['code']} is retired")
        category = holder_category or str(pass_type["category"])
        if category not in PASS_CATEGORIES:
            raise ValidationError(f"holder category must be one of {PASS_CATEGORIES}")
        if category != pass_type["category"]:
            raise FitnessError(
                f"{pass_type['code']} is a {pass_type['category']} pass;"
                f" it cannot be issued to a {category} holder"
            )
        member = get_member(store, member_ref) if member_ref is not None else None
        if category == "member" and member is None:
            raise ValidationError("a member pass needs the member it belongs to")
        if member is not None and not _member_in_date(member, valid_from):
            raise FitnessError(
                f"member {member['code']} is not in date on"
                f" {valid_from.isoformat()}; no member pass or discount"
            )
        customer = (
            get_customer(store, customer_ref) if customer_ref is not None else None
        )
        if customer is not None and customer["status"] != "active":
            raise FitnessError(f"customer {customer['code']} is not active")
        valid_to = valid_from + timedelta(days=int(pass_type["duration_days"]) - 1)
        # One live pass of a type per person: overlapping validity for
        # the same member, or the same named holder, is a double sale.
        clash_sql = (
            "SELECT * FROM travel_passes WHERE pass_type_id = ?"
            " AND status IN ('active', 'blocked')"
            " AND valid_from <= ? AND valid_to >= ?"
        )
        clash_params: list[Any] = [
            pass_type["id"],
            valid_to.isoformat(),
            valid_from.isoformat(),
        ]
        if member is not None:
            clash_sql += " AND member_id = ?"
            clash_params.append(member["id"])
        else:
            clash_sql += " AND member_id IS NULL AND holder_name = ?"
            clash_params.append(holder_name)
        clash = store.one(clash_sql, tuple(clash_params))
        if clash is not None:
            raise ConflictError(
                f"holder already has {pass_type['code']} pass {clash['code']}"
                f" covering {clash['valid_from']} to {clash['valid_to']}"
            )
        list_price = int(pass_type["price_cents"])
        discount = (
            list_price * int(pass_type["member_discount_percent"]) // 100
            if member is not None
            else 0
        )
        code = next_code(store, "travel_passes", "PAS")
        pass_id = store.execute(
            "INSERT INTO travel_passes (code, pass_type_id, holder_name,"
            " holder_category, member_id, customer_id, valid_from, valid_to,"
            " duration_days, zone_from_station_id, zone_to_station_id,"
            " list_price_cents, discount_cents, price_paid_cents,"
            " replacement_fee_cents, admin_fee_cents, issued_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                pass_type["id"],
                holder_name,
                category,
                member["id"] if member else None,
                customer["id"] if customer else None,
                valid_from.isoformat(),
                valid_to.isoformat(),
                pass_type["duration_days"],
                pass_type["zone_from_station_id"],
                pass_type["zone_to_station_id"],
                list_price,
                discount,
                list_price - discount,
                pass_type["replacement_fee_cents"],
                pass_type["admin_fee_cents"],
                issued_on.isoformat(),
                now_iso(),
            ),
        )
        _record_payment(store, pass_id, "issue", list_price - discount, issued_on)
        store.audit(
            actor,
            "pass.issue",
            "travel_pass",
            pass_id,
            {"code": code, "type": pass_type["code"], "holder": holder_name},
        )
        return _pass_view(store, get_pass(store, pass_id), issued_on)


def list_passes(
    store: Store,
    *,
    status: str | None = None,
    member_ref: str | int | None = None,
    type_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in PASS_STATUSES:
        raise ValidationError(f"unknown pass status: {status!r}")
    sql = "SELECT * FROM travel_passes WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if member_ref is not None:
        sql += " AND member_id = ?"
        params.append(int(get_member(store, member_ref)["id"]))
    if type_ref is not None:
        sql += " AND pass_type_id = ?"
        params.append(int(get_pass_type(store, type_ref)["id"]))
    sql += " ORDER BY valid_from, code"
    return [_pass_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_pass(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _pass_view(store, get_pass(store, ref), on)


def _route_station_ids(store: Store, service: dict[str, Any]) -> list[int]:
    """Every station the service passes, ends included, in line order."""
    start = get_station(store, int(service["from_station_id"]))
    end = get_station(store, int(service["to_station_id"]))
    low = min(int(start["milepost_m"]), int(end["milepost_m"]))
    high = max(int(start["milepost_m"]), int(end["milepost_m"]))
    rows = store.all(
        "SELECT id FROM stations WHERE milepost_m BETWEEN ? AND ?"
        " ORDER BY milepost_m",
        (low, high),
    )
    return [int(r["id"]) for r in rows]


def record_use(
    store: Store,
    actor: str | None,
    pass_ref: str | int,
    service_ref: str | int,
    *,
    on: date | None = None,
    board_ref: str | int | None = None,
    alight_ref: str | int | None = None,
) -> dict[str, Any]:
    """Record one journey made on the pass, checking date and zone."""
    actor = require_actor(actor)
    with store.write():
        row = get_pass(store, pass_ref)
        if row["status"] != "active":
            raise ConflictError(
                f"pass {row['code']} is {row['status']}; it cannot be used"
            )
        service = get_service(store, service_ref, on=on)
        service_day = str(service["service_date"])
        if service["status"] == "cancelled":
            raise ConflictError(f"service {service['code']} was cancelled")
        if service["kind"] not in PASS_SERVICE_KINDS:
            raise FitnessError(
                f"a pass is not valid on a {service['kind']} train"
                f" ({service['code']})"
            )
        if not row["valid_from"] <= service_day <= row["valid_to"]:
            raise FitnessError(
                f"pass {row['code']} runs {row['valid_from']} to"
                f" {row['valid_to']}; service {service['code']} is on"
                f" {service_day}"
            )
        route = _route_station_ids(store, service)
        board = (
            get_station(store, board_ref)
            if board_ref is not None
            else get_station(store, int(service["from_station_id"]))
        )
        alight = (
            get_station(store, alight_ref)
            if alight_ref is not None
            else get_station(store, int(service["to_station_id"]))
        )
        for station, what in ((board, "boarding"), (alight, "alighting")):
            if int(station["id"]) not in route:
                raise FitnessError(
                    f"{what} station {station['code']} is not on"
                    f" service {service['code']}'s route"
                )
        if board["id"] == alight["id"]:
            raise ValidationError("boarding and alighting stations differ")
        if row["zone_from_station_id"] is not None:
            zone_low = int(
                get_station(store, int(row["zone_from_station_id"]))["milepost_m"]
            )
            zone_high = int(
                get_station(store, int(row["zone_to_station_id"]))["milepost_m"]
            )
            for station in (board, alight):
                if not zone_low <= int(station["milepost_m"]) <= zone_high:
                    zone_from, zone_to = _zone_codes(
                        store,
                        row["zone_from_station_id"],
                        row["zone_to_station_id"],
                    )
                    raise FitnessError(
                        f"pass {row['code']} covers {zone_from} to {zone_to};"
                        f" {station['code']} is outside the zone"
                    )
        existing = store.one(
            "SELECT * FROM pass_uses WHERE pass_id = ? AND service_id = ?",
            (row["id"], service["id"]),
        )
        if existing is not None:
            raise ConflictError(
                f"pass {row['code']} already has a use recorded on"
                f" service {service['code']} ({service_day})"
            )
        use_id = store.execute(
            "INSERT INTO pass_uses (pass_id, service_id, used_on,"
            " board_station_id, alight_station_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                service["id"],
                service_day,
                board["id"],
                alight["id"],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "pass.use",
            "travel_pass",
            int(row["id"]),
            {"service": service["code"], "on": service_day},
        )
        view = _pass_view(
            store, get_pass(store, int(row["id"])), date.fromisoformat(service_day)
        )
        view["use"] = {
            "id": use_id,
            "service": service["code"],
            "used_on": service_day,
            "board": board["code"],
            "alight": alight["code"],
        }
        return view


def list_uses(store: Store, pass_ref: str | int) -> list[dict[str, Any]]:
    row = get_pass(store, pass_ref)
    rows = store.all(
        "SELECT u.*, s.code AS service_code, b.code AS board_code,"
        " a.code AS alight_code FROM pass_uses u"
        " JOIN services s ON s.id = u.service_id"
        " JOIN stations b ON b.id = u.board_station_id"
        " JOIN stations a ON a.id = u.alight_station_id"
        " WHERE u.pass_id = ? ORDER BY u.used_on, u.id",
        (row["id"],),
    )
    return [
        {
            "id": r["id"],
            "pass": row["code"],
            "service": r["service_code"],
            "used_on": r["used_on"],
            "board": r["board_code"],
            "alight": r["alight_code"],
        }
        for r in rows
    ]


def block_pass(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Block a lost/stolen/damaged pass so it cannot be used."""
    actor = require_actor(actor)
    if reason not in BLOCK_REASONS:
        raise ValidationError(f"block reason must be one of {BLOCK_REASONS}")
    on = on or date.today()
    with store.write():
        row = get_pass(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"pass {row['code']} is {row['status']}")
        store.execute(
            "UPDATE travel_passes SET status = 'blocked', blocked_on = ?,"
            " block_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "pass.block",
            "travel_pass",
            int(row["id"]),
            {"reason": reason},
        )
        return _pass_view(store, get_pass(store, int(row["id"])), on)


def reinstate_pass(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Unblock a pass that turned up, if it is still in date."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_pass(store, ref)
        if row["status"] != "blocked":
            raise ConflictError(f"pass {row['code']} is {row['status']}, not blocked")
        if row["valid_to"] < on.isoformat():
            raise ConflictError(
                f"pass {row['code']} expired on {row['valid_to']};"
                " it cannot be reinstated"
            )
        store.execute(
            "UPDATE travel_passes SET status = 'active', blocked_on = NULL,"
            " block_reason = '' WHERE id = ?",
            (row["id"],),
        )
        store.audit(actor, "pass.reinstate", "travel_pass", int(row["id"]), {})
        return _pass_view(store, get_pass(store, int(row["id"])), on)


def replace_pass(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
    fee_cents: int | None = None,
) -> dict[str, Any]:
    """Replace a blocked pass for the fee, keeping its validity."""
    actor = require_actor(actor)
    on = on or date.today()
    if fee_cents is not None:
        require_int_range(fee_cents, what="fee cents", low=0, high=MAX_PRICE_CENTS)
    with store.write():
        row = get_pass(store, ref)
        if row["status"] != "blocked":
            raise ConflictError(
                f"pass {row['code']} is {row['status']};"
                " only a blocked pass is replaced"
            )
        if row["valid_to"] < on.isoformat():
            raise ConflictError(
                f"pass {row['code']} expired on {row['valid_to']};"
                " there is nothing left to replace"
            )
        fee = int(row["replacement_fee_cents"]) if fee_cents is None else fee_cents
        code = next_code(store, "travel_passes", "PAS")
        new_id = store.execute(
            "INSERT INTO travel_passes (code, pass_type_id, holder_name,"
            " holder_category, member_id, customer_id, valid_from, valid_to,"
            " duration_days, zone_from_station_id, zone_to_station_id,"
            " list_price_cents, discount_cents, price_paid_cents,"
            " replacement_fee_cents, admin_fee_cents, issued_on,"
            " replaces_pass_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["pass_type_id"],
                row["holder_name"],
                row["holder_category"],
                row["member_id"],
                row["customer_id"],
                row["valid_from"],
                row["valid_to"],
                row["duration_days"],
                row["zone_from_station_id"],
                row["zone_to_station_id"],
                row["list_price_cents"],
                row["discount_cents"],
                row["price_paid_cents"],
                row["replacement_fee_cents"],
                row["admin_fee_cents"],
                on.isoformat(),
                row["id"],
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE travel_passes SET status = 'replaced' WHERE id = ?",
            (row["id"],),
        )
        _record_payment(store, new_id, "replacement_fee", fee, on)
        store.audit(
            actor,
            "pass.replace",
            "travel_pass",
            new_id,
            {"replaces": row["code"], "fee_cents": fee},
        )
        view = _pass_view(store, get_pass(store, new_id), on)
        view["replacement_fee_charged_cents"] = fee
        return view


def surrender_quote(row: dict[str, Any], on: date) -> dict[str, Any]:
    """Pro-rata refund for whole unused days after the surrender day."""
    valid_from = date.fromisoformat(row["valid_from"])
    valid_to = date.fromisoformat(row["valid_to"])
    duration = int(row["duration_days"])
    if on < valid_from:
        unused = duration
    elif on >= valid_to:
        unused = 0
    else:
        unused = (valid_to - on).days
    gross = int(row["price_paid_cents"]) * unused // duration
    refund = max(0, gross - int(row["admin_fee_cents"]))
    return {
        "unused_days": unused,
        "duration_days": duration,
        "gross_refund_cents": gross,
        "admin_fee_cents": int(row["admin_fee_cents"]),
        "refund_cents": refund,
    }


def surrender_pass(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_pass(store, ref)
        if row["status"] not in ("active", "blocked"):
            raise ConflictError(f"pass {row['code']} is {row['status']}")
        if on.isoformat() > row["valid_to"]:
            raise ConflictError(
                f"pass {row['code']} expired on {row['valid_to']};"
                " surrender it to the expiry sweep, not for a refund"
            )
        quote = surrender_quote(row, on)
        store.execute(
            "UPDATE travel_passes SET status = 'surrendered',"
            " surrendered_on = ?, refund_cents = ? WHERE id = ?",
            (on.isoformat(), quote["refund_cents"], row["id"]),
        )
        _record_payment(
            store, int(row["id"]), "refund", -int(quote["refund_cents"]), on
        )
        store.audit(
            actor,
            "pass.surrender",
            "travel_pass",
            int(row["id"]),
            {"refund_cents": quote["refund_cents"]},
        )
        view = _pass_view(store, get_pass(store, int(row["id"])), on)
        view.update(quote)
        return view


def expiry_sweep(
    store: Store, actor: str | None, *, on: date | None = None
) -> dict[str, Any]:
    """Mark every live pass whose validity has ended as expired."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        rows = store.all(
            "SELECT * FROM travel_passes"
            " WHERE status IN ('active', 'blocked') AND valid_to < ?"
            " ORDER BY valid_to, code",
            (on.isoformat(),),
        )
        for row in rows:
            store.execute(
                "UPDATE travel_passes SET status = 'expired' WHERE id = ?",
                (row["id"],),
            )
            store.audit(
                actor,
                "pass.expire",
                "travel_pass",
                int(row["id"]),
                {"valid_to": row["valid_to"]},
            )
        return {
            "on": on.isoformat(),
            "expired": [r["code"] for r in rows],
            "expired_count": len(rows),
        }


def expiring(
    store: Store, *, on: date | None = None, within_days: int = 30
) -> dict[str, Any]:
    """Live passes ending soon — the renewal chase list."""
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=1095)
    until = on + timedelta(days=within_days)
    rows = store.all(
        "SELECT * FROM travel_passes WHERE status = 'active'"
        " AND valid_to BETWEEN ? AND ? ORDER BY valid_to, code",
        (on.isoformat(), until.isoformat()),
    )
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "expiring": [_pass_view(store, r, on) for r in rows],
        "expiring_count": len(rows),
    }


def pass_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    window = (from_date.isoformat(), to_date.isoformat())
    payments = store.all(
        "SELECT kind, COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS total"
        " FROM pass_payments WHERE on_date BETWEEN ? AND ? GROUP BY kind",
        window,
    )
    by_kind = {r["kind"]: r for r in payments}
    issued = store.one(
        "SELECT COUNT(*) AS n FROM travel_passes"
        " WHERE issued_on BETWEEN ? AND ? AND replaces_pass_id IS NULL",
        window,
    )
    uses = store.one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT pass_id) AS passes"
        " FROM pass_uses WHERE used_on BETWEEN ? AND ?",
        window,
    )
    by_type = store.all(
        "SELECT t.code AS type, COUNT(p.id) AS issued,"
        " COALESCE(SUM(p.price_paid_cents), 0) AS value_cents"
        " FROM travel_passes p JOIN pass_types t ON t.id = p.pass_type_id"
        " WHERE p.issued_on BETWEEN ? AND ? AND p.replaces_pass_id IS NULL"
        " GROUP BY t.id ORDER BY value_cents DESC, t.code",
        window,
    )
    current = store.all(
        "SELECT status, COUNT(*) AS n FROM travel_passes GROUP BY status"
    )
    counts = {r["status"]: int(r["n"]) for r in current}
    soon = expiring(store, on=to_date, within_days=30)
    revenue = sum(int(r["total"]) for r in payments)
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "issued": int(issued["n"]) if issued else 0,
        "revenue_cents": revenue,
        "revenue": format_money(revenue),
        "issue_receipts_cents": int(by_kind["issue"]["total"])
        if "issue" in by_kind
        else 0,
        "replacement_fees_cents": int(by_kind["replacement_fee"]["total"])
        if "replacement_fee" in by_kind
        else 0,
        "refunds_cents": -int(by_kind["refund"]["total"]) if "refund" in by_kind else 0,
        "uses": int(uses["n"]) if uses else 0,
        "passes_used": int(uses["passes"]) if uses else 0,
        "active_now": counts.get("active", 0),
        "blocked_now": counts.get("blocked", 0),
        "surrendered_total": counts.get("surrendered", 0),
        "expired_total": counts.get("expired", 0),
        "expiring_within_30_days": soon["expiring_count"],
        "by_type": [
            {
                "type": r["type"],
                "issued": int(r["issued"]),
                "value_cents": int(r["value_cents"]),
            }
            for r in by_type
        ],
    }
