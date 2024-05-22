"""Station car parking: bays, permits and the day's stays.

The car park is the first thing most visitors meet.  Each station
park has a capacity split into standard, accessible and EV bays,
and the split is real: an accessible bay is only for blue-badge
holders, an EV bay only for a car that plugs in, and standard
cars never spill into either however full the rest is.  Season,
staff, volunteer and member permits are sold for fixed dates --
one live permit per registration per park, fee invoiced
once-only -- and a permit holder parks free but still takes a
bay, so capacity counts them.

A stay is one car for one day: in at a time, out at a time, the
daily rate exact at the barrier, plus an hourly overstay charge
past the park's maximum stay.  Occupancy and revenue are derived
from the stays book, never tallied by hand.
"""

from __future__ import annotations

import math
import re
from datetime import date, timedelta
from typing import Any

from .billing import get_customer, issue_charge_invoice
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import format_money, format_time, require_int_range, require_text

BAY_KINDS = ("standard", "accessible", "ev")
PERMIT_KINDS = ("staff", "volunteer", "member", "season")
PERMIT_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("cancelled",),
    "cancelled": (),
}
STAY_STATUSES: dict[str, tuple[str, ...]] = {
    "parked": ("left",),
    "left": (),
}
_REG_RE = re.compile(r"^[A-Z0-9]{2,10}$")


def normalize_reg(reg: str) -> str:
    value = re.sub(r"[\s-]", "", reg.strip().upper())
    if not _REG_RE.match(value):
        raise ValidationError(f"not a vehicle registration: {reg!r}")
    return value


def get_park(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "car_parks", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such car park: {ref!r}")
    return row


def get_permit(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "parking_permits",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such parking permit: {ref!r}")
    return row


def get_stay(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "parking_stays",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such parking stay: {ref!r}")
    return row


def _bay_capacity(park: dict[str, Any], bay_kind: str) -> int:
    if bay_kind == "accessible":
        return int(park["accessible_bays"])
    if bay_kind == "ev":
        return int(park["ev_bays"])
    return int(park["capacity"]) - int(park["accessible_bays"]) - int(park["ev_bays"])


def _parked_count(
    store: Store, park_id: int, on: date, bay_kind: str | None = None
) -> int:
    sql = (
        "SELECT COUNT(*) AS n FROM parking_stays WHERE park_id = ?"
        " AND stay_date = ? AND status = 'parked'"
    )
    params: list[Any] = [park_id, on.isoformat()]
    if bay_kind is not None:
        sql += " AND bay_kind = ?"
        params.append(bay_kind)
    row = store.one(sql, tuple(params))
    return int(row["n"]) if row else 0


def _park_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    station = get_station(store, int(row["station_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "station": station["code"],
        "name": row["name"],
        "capacity": row["capacity"],
        "accessible_bays": row["accessible_bays"],
        "ev_bays": row["ev_bays"],
        "standard_bays": _bay_capacity(row, "standard"),
        "daily_rate_cents": row["daily_rate_cents"],
        "daily_rate": format_money(int(row["daily_rate_cents"])),
        "overstay_hourly_cents": row["overstay_hourly_cents"],
        "max_stay_hours": row["max_stay_hours"],
        "status": row["status"],
        "parked_now": _parked_count(store, int(row["id"]), on),
        "bays_free": int(row["capacity"]) - _parked_count(store, int(row["id"]), on),
    }


def add_park(
    store: Store,
    actor: str | None,
    *,
    code: str,
    station_ref: str | int,
    name: str,
    capacity: int,
    daily_rate_cents: int,
    accessible_bays: int = 0,
    ev_bays: int = 0,
    overstay_hourly_cents: int = 0,
    max_stay_hours: int = 12,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = require_text(code, what="car park code", max_len=20).upper()
    name = require_text(name, what="car park name", max_len=120)
    require_int_range(capacity, what="capacity", low=1, high=5000)
    require_int_range(accessible_bays, what="accessible bays", low=0, high=capacity)
    require_int_range(ev_bays, what="EV bays", low=0, high=capacity)
    if accessible_bays + ev_bays >= capacity:
        raise ValidationError(
            "accessible and EV bays leave no standard bays; raise the capacity"
        )
    require_int_range(daily_rate_cents, what="daily rate cents", low=0, high=100_000)
    require_int_range(
        overstay_hourly_cents, what="overstay hourly cents", low=0, high=100_000
    )
    require_int_range(max_stay_hours, what="max stay hours", low=1, high=24)
    with store.write():
        station = get_station(store, station_ref)
        if store.one("SELECT id FROM car_parks WHERE code = ?", (code,)):
            raise ConflictError(f"car park {code} already exists")
        park_id = store.execute(
            "INSERT INTO car_parks (code, station_id, name, capacity,"
            " accessible_bays, ev_bays, daily_rate_cents,"
            " overstay_hourly_cents, max_stay_hours, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
            (
                code,
                station["id"],
                name,
                capacity,
                accessible_bays,
                ev_bays,
                daily_rate_cents,
                overstay_hourly_cents,
                max_stay_hours,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "parking.park_add",
            "car_park",
            park_id,
            {"code": code, "station": station["code"]},
        )
        return _park_view(store, get_park(store, park_id), date.today())


def set_park_status(
    store: Store, actor: str | None, park_ref: str | int, *, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    if status not in ("open", "closed"):
        raise ValidationError("park status must be open or closed")
    with store.write():
        park = get_park(store, park_ref)
        if status == "closed":
            parked = store.one(
                "SELECT COUNT(*) AS n FROM parking_stays WHERE park_id = ?"
                " AND status = 'parked'",
                (park["id"],),
            )
            if parked and int(parked["n"]):
                raise ConflictError(
                    f"{park['code']} still has {parked['n']} car(s) in it"
                )
        store.execute(
            "UPDATE car_parks SET status = ? WHERE id = ?", (status, park["id"])
        )
        store.audit(
            actor,
            "parking.park_status",
            "car_park",
            park["id"],
            {"code": park["code"], "status": status},
        )
        return _park_view(store, get_park(store, int(park["id"])), date.today())


def list_parks(store: Store, *, on: date | None = None) -> list[dict[str, Any]]:
    on = on or date.today()
    rows = store.all("SELECT * FROM car_parks ORDER BY code")
    return [_park_view(store, r, on) for r in rows]


def _permit_view(row: dict[str, Any], on: date) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "park_id": row["park_id"],
        "vehicle_reg": row["vehicle_reg"],
        "holder": row["holder"],
        "kind": row["kind"],
        "from_on": row["from_on"],
        "to_on": row["to_on"],
        "fee_cents": row["fee_cents"],
        "fee": format_money(int(row["fee_cents"])),
        "status": row["status"],
        "valid_on": row["status"] == "active"
        and str(row["from_on"]) <= on.isoformat() <= str(row["to_on"]),
    }


def sell_permit(
    store: Store,
    actor: str | None,
    *,
    park_ref: str | int,
    vehicle_reg: str,
    holder: str,
    kind: str,
    from_on: date,
    to_on: date,
    fee_cents: int = 0,
    customer_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reg = normalize_reg(vehicle_reg)
    holder = require_text(holder, what="permit holder", max_len=120)
    if kind not in PERMIT_KINDS:
        raise ValidationError(f"permit kind must be one of {', '.join(PERMIT_KINDS)}")
    if to_on < from_on:
        raise ValidationError("a permit ends before it starts")
    require_int_range(fee_cents, what="permit fee cents", low=0, high=100_000_000)
    if fee_cents > 0 and customer_ref is None:
        raise ValidationError("a charged permit names the customer to invoice")
    on = on or from_on
    with store.write():
        park = get_park(store, park_ref)
        clash = store.one(
            "SELECT code FROM parking_permits WHERE park_id = ?"
            " AND vehicle_reg = ? AND status = 'active'"
            " AND from_on <= ? AND to_on >= ?",
            (park["id"], reg, to_on.isoformat(), from_on.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{reg} already holds permit {clash['code']} at {park['code']}"
                " over those dates"
            )
        customer_id = None
        if customer_ref is not None:
            customer_id = int(get_customer(store, customer_ref)["id"])
        code = next_code(store, "parking_permits", "PRM")
        permit_id = store.execute(
            "INSERT INTO parking_permits (code, park_id, vehicle_reg,"
            " holder, kind, from_on, to_on, fee_cents, customer_id,"
            " status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                park["id"],
                reg,
                holder,
                kind,
                from_on.isoformat(),
                to_on.isoformat(),
                fee_cents,
                customer_id,
                now_iso(),
            ),
        )
        invoice_code = None
        if fee_cents > 0:
            invoice = issue_charge_invoice(
                store,
                actor,
                customer_id=int(customer_id or 0),
                source_type="parking_permit",
                source_id=permit_id,
                description=(
                    f"{kind} parking permit {code} for {reg} at {park['code']}"
                ),
                amount_cents=fee_cents,
                on=on,
                due_on=on + timedelta(days=14),
            )
            invoice_code = invoice["code"]
        store.audit(
            actor,
            "parking.permit_sell",
            "parking_permit",
            permit_id,
            {"code": code, "vehicle_reg": reg, "invoice": invoice_code},
        )
        view = _permit_view(get_permit(store, permit_id), on)
        view["park"] = park["code"]
        view["invoice"] = invoice_code
        return view


def cancel_permit(
    store: Store, actor: str | None, permit_ref: str | int, *, on: date
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        permit = get_permit(store, permit_ref)
        check_transition("permit", str(permit["status"]), "cancelled", PERMIT_STATUSES)
        store.execute(
            "UPDATE parking_permits SET status = 'cancelled' WHERE id = ?",
            (permit["id"],),
        )
        store.audit(
            actor,
            "parking.permit_cancel",
            "parking_permit",
            permit["id"],
            {"code": permit["code"]},
        )
        return _permit_view(get_permit(store, int(permit["id"])), on)


def _valid_permit(
    store: Store, park_id: int, reg: str, on: date
) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM parking_permits WHERE park_id = ? AND vehicle_reg = ?"
        " AND status = 'active' AND from_on <= ? AND to_on >= ?"
        " ORDER BY id LIMIT 1",
        (park_id, reg, on.isoformat(), on.isoformat()),
    )


def _stay_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    park = get_park(store, int(row["park_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "park": park["code"],
        "vehicle_reg": row["vehicle_reg"],
        "stay_date": row["stay_date"],
        "bay_kind": row["bay_kind"],
        "entered_at": format_time(int(row["entered_minutes"])),
        "left_at": (
            format_time(int(row["left_minutes"]))
            if row["left_minutes"] is not None
            else None
        ),
        "permit": row["permit_code"],
        "status": row["status"],
        "fee_cents": row["fee_cents"],
        "fee": (
            format_money(int(row["fee_cents"]))
            if row["fee_cents"] is not None
            else None
        ),
        "overstay_hours": row["overstay_hours"],
    }


def enter(
    store: Store,
    actor: str | None,
    *,
    park_ref: str | int,
    vehicle_reg: str,
    on: date,
    entered_minutes: int,
    bay_kind: str = "standard",
    blue_badge: bool = False,
    electric: bool = False,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reg = normalize_reg(vehicle_reg)
    if bay_kind not in BAY_KINDS:
        raise ValidationError(f"bay kind must be one of {', '.join(BAY_KINDS)}")
    require_int_range(entered_minutes, what="entry time", low=0, high=1439)
    if bay_kind == "accessible" and not blue_badge:
        raise ValidationError("an accessible bay needs a blue badge")
    if bay_kind == "ev" and not electric:
        raise ValidationError("an EV bay is for a car that plugs in")
    with store.write():
        park = get_park(store, park_ref)
        if park["status"] != "open":
            raise ConflictError(f"{park['code']} is closed")
        already = store.one(
            "SELECT code, park_id FROM parking_stays WHERE vehicle_reg = ?"
            " AND status = 'parked'",
            (reg,),
        )
        if already is not None:
            raise ConflictError(f"{reg} is already parked on stay {already['code']}")
        capacity = _bay_capacity(park, bay_kind)
        taken = _parked_count(store, int(park["id"]), on, bay_kind)
        if taken >= capacity:
            raise ConflictError(
                f"{park['code']} has no {bay_kind} bays free"
                f" ({taken}/{capacity} taken)"
            )
        permit = _valid_permit(store, int(park["id"]), reg, on)
        code = next_code(store, "parking_stays", "STY")
        stay_id = store.execute(
            "INSERT INTO parking_stays (code, park_id, vehicle_reg,"
            " stay_date, bay_kind, entered_minutes, permit_code, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'parked', ?)",
            (
                code,
                park["id"],
                reg,
                on.isoformat(),
                bay_kind,
                entered_minutes,
                permit["code"] if permit else None,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "parking.enter",
            "parking_stay",
            stay_id,
            {"code": code, "vehicle_reg": reg, "park": park["code"]},
        )
        return _stay_view(store, get_stay(store, stay_id))


def leave(
    store: Store,
    actor: str | None,
    stay_ref: str | int,
    *,
    left_minutes: int,
    paid_cents: int,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(left_minutes, what="exit time", low=0, high=1439)
    require_int_range(paid_cents, what="paid cents", low=0, high=100_000_000)
    with store.write():
        stay = get_stay(store, stay_ref)
        check_transition("stay", str(stay["status"]), "left", STAY_STATUSES)
        if left_minutes <= int(stay["entered_minutes"]):
            raise ValidationError("a car leaves after it arrives")
        park = get_park(store, int(stay["park_id"]))
        minutes = left_minutes - int(stay["entered_minutes"])
        overstay = max(0, math.ceil(minutes / 60) - int(park["max_stay_hours"]))
        fee = 0 if stay["permit_code"] else int(park["daily_rate_cents"])
        fee += overstay * int(park["overstay_hourly_cents"])
        if paid_cents != fee:
            raise ConflictError(
                f"stay {stay['code']} owes {format_money(fee)}"
                f" (daily rate plus {overstay} overstay hour(s));"
                f" {format_money(paid_cents)} is not exact"
            )
        store.execute(
            "UPDATE parking_stays SET status = 'left', left_minutes = ?,"
            " fee_cents = ?, overstay_hours = ? WHERE id = ?",
            (left_minutes, fee, overstay, stay["id"]),
        )
        store.audit(
            actor,
            "parking.leave",
            "parking_stay",
            stay["id"],
            {"code": stay["code"], "fee_cents": fee},
        )
        return _stay_view(store, get_stay(store, int(stay["id"])))


def occupancy(store: Store, park_ref: str | int, *, on: date) -> dict[str, Any]:
    park = get_park(store, park_ref)
    bays = []
    for kind in BAY_KINDS:
        capacity = _bay_capacity(park, kind)
        taken = _parked_count(store, int(park["id"]), on, kind)
        bays.append(
            {
                "bay_kind": kind,
                "capacity": capacity,
                "taken": taken,
                "free": capacity - taken,
            }
        )
    stays = store.all(
        "SELECT * FROM parking_stays WHERE park_id = ? AND stay_date = ?"
        " ORDER BY entered_minutes, id",
        (park["id"], on.isoformat()),
    )
    return {
        "park": park["code"],
        "on": on.isoformat(),
        "bays": bays,
        "stays": [_stay_view(store, r) for r in stays],
        "revenue_cents": sum(int(r["fee_cents"] or 0) for r in stays),
    }


def parking_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    stays = store.all(
        "SELECT * FROM parking_stays WHERE stay_date BETWEEN ? AND ? ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    permits = store.all(
        "SELECT * FROM parking_permits WHERE from_on BETWEEN ? AND ? ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_bay: dict[str, int] = {}
    for row in stays:
        by_bay[str(row["bay_kind"])] = by_bay.get(str(row["bay_kind"]), 0) + 1
    revenue = sum(int(r["fee_cents"] or 0) for r in stays)
    permit_fees = sum(int(r["fee_cents"]) for r in permits if r["status"] == "active")
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "stays": len(stays),
        "permit_stays": sum(1 for r in stays if r["permit_code"]),
        "overstays": sum(1 for r in stays if int(r["overstay_hours"] or 0) > 0),
        "by_bay_kind": [{"bay_kind": k, "stays": n} for k, n in sorted(by_bay.items())],
        "stay_revenue_cents": revenue,
        "stay_revenue": format_money(revenue),
        "permits_sold": len(permits),
        "permit_fees_cents": permit_fees,
        "permit_fees": format_money(permit_fees),
        "still_parked": sum(1 for r in stays if r["status"] == "parked"),
    }
