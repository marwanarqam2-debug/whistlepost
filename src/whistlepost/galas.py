"""Gala weekends: the heritage railway's big set-piece events.

A gala is neither a timetable service nor a visiting-engine
agreement; it is the event that ties the railway together for a
weekend -- rostered engines, an intensive gala timetable, rover
tickets sold against a daily capacity, and the volunteer shifts
that staff it.  Rostered engines may be home stock from the
locomotive register or a visiting locomotive hired in for the
occasion; either way the engine is promised for agreed steaming
days inside the gala dates, may not be double-rostered to two
overlapping galas, and must still be fit -- papers in date, and
for a visitor insurance spanning its steaming days -- when the
gala is published and again when it starts.

The gala timetable is planned as section slots.  A slot needs its
engine rostered and steaming that day, a section that is not
closed, and a trailing load the engine can haul.  On a single-line
or token-block section no two slots may overlap at all; on double
track only same-direction slots clash.  An engine cannot be in
two places at once, and neither can a platform.

Rover products -- one-day, multi-day, family and evening tickets
-- carry a price, an optional concession price (never on a family
ticket, which is already the concession), and a capacity per day
counted in admissions, so a family ticket takes four places.
Sales are refused once any day of the ticket's validity is sold
out.  Refunds tier by notice before the gala starts; cancelling
the gala refunds every live sale in full.  Check-in issues the
wristband, once, inside the ticket's validity.

Shifts roster named people into gala roles.  Safety roles need
the matching competency in date; every shift obeys a twelve-hour
maximum day, twelve hours' rest either side, and the person's
weekly minutes cap.  Settlement sets net ticket revenue against
locomotive hire fees owed, paid and waived, and a gala cannot
close while a hire fee is still outstanding.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person, require_competency
from .errors import ConflictError, FitnessError, ValidationError
from .line import get_section, get_station
from .lookups import child_rows
from .mutations import check_transition, require_actor
from .stock import get_locomotive, locomotive_fitness
from .store import Store, get_record, next_code, now_iso, parse_stored_date
from .values import (
    format_money,
    format_time,
    require_choice,
    require_int_range,
    require_text,
)

GALA_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("published", "cancelled"),
    "published": ("running", "cancelled"),
    "running": ("closed",),
    "closed": (),
    "cancelled": (),
}
GALA_LIVE = ("draft", "published", "running")
PLANNING_STATUSES = ("draft", "published")
PRODUCT_KINDS = ("one_day", "multi_day", "family", "evening")
DIRECTIONS = ("up", "down")
COMPETENCY_ROLES = (
    "driver",
    "fireman",
    "guard",
    "signalman",
    "shunter",
    "ticket_inspector",
    "station_master",
)
GALA_ROLES = COMPETENCY_ROLES + (
    "platform_staff",
    "booking_office",
    "catering",
    "steward",
)
MAX_GALA_DAYS = 14
MAX_SHIFT_MINUTES = 12 * 60
MIN_REST_MINUTES = 12 * 60
FAMILY_ADMISSIONS = 4


def get_gala(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "galas", ref, "gala")


def get_slot(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "gala_slots", ref, "gala slot")


def get_product(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "gala_products", ref, "gala ticket product")


def get_sale(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "gala_sales", ref, "gala ticket sale")


def _gala_days(row: dict[str, Any]) -> list[date]:
    start, end = parse_stored_date(row["starts_on"]), parse_stored_date(row["ends_on"])
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _roster_rows(store: Store, gala_id: int) -> list[dict[str, Any]]:
    return child_rows(store, "gala_locomotives", "gala_id", gala_id, "id")


def _slot_rows(store: Store, gala_id: int) -> list[dict[str, Any]]:
    return child_rows(
        store, "gala_slots", "gala_id", gala_id, "slot_on, depart_min, id"
    )


def _product_rows(store: Store, gala_id: int) -> list[dict[str, Any]]:
    return child_rows(store, "gala_products", "gala_id", gala_id, "id")


def _sale_rows(store: Store, gala_id: int) -> list[dict[str, Any]]:
    return child_rows(store, "gala_sales", "gala_id", gala_id, "id")


def _shift_rows(store: Store, gala_id: int) -> list[dict[str, Any]]:
    return child_rows(
        store, "gala_shifts", "gala_id", gala_id, "shift_on, start_min, id"
    )


def _engine_label(store: Store, roster: dict[str, Any]) -> str:
    if roster["locomotive_id"] is not None:
        loco = get_locomotive(store, int(roster["locomotive_id"]))
        return str(loco["number"])
    visitor = get_record(
        store, "visiting_locomotives", int(roster["visiting_id"]), "visiting locomotive"
    )
    return str(visitor["loco_number"])


def _roster_problems(store: Store, roster: dict[str, Any]) -> list[str]:
    """Reasons a rostered engine may not steam its agreed days."""
    steaming_to = parse_stored_date(roster["steaming_to"])
    if roster["locomotive_id"] is not None:
        loco = get_locomotive(store, int(roster["locomotive_id"]))
        return [
            f"{loco['number']}: {reason}"
            for reason in locomotive_fitness(loco, steaming_to)
        ]
    visitor = get_record(
        store, "visiting_locomotives", int(roster["visiting_id"]), "visiting locomotive"
    )
    problems: list[str] = []
    if visitor["status"] not in ("agreed", "on_site"):
        problems.append(
            f"{visitor['loco_number']}: visit {visitor['code']} is"
            f" {visitor['status']}"
        )
    if visitor["kind"] == "steam":
        cert = visitor["boiler_cert_expires"]
        if cert is None or parse_stored_date(cert) < steaming_to:
            problems.append(
                f"{visitor['loco_number']}: boiler certificate does not"
                f" cover {roster['steaming_to']}"
            )
    if parse_stored_date(visitor["exam_due"]) < steaming_to:
        problems.append(
            f"{visitor['loco_number']}: exam overdue since {visitor['exam_due']}"
        )
    starts, expires = visitor["insurance_starts_on"], visitor["insurance_expires_on"]
    if (
        starts is None
        or parse_stored_date(starts) > parse_stored_date(roster["steaming_from"])
        or parse_stored_date(expires) < steaming_to
    ):
        problems.append(
            f"{visitor['loco_number']}: insurance does not span its"
            f" steaming days {roster['steaming_from']} to {roster['steaming_to']}"
        )
    return problems


def _require_planning(row: dict[str, Any], what: str) -> None:
    if row["status"] not in PLANNING_STATUSES:
        raise ConflictError(
            f"{row['code']} is {row['status']}; {what} is planned while"
            " the gala is draft or published"
        )


def _fee_outstanding(roster: dict[str, Any]) -> int:
    if roster["fee_status"] != "unpaid":
        return 0
    return int(roster["hire_fee_cents"]) - int(roster["fee_paid_cents"])


def _settlement(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    """Revenue by product against locomotive hire fees: the net position."""
    gala_id = int(row["id"])
    sales = _sale_rows(store, gala_id)
    by_product: list[dict[str, Any]] = []
    for product in _product_rows(store, gala_id):
        own = [s for s in sales if int(s["product_id"]) == int(product["id"])]
        gross = sum(int(s["total_cents"]) for s in own)
        refunds = sum(int(s["refunded_cents"]) for s in own)
        by_product.append(
            {
                "product": product["code"],
                "name": product["name"],
                "kind": product["kind"],
                "tickets_sold": sum(int(s["quantity"]) for s in own),
                "admissions_sold": sum(
                    int(s["quantity"]) * int(product["admissions_per_ticket"])
                    for s in own
                    if s["status"] != "refunded"
                ),
                "checked_in": sum(
                    int(s["quantity"]) for s in own if s["status"] == "checked_in"
                ),
                "gross_cents": gross,
                "refunds_cents": refunds,
                "net_cents": gross - refunds,
            }
        )
    hire_rows = [
        {
            "roster_id": r["id"],
            "engine": _engine_label(store, r),
            "steaming_from": r["steaming_from"],
            "steaming_to": r["steaming_to"],
            "hire_fee_cents": r["hire_fee_cents"],
            "fee_paid_cents": r["fee_paid_cents"],
            "fee_status": r["fee_status"],
            "outstanding_cents": _fee_outstanding(r),
        }
        for r in _roster_rows(store, gala_id)
        if r["status"] == "rostered" or int(r["hire_fee_cents"]) > 0
    ]
    gross = sum(int(p["gross_cents"]) for p in by_product)
    refunds = sum(int(p["refunds_cents"]) for p in by_product)
    net_revenue = gross - refunds
    fees_owed = sum(
        int(r["hire_fee_cents"]) for r in hire_rows if r["fee_status"] != "waived"
    )
    fees_paid = sum(int(r["fee_paid_cents"]) for r in hire_rows)
    fees_waived = sum(
        int(r["hire_fee_cents"]) - int(r["fee_paid_cents"])
        for r in hire_rows
        if r["fee_status"] == "waived"
    )
    outstanding = sum(int(r["outstanding_cents"]) for r in hire_rows)
    return {
        "code": row["code"],
        "status": row["status"],
        "by_product": by_product,
        "gross_revenue_cents": gross,
        "refunds_cents": refunds,
        "net_revenue_cents": net_revenue,
        "hire_fees": hire_rows,
        "hire_fees_owed_cents": fees_owed,
        "hire_fees_paid_cents": fees_paid,
        "hire_fees_waived_cents": fees_waived,
        "hire_fees_outstanding_cents": outstanding,
        "net_position_cents": net_revenue - fees_owed,
        "cash_position_cents": net_revenue - fees_paid,
        "settled": outstanding == 0,
    }


def _roster_view(store: Store, roster: dict[str, Any]) -> dict[str, Any]:
    visitor_code = None
    if roster["visiting_id"] is not None:
        visitor_code = get_record(
            store,
            "visiting_locomotives",
            int(roster["visiting_id"]),
            "visiting locomotive",
        )["code"]
    return {
        "roster_id": roster["id"],
        "engine": _engine_label(store, roster),
        "source": "visitor" if roster["visiting_id"] is not None else "home",
        "visit": visitor_code,
        "steaming_from": roster["steaming_from"],
        "steaming_to": roster["steaming_to"],
        "steaming_days": (
            parse_stored_date(roster["steaming_to"])
            - parse_stored_date(roster["steaming_from"])
        ).days
        + 1,
        "hire_fee_cents": roster["hire_fee_cents"],
        "fee_paid_cents": roster["fee_paid_cents"],
        "fee_status": roster["fee_status"],
        "fee_outstanding_cents": _fee_outstanding(roster),
        "status": roster["status"],
        "problems": _roster_problems(store, roster)
        if roster["status"] == "rostered"
        else [],
    }


def _slot_view(store: Store, slot: dict[str, Any]) -> dict[str, Any]:
    roster = store.one(
        "SELECT * FROM gala_locomotives WHERE id = ?", (slot["gala_loco_id"],)
    )
    section = get_section(store, int(slot["section_id"]))
    origin = None
    if slot["origin_station_id"] is not None:
        origin = get_station(store, int(slot["origin_station_id"]))["code"]
    return {
        "id": slot["id"],
        "code": slot["code"],
        "slot_on": slot["slot_on"],
        "departs": format_time(int(slot["depart_min"])),
        "arrives": format_time(int(slot["arrive_min"])),
        "direction": slot["direction"],
        "section": section["code"],
        "origin": origin,
        "platform": slot["platform"],
        "engine": _engine_label(store, roster or {}),
        "roster_id": slot["gala_loco_id"],
        "trailing_kg": slot["trailing_kg"],
        "status": slot["status"],
    }


def _sold_admissions(store: Store, product: dict[str, Any], day: date) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(quantity), 0) AS n FROM gala_sales"
        " WHERE product_id = ? AND status <> 'refunded'"
        " AND valid_from <= ? AND valid_to >= ?",
        (product["id"], day.isoformat(), day.isoformat()),
    )
    tickets = int(row["n"]) if row else 0
    return tickets * int(product["admissions_per_ticket"])


def _product_view(store: Store, product: dict[str, Any]) -> dict[str, Any]:
    gala = get_gala(store, int(product["gala_id"]))
    remaining = [
        int(product["capacity_per_day"]) - _sold_admissions(store, product, day)
        for day in _gala_days(gala)
    ]
    return {
        "id": product["id"],
        "code": product["code"],
        "name": product["name"],
        "kind": product["kind"],
        "validity_days": product["validity_days"],
        "admissions_per_ticket": product["admissions_per_ticket"],
        "price_cents": product["price_cents"],
        "price": format_money(int(product["price_cents"])),
        "concession_price_cents": product["concession_price_cents"],
        "capacity_per_day": product["capacity_per_day"],
        "min_remaining_admissions": min(remaining) if remaining else 0,
        "sold_out": bool(remaining) and min(remaining) <= 0,
        "status": product["status"],
    }


def _sale_view(store: Store, sale: dict[str, Any]) -> dict[str, Any]:
    product = get_product(store, int(sale["product_id"]))
    return {
        "id": sale["id"],
        "code": sale["code"],
        "product": product["code"],
        "buyer_name": sale["buyer_name"],
        "quantity": sale["quantity"],
        "concession": bool(sale["concession"]),
        "valid_from": sale["valid_from"],
        "valid_to": sale["valid_to"],
        "unit_price_cents": sale["unit_price_cents"],
        "total_cents": sale["total_cents"],
        "refunded_cents": sale["refunded_cents"],
        "refund_percent": sale["refund_percent"],
        "sold_on": sale["sold_on"],
        "checked_in_on": sale["checked_in_on"],
        "wristband_code": sale["wristband_code"],
        "status": sale["status"],
    }


def _shift_view(store: Store, shift: dict[str, Any]) -> dict[str, Any]:
    person = get_person(store, int(shift["person_id"]))
    station = None
    if shift["station_id"] is not None:
        station = get_station(store, int(shift["station_id"]))["code"]
    return {
        "shift_id": shift["id"],
        "person": person["code"],
        "person_name": person["name"],
        "role": shift["role"],
        "station": station,
        "shift_on": shift["shift_on"],
        "starts": format_time(int(shift["start_min"])),
        "ends": format_time(int(shift["end_min"])),
        "minutes": int(shift["end_min"]) - int(shift["start_min"]),
        "status": shift["status"],
    }


def _readiness(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    """Blockers and warnings between this gala and a safe start."""
    gala_id = int(row["id"])
    roster = [r for r in _roster_rows(store, gala_id) if r["status"] == "rostered"]
    slots = [s for s in _slot_rows(store, gala_id) if s["status"] == "planned"]
    products = [p for p in _product_rows(store, gala_id) if p["status"] == "on_sale"]
    shifts = [s for s in _shift_rows(store, gala_id) if s["status"] == "rostered"]
    blockers: list[str] = []
    warnings: list[str] = []
    if not roster:
        blockers.append("no locomotive is rostered")
    for entry in roster:
        blockers.extend(_roster_problems(store, entry))
    if not slots:
        blockers.append("no gala service is planned")
    if not products:
        blockers.append("no ticket product is on sale")
    for day in _gala_days(row):
        day_slots = [s for s in slots if parse_stored_date(s["slot_on"]) == day]
        if slots and not day_slots:
            blockers.append(f"no gala service planned on {day.isoformat()}")
        if day_slots:
            day_roles = {
                str(s["role"])
                for s in shifts
                if parse_stored_date(s["shift_on"]) == day
            }
            for role in ("driver", "guard"):
                if role not in day_roles:
                    blockers.append(f"no {role} shift rostered on {day.isoformat()}")
    slotted = {int(s["gala_loco_id"]) for s in slots}
    for entry in roster:
        if int(entry["id"]) not in slotted:
            warnings.append(
                f"{_engine_label(store, entry)} is rostered but has no slots"
            )
    for product in products:
        if _product_view(store, product)["sold_out"]:
            warnings.append(f"{product['code']} is sold out on at least one day")
    return {
        "code": row["code"],
        "status": row["status"],
        "ready": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "rostered_locomotives": len(roster),
        "planned_slots": len(slots),
        "products_on_sale": len(products),
        "rostered_shifts": len(shifts),
    }


def _gala_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    settlement = _settlement(store, row)
    gala_id = int(row["id"])
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "theme": row["theme"] or None,
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "gala_days": len(_gala_days(row)),
        "status": row["status"],
        "published_on": row["published_on"],
        "closed_on": row["closed_on"],
        "cancelled_on": row["cancelled_on"],
        "cancel_reason": row["cancel_reason"] or None,
        "days_until_start": (parse_stored_date(row["starts_on"]) - on).days,
        "rostered_locomotives": sum(
            1 for r in _roster_rows(store, gala_id) if r["status"] == "rostered"
        ),
        "planned_slots": sum(
            1 for s in _slot_rows(store, gala_id) if s["status"] == "planned"
        ),
        "products_on_sale": sum(
            1 for p in _product_rows(store, gala_id) if p["status"] == "on_sale"
        ),
        "tickets_sold": sum(
            int(s["quantity"])
            for s in _sale_rows(store, gala_id)
            if s["status"] != "refunded"
        ),
        "rostered_shifts": sum(
            1 for s in _shift_rows(store, gala_id) if s["status"] == "rostered"
        ),
        "net_revenue_cents": settlement["net_revenue_cents"],
        "hire_fees_outstanding_cents": settlement["hire_fees_outstanding_cents"],
        "net_position_cents": settlement["net_position_cents"],
        "settled": settlement["settled"],
    }


def _finish(
    store: Store,
    actor: str,
    action: str,
    gala_id: int,
    details: dict[str, Any],
    on: date,
) -> dict[str, Any]:
    """Audit a gala mutation and return its fresh view."""
    store.audit(actor, action, "gala", gala_id, details)
    return _gala_view(store, get_gala(store, gala_id), on)


def _roster_entry(store: Store, gala: dict[str, Any], roster_id: int) -> dict[str, Any]:
    row = store.one(
        "SELECT * FROM gala_locomotives WHERE id = ? AND gala_id = ?",
        (roster_id, gala["id"]),
    )
    if row is None:
        raise ValidationError(f"roster entry {roster_id} is not part of {gala['code']}")
    return row


def create_gala(
    store: Store,
    actor: str | None,
    *,
    name: str,
    starts_on: date,
    ends_on: date,
    theme: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    name = require_text(name, what="gala name", max_len=160)
    if ends_on < starts_on:
        raise ValidationError("the gala ends before it starts")
    if (ends_on - starts_on).days + 1 > MAX_GALA_DAYS:
        raise ValidationError(
            f"a gala runs at most {MAX_GALA_DAYS} days; a longer event"
            " is a season, not a gala"
        )
    if starts_on < on:
        raise ValidationError("a gala cannot be created to start in the past")
    with store.write():
        clash = store.one(
            "SELECT code, starts_on, ends_on FROM galas"
            " WHERE lower(name) = lower(?) AND status IN ('draft', 'published',"
            " 'running') AND starts_on <= ? AND ends_on >= ?",
            (name, ends_on.isoformat(), starts_on.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{name!r} already runs as {clash['code']}"
                f" ({clash['starts_on']} to {clash['ends_on']})"
            )
        code = next_code(store, "galas", "GAL")
        gala_id = store.execute(
            "INSERT INTO galas (code, name, theme, starts_on, ends_on,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, 'draft', ?)",
            (
                code,
                name,
                theme.strip(),
                starts_on.isoformat(),
                ends_on.isoformat(),
                now_iso(),
            ),
        )
        return _finish(
            store,
            actor,
            "gala.create",
            gala_id,
            {"code": code, "name": name, "starts_on": starts_on.isoformat()},
            on,
        )


def roster_locomotive(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    loco_ref: str | int | None = None,
    visitor_ref: str | int | None = None,
    steaming_from: date | None = None,
    steaming_to: date | None = None,
    hire_fee_cents: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Promise an engine -- home stock or a visitor -- to the gala."""
    actor = require_actor(actor)
    on = on or date.today()
    if (loco_ref is None) == (visitor_ref is None):
        raise ValidationError(
            "roster exactly one engine: a home locomotive or a visiting one"
        )
    if hire_fee_cents is not None:
        require_int_range(hire_fee_cents, what="hire fee", low=0, high=1_000_000_000)
    with store.write():
        row = get_gala(store, ref)
        _require_planning(row, "rostering locomotives")
        steaming_from = steaming_from or parse_stored_date(row["starts_on"])
        steaming_to = steaming_to or parse_stored_date(row["ends_on"])
        if steaming_to < steaming_from:
            raise ValidationError("the steaming days end before they start")
        if not (
            parse_stored_date(row["starts_on"]) <= steaming_from
            and steaming_to <= parse_stored_date(row["ends_on"])
        ):
            raise ValidationError(
                f"steaming days {steaming_from.isoformat()} to"
                f" {steaming_to.isoformat()} fall outside the gala"
                f" {row['starts_on']} to {row['ends_on']}"
            )
        locomotive_id: int | None = None
        visiting_id: int | None = None
        if loco_ref is not None:
            loco = get_locomotive(store, loco_ref)
            locomotive_id = int(loco["id"])
            label = str(loco["number"])
            default_fee = 0
        else:
            visitor = get_record(
                store, "visiting_locomotives", visitor_ref or "", "visiting locomotive"
            )
            visiting_id = int(visitor["id"])
            label = str(visitor["loco_number"])
            days = (steaming_to - steaming_from).days + 1
            default_fee = days * int(visitor["daily_hire_fee_cents"])
        engine_id = locomotive_id if locomotive_id is not None else visiting_id
        clash_query = (
            "SELECT g.code AS gala_code, gl.steaming_from, gl.steaming_to"
            " FROM gala_locomotives gl JOIN galas g ON g.id = gl.gala_id"
            " WHERE gl.locomotive_id = ? AND gl.status = 'rostered'"
            " AND g.status IN ('draft', 'published', 'running')"
            " AND gl.steaming_from <= ? AND gl.steaming_to >= ?"
            if locomotive_id is not None
            else "SELECT g.code AS gala_code, gl.steaming_from, gl.steaming_to"
            " FROM gala_locomotives gl JOIN galas g ON g.id = gl.gala_id"
            " WHERE gl.visiting_id = ? AND gl.status = 'rostered'"
            " AND g.status IN ('draft', 'published', 'running')"
            " AND gl.steaming_from <= ? AND gl.steaming_to >= ?"
        )
        clash = store.one(
            clash_query,
            (engine_id, steaming_to.isoformat(), steaming_from.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{label} is already rostered to {clash['gala_code']}"
                f" ({clash['steaming_from']} to {clash['steaming_to']});"
                " an engine cannot steam two galas at once"
            )
        fee = default_fee if hire_fee_cents is None else hire_fee_cents
        roster_id = store.execute(
            "INSERT INTO gala_locomotives (gala_id, locomotive_id,"
            " visiting_id, steaming_from, steaming_to, hire_fee_cents,"
            " fee_status, fee_settled_on, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'rostered', ?)",
            (
                row["id"],
                locomotive_id,
                visiting_id,
                steaming_from.isoformat(),
                steaming_to.isoformat(),
                fee,
                "paid" if fee == 0 else "unpaid",
                on.isoformat() if fee == 0 else None,
                now_iso(),
            ),
        )
        entry = _roster_entry(store, row, roster_id)
        problems = _roster_problems(store, entry)
        if problems:
            raise FitnessError(f"{label} cannot be rostered: {'; '.join(problems)}")
        view = _finish(
            store,
            actor,
            "gala.roster_locomotive",
            int(row["id"]),
            {"code": row["code"], "engine": label, "hire_fee_cents": fee},
            on,
        )
        view["locomotive"] = _roster_view(store, entry)
        return view


def withdraw_locomotive(
    store: Store,
    actor: str | None,
    ref: str | int,
    roster_id: int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Take an engine off the roster before it steams; its fee is waived."""
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="withdrawal reason", max_len=300)
    with store.write():
        row = get_gala(store, ref)
        _require_planning(row, "withdrawing locomotives")
        entry = _roster_entry(store, row, roster_id)
        if entry["status"] != "rostered":
            raise ConflictError(
                f"{_engine_label(store, entry)} is already withdrawn"
                f" from {row['code']}"
            )
        if on >= parse_stored_date(entry["steaming_from"]):
            raise ConflictError(
                f"{_engine_label(store, entry)} starts steaming"
                f" {entry['steaming_from']}; it cannot be withdrawn now"
            )
        planned = [
            s["code"]
            for s in _slot_rows(store, int(row["id"]))
            if int(s["gala_loco_id"]) == roster_id and s["status"] == "planned"
        ]
        if planned:
            raise ConflictError(
                f"{_engine_label(store, entry)} still has planned slots"
                f" {', '.join(str(c) for c in planned)}; cancel them first"
            )
        store.execute(
            "UPDATE gala_locomotives SET status = 'withdrawn',"
            " withdrawn_on = ?, withdraw_reason = ?,"
            " fee_status = CASE WHEN fee_status = 'unpaid'"
            " THEN 'waived' ELSE fee_status END,"
            " waive_reason = CASE WHEN fee_status = 'unpaid'"
            " THEN ? ELSE waive_reason END,"
            " fee_settled_on = CASE WHEN fee_status = 'unpaid'"
            " THEN ? ELSE fee_settled_on END WHERE id = ?",
            (on.isoformat(), reason, f"withdrawn: {reason}", on.isoformat(), roster_id),
        )
        view = _finish(
            store,
            actor,
            "gala.withdraw_locomotive",
            int(row["id"]),
            {"code": row["code"], "roster_id": roster_id, "reason": reason},
            on,
        )
        view["locomotive"] = _roster_view(store, _roster_entry(store, row, roster_id))
        return view


def pay_hire_fee(
    store: Store,
    actor: str | None,
    ref: str | int,
    roster_id: int,
    *,
    amount_cents: int,
    on: date | None = None,
) -> dict[str, Any]:
    """Pay a hire-fee instalment, never beyond what is owed."""
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(amount_cents, what="payment", low=1, high=1_000_000_000)
    with store.write():
        row = get_gala(store, ref)
        if row["status"] in ("closed", "cancelled"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        entry = _roster_entry(store, row, roster_id)
        outstanding = _fee_outstanding(entry)
        if outstanding <= 0:
            raise ConflictError(
                f"the hire fee for {_engine_label(store, entry)} is"
                f" {entry['fee_status']}; nothing is owed"
            )
        if amount_cents > outstanding:
            raise ConflictError(
                f"{_engine_label(store, entry)} is owed {outstanding} cents;"
                f" {amount_cents} overpays it"
            )
        paid = int(entry["fee_paid_cents"]) + amount_cents
        settled = paid == int(entry["hire_fee_cents"])
        store.execute(
            "UPDATE gala_locomotives SET fee_paid_cents = ?,"
            " fee_status = ?, fee_settled_on = ? WHERE id = ?",
            (
                paid,
                "paid" if settled else "unpaid",
                on.isoformat() if settled else None,
                roster_id,
            ),
        )
        view = _finish(
            store,
            actor,
            "gala.pay_hire_fee",
            int(row["id"]),
            {"code": row["code"], "roster_id": roster_id, "amount_cents": amount_cents},
            on,
        )
        view["locomotive"] = _roster_view(store, _roster_entry(store, row, roster_id))
        return view


def waive_hire_fee(
    store: Store,
    actor: str | None,
    ref: str | int,
    roster_id: int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Waive the unpaid balance of a hire fee, with the reason on record."""
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="waiver reason", max_len=300)
    with store.write():
        row = get_gala(store, ref)
        if row["status"] in ("closed", "cancelled"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        entry = _roster_entry(store, row, roster_id)
        if _fee_outstanding(entry) <= 0:
            raise ConflictError(
                f"the hire fee for {_engine_label(store, entry)} is"
                f" {entry['fee_status']}; there is nothing to waive"
            )
        store.execute(
            "UPDATE gala_locomotives SET fee_status = 'waived',"
            " waive_reason = ?, fee_settled_on = ? WHERE id = ?",
            (reason, on.isoformat(), roster_id),
        )
        view = _finish(
            store,
            actor,
            "gala.waive_hire_fee",
            int(row["id"]),
            {"code": row["code"], "roster_id": roster_id, "reason": reason},
            on,
        )
        view["locomotive"] = _roster_view(store, _roster_entry(store, row, roster_id))
        return view


def plan_slot(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    roster_id: int,
    section_ref: str | int,
    slot_on: date,
    depart_min: int,
    arrive_min: int,
    direction: str,
    origin_ref: str | int | None = None,
    platform: int | None = None,
    trailing_kg: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    """Plan one gala service over a section, conflicts refused."""
    actor = require_actor(actor)
    on = on or date.today()
    direction = require_choice(direction, DIRECTIONS, "direction")
    require_int_range(depart_min, what="departure minute", low=0, high=1439)
    require_int_range(arrive_min, what="arrival minute", low=1, high=1440)
    require_int_range(trailing_kg, what="trailing_kg", low=0, high=2_000_000)
    if arrive_min <= depart_min:
        raise ValidationError("the slot arrives before it departs")
    if (origin_ref is None) != (platform is None):
        raise ValidationError("a platform slot names both station and platform")
    if platform is not None:
        require_int_range(platform, what="platform", low=1, high=20)
    with store.write():
        row = get_gala(store, ref)
        _require_planning(row, "planning slots")
        if (
            not parse_stored_date(row["starts_on"])
            <= slot_on
            <= parse_stored_date(row["ends_on"])
        ):
            raise ValidationError(
                f"a gala slot runs between {row['starts_on']} and"
                f" {row['ends_on']}, not {slot_on.isoformat()}"
            )
        entry = _roster_entry(store, row, roster_id)
        label = _engine_label(store, entry)
        if entry["status"] != "rostered":
            raise ConflictError(f"{label} is withdrawn from {row['code']}")
        if (
            not parse_stored_date(entry["steaming_from"])
            <= slot_on
            <= parse_stored_date(entry["steaming_to"])
        ):
            raise ConflictError(
                f"{label} steams {entry['steaming_from']} to"
                f" {entry['steaming_to']}; it is not available"
                f" {slot_on.isoformat()}"
            )
        section = get_section(store, section_ref)
        if section["status"] == "closed":
            raise FitnessError(f"section {section['code']} is closed")
        if entry["locomotive_id"] is not None and trailing_kg:
            loco = get_locomotive(store, int(entry["locomotive_id"]))
            if trailing_kg > int(loco["max_trailing_kg"]):
                raise FitnessError(
                    f"{label} hauls at most {loco['max_trailing_kg']} kg;"
                    f" {trailing_kg} kg is beyond it"
                )
        origin_id: int | None = None
        if origin_ref is not None:
            origin = get_station(store, origin_ref)
            origin_id = int(origin["id"])
            if platform is not None and platform > int(origin["platforms"]):
                raise ValidationError(
                    f"{origin['code']} has {origin['platforms']} platforms;"
                    f" there is no platform {platform}"
                )
        overlaps = store.all(
            "SELECT gs.*, g.code AS gala_code FROM gala_slots gs"
            " JOIN galas g ON g.id = gs.gala_id"
            " WHERE gs.slot_on = ? AND gs.status = 'planned'"
            " AND g.status IN ('draft', 'published', 'running')"
            " AND gs.depart_min < ? AND gs.arrive_min > ?",
            (slot_on.isoformat(), arrive_min, depart_min),
        )
        single_line = section["track"] == "single" or bool(section["token_block"])
        for other in overlaps:
            if int(other["section_id"]) == int(section["id"]) and (
                single_line or other["direction"] == direction
            ):
                raise ConflictError(
                    f"section {section['code']} is occupied by"
                    f" {other['code']} ({other['gala_code']})"
                    f" {format_time(int(other['depart_min']))} to"
                    f" {format_time(int(other['arrive_min']))};"
                    " single-line slots may not overlap"
                    if single_line
                    else f"section {section['code']} already has a"
                    f" {direction} slot {other['code']}"
                    f" ({other['gala_code']}) at that time"
                )
            other_roster = store.one(
                "SELECT * FROM gala_locomotives WHERE id = ?",
                (other["gala_loco_id"],),
            )
            same_engine = other_roster is not None and (
                (
                    entry["locomotive_id"] is not None
                    and other_roster["locomotive_id"] == entry["locomotive_id"]
                )
                or (
                    entry["visiting_id"] is not None
                    and other_roster["visiting_id"] == entry["visiting_id"]
                )
            )
            if same_engine:
                raise ConflictError(
                    f"{label} is already running slot {other['code']}"
                    f" ({other['gala_code']}) at that time"
                )
            if (
                origin_id is not None
                and other["origin_station_id"] == origin_id
                and other["platform"] == platform
            ):
                raise ConflictError(
                    f"platform {platform} is occupied by slot"
                    f" {other['code']} ({other['gala_code']}) at that time"
                )
        code = next_code(store, "gala_slots", "GSL")
        slot_id = store.execute(
            "INSERT INTO gala_slots (code, gala_id, gala_loco_id,"
            " section_id, origin_station_id, platform, slot_on,"
            " depart_min, arrive_min, direction, trailing_kg, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " 'planned', ?)",
            (
                code,
                row["id"],
                roster_id,
                section["id"],
                origin_id,
                platform,
                slot_on.isoformat(),
                depart_min,
                arrive_min,
                direction,
                trailing_kg,
                now_iso(),
            ),
        )
        view = _finish(
            store,
            actor,
            "gala.plan_slot",
            int(row["id"]),
            {"code": row["code"], "slot": code, "section": section["code"]},
            on,
        )
        view["slot"] = _slot_view(store, get_slot(store, slot_id))
        return view


def cancel_slot(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        slot = get_slot(store, ref)
        gala = get_gala(store, int(slot["gala_id"]))
        if gala["status"] in ("closed", "cancelled"):
            raise ConflictError(f"{gala['code']} is {gala['status']}")
        if slot["status"] != "planned":
            raise ConflictError(f"{slot['code']} is already {slot['status']}")
        store.execute(
            "UPDATE gala_slots SET status = 'cancelled' WHERE id = ?", (slot["id"],)
        )
        view = _finish(
            store,
            actor,
            "gala.cancel_slot",
            int(gala["id"]),
            {"code": gala["code"], "slot": slot["code"]},
            on,
        )
        view["slot"] = _slot_view(store, get_slot(store, int(slot["id"])))
        return view


def add_product(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    name: str,
    kind: str,
    price_cents: int,
    capacity_per_day: int,
    validity_days: int | None = None,
    concession_price_cents: int | None = None,
    admissions_per_ticket: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Put a rover ticket product on sale for the gala."""
    actor = require_actor(actor)
    on = on or date.today()
    name = require_text(name, what="product name", max_len=120)
    kind = require_choice(kind, PRODUCT_KINDS, "product kind")
    require_int_range(price_cents, what="price", low=1, high=10_000_000)
    require_int_range(capacity_per_day, what="capacity per day", low=1, high=100_000)
    if concession_price_cents is not None:
        require_int_range(
            concession_price_cents, what="concession price", low=1, high=10_000_000
        )
        if concession_price_cents >= price_cents:
            raise ValidationError("a concession price must be below the full price")
        if kind == "family":
            raise ValidationError(
                "a family ticket carries no concession price;"
                " it is already the concession"
            )
    with store.write():
        row = get_gala(store, ref)
        _require_planning(row, "adding ticket products")
        gala_days = len(_gala_days(row))
        if validity_days is None:
            validity_days = gala_days if kind == "multi_day" else 1
        require_int_range(
            validity_days, what="validity days", low=1, high=MAX_GALA_DAYS
        )
        if kind in ("one_day", "evening") and validity_days != 1:
            raise ValidationError(f"a {kind} ticket is valid for one day")
        if kind == "multi_day" and validity_days < 2:
            raise ValidationError("a multi-day rover is valid for at least two days")
        if validity_days > gala_days:
            raise ValidationError(
                f"validity of {validity_days} days exceeds the" f" {gala_days}-day gala"
            )
        if admissions_per_ticket is None:
            admissions_per_ticket = FAMILY_ADMISSIONS if kind == "family" else 1
        require_int_range(
            admissions_per_ticket, what="admissions per ticket", low=1, high=12
        )
        if kind != "family" and admissions_per_ticket != 1:
            raise ValidationError("only a family ticket admits more than one person")
        duplicate = store.one(
            "SELECT code FROM gala_products WHERE gala_id = ?"
            " AND lower(name) = lower(?) AND status = 'on_sale'",
            (row["id"], name),
        )
        if duplicate is not None:
            raise ConflictError(
                f"{row['code']} already sells {name!r} as {duplicate['code']}"
            )
        code = next_code(store, "gala_products", "GPR")
        product_id = store.execute(
            "INSERT INTO gala_products (code, gala_id, name, kind,"
            " validity_days, admissions_per_ticket, price_cents,"
            " concession_price_cents, capacity_per_day, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'on_sale', ?)",
            (
                code,
                row["id"],
                name,
                kind,
                validity_days,
                admissions_per_ticket,
                price_cents,
                concession_price_cents,
                capacity_per_day,
                now_iso(),
            ),
        )
        view = _finish(
            store,
            actor,
            "gala.add_product",
            int(row["id"]),
            {"code": row["code"], "product": code, "kind": kind},
            on,
        )
        view["product"] = _product_view(store, get_product(store, product_id))
        return view


def withdraw_product(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Stop selling a product; tickets already sold stay valid."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        product = get_product(store, ref)
        gala = get_gala(store, int(product["gala_id"]))
        if gala["status"] in ("closed", "cancelled"):
            raise ConflictError(f"{gala['code']} is {gala['status']}")
        if product["status"] != "on_sale":
            raise ConflictError(f"{product['code']} is already withdrawn")
        store.execute(
            "UPDATE gala_products SET status = 'withdrawn' WHERE id = ?",
            (product["id"],),
        )
        view = _finish(
            store,
            actor,
            "gala.withdraw_product",
            int(gala["id"]),
            {"code": gala["code"], "product": product["code"]},
            on,
        )
        view["product"] = _product_view(store, get_product(store, int(product["id"])))
        return view


def sell_tickets(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    buyer_name: str,
    quantity: int = 1,
    concession: bool = False,
    valid_from: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Sell rover tickets against the product's daily capacity."""
    actor = require_actor(actor)
    on = on or date.today()
    buyer_name = require_text(buyer_name, what="buyer name", max_len=160)
    require_int_range(quantity, what="quantity", low=1, high=100)
    with store.write():
        product = get_product(store, ref)
        gala = get_gala(store, int(product["gala_id"]))
        if gala["status"] not in ("published", "running"):
            raise ConflictError(
                f"{gala['code']} is {gala['status']}; tickets sell once"
                " the gala is published"
            )
        if product["status"] != "on_sale":
            raise ConflictError(f"{product['code']} is withdrawn from sale")
        valid_from = valid_from or parse_stored_date(gala["starts_on"])
        valid_to = valid_from + timedelta(days=int(product["validity_days"]) - 1)
        if not (
            parse_stored_date(gala["starts_on"]) <= valid_from
            and valid_to <= parse_stored_date(gala["ends_on"])
        ):
            raise ValidationError(
                f"a {product['kind']} ticket from {valid_from.isoformat()}"
                f" runs to {valid_to.isoformat()}, outside the gala"
                f" {gala['starts_on']} to {gala['ends_on']}"
            )
        if on > valid_to:
            raise ValidationError(
                f"the ticket's validity ended {valid_to.isoformat()};"
                " it cannot be sold now"
            )
        if concession and product["concession_price_cents"] is None:
            raise ValidationError(
                f"{product['code']} has no concession price;"
                " concessions are not offered on it"
            )
        unit_price = int(
            product["concession_price_cents"] if concession else product["price_cents"]
        )
        admissions = quantity * int(product["admissions_per_ticket"])
        day = valid_from
        while day <= valid_to:
            sold = _sold_admissions(store, product, day)
            if sold + admissions > int(product["capacity_per_day"]):
                raise ConflictError(
                    f"{product['code']} is sold out on {day.isoformat()}:"
                    f" {sold} of {product['capacity_per_day']} admissions"
                    " already sold"
                )
            day += timedelta(days=1)
        code = next_code(store, "gala_sales", "GSA")
        sale_id = store.execute(
            "INSERT INTO gala_sales (code, gala_id, product_id, buyer_name,"
            " quantity, concession, valid_from, valid_to, unit_price_cents,"
            " total_cents, sold_on, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'sold', ?)",
            (
                code,
                gala["id"],
                product["id"],
                buyer_name,
                quantity,
                1 if concession else 0,
                valid_from.isoformat(),
                valid_to.isoformat(),
                unit_price,
                quantity * unit_price,
                on.isoformat(),
                now_iso(),
            ),
        )
        view = _finish(
            store,
            actor,
            "gala.sell",
            int(gala["id"]),
            {
                "code": gala["code"],
                "sale": code,
                "product": product["code"],
                "quantity": quantity,
            },
            on,
        )
        view["sale"] = _sale_view(store, get_sale(store, sale_id))
        return view


def refund_percent(notice_days: int) -> int:
    """Refund tier by whole days' notice before the gala starts."""
    if notice_days >= 28:
        return 100
    if notice_days >= 14:
        return 75
    if notice_days >= 7:
        return 50
    if notice_days >= 2:
        return 25
    return 0


def refund_sale(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Refund a sale at the tier its notice earns; capacity frees up."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, ref)
        gala = get_gala(store, int(sale["gala_id"]))
        if sale["status"] == "checked_in":
            raise ConflictError(
                f"{sale['code']} has been checked in; a used rover" " is not refunded"
            )
        if sale["status"] != "sold":
            raise ConflictError(f"{sale['code']} is already {sale['status']}")
        notice = (parse_stored_date(gala["starts_on"]) - on).days
        percent = refund_percent(notice)
        if percent == 0:
            raise ConflictError(
                f"{sale['code']} earns no refund {notice} days before"
                f" {gala['code']} starts; refunds end two days out"
            )
        refunded = int(sale["total_cents"]) * percent // 100
        store.execute(
            "UPDATE gala_sales SET status = 'refunded', refunded_cents = ?,"
            " refund_percent = ?, refunded_on = ? WHERE id = ?",
            (refunded, percent, on.isoformat(), sale["id"]),
        )
        view = _finish(
            store,
            actor,
            "gala.refund",
            int(gala["id"]),
            {
                "code": gala["code"],
                "sale": sale["code"],
                "percent": percent,
                "refunded_cents": refunded,
            },
            on,
        )
        view["sale"] = _sale_view(store, get_sale(store, int(sale["id"])))
        view["notice_days"] = notice
        return view


def check_in(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Admit the buyer and issue the wristband, once, in validity."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, ref)
        gala = get_gala(store, int(sale["gala_id"]))
        if gala["status"] not in ("published", "running"):
            raise ConflictError(f"{gala['code']} is {gala['status']}")
        if sale["status"] == "checked_in":
            raise ConflictError(
                f"{sale['code']} was checked in on {sale['checked_in_on']}"
                f" with wristband {sale['wristband_code']}"
            )
        if sale["status"] != "sold":
            raise ConflictError(f"{sale['code']} is {sale['status']}")
        if (
            not parse_stored_date(sale["valid_from"])
            <= on
            <= parse_stored_date(sale["valid_to"])
        ):
            raise ConflictError(
                f"{sale['code']} is valid {sale['valid_from']} to"
                f" {sale['valid_to']}, not {on.isoformat()}"
            )
        wristband = f"WB-{sale['code']}"
        store.execute(
            "UPDATE gala_sales SET status = 'checked_in', checked_in_on = ?,"
            " wristband_code = ? WHERE id = ?",
            (on.isoformat(), wristband, sale["id"]),
        )
        view = _finish(
            store,
            actor,
            "gala.check_in",
            int(gala["id"]),
            {"code": gala["code"], "sale": sale["code"], "wristband": wristband},
            on,
        )
        view["sale"] = _sale_view(store, get_sale(store, int(sale["id"])))
        return view


def roster_shift(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    person_ref: str | int,
    role: str,
    shift_on: date,
    start_min: int,
    end_min: int,
    station_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Roster a person into a gala role, rest and weekly caps obeyed."""
    actor = require_actor(actor)
    on = on or date.today()
    role = require_choice(role, GALA_ROLES, "gala role")
    require_int_range(start_min, what="shift start minute", low=0, high=1439)
    require_int_range(end_min, what="shift end minute", low=1, high=1440)
    if end_min <= start_min:
        raise ValidationError("the shift ends before it starts")
    minutes = end_min - start_min
    if minutes > MAX_SHIFT_MINUTES:
        raise ValidationError(
            f"a gala shift runs at most {MAX_SHIFT_MINUTES // 60} hours;"
            f" {minutes // 60}h{minutes % 60:02d}m is too long"
        )
    with store.write():
        row = get_gala(store, ref)
        if row["status"] not in ("draft", "published", "running"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        if (
            not parse_stored_date(row["starts_on"])
            <= shift_on
            <= parse_stored_date(row["ends_on"])
        ):
            raise ValidationError(
                f"a gala shift falls between {row['starts_on']} and"
                f" {row['ends_on']}, not {shift_on.isoformat()}"
            )
        person = get_person(store, person_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is {person['status']}, not active")
        if role in COMPETENCY_ROLES:
            require_competency(store, person, role, shift_on)
        station_id: int | None = None
        if station_ref is not None:
            station_id = int(get_station(store, station_ref)["id"])
        existing = store.all(
            "SELECT gs.*, g.code AS gala_code FROM gala_shifts gs"
            " JOIN galas g ON g.id = gs.gala_id"
            " WHERE gs.person_id = ? AND gs.status = 'rostered'"
            " AND g.status IN ('draft', 'published', 'running')",
            (person["id"],),
        )
        new_start = shift_on.toordinal() * 1440 + start_min
        new_end = shift_on.toordinal() * 1440 + end_min
        day_minutes = 0
        week_start = shift_on - timedelta(days=shift_on.weekday())
        week_minutes = 0
        for other in existing:
            other_day = parse_stored_date(other["shift_on"])
            other_start = other_day.toordinal() * 1440 + int(other["start_min"])
            other_end = other_day.toordinal() * 1440 + int(other["end_min"])
            if other_start < new_end and new_start < other_end:
                raise ConflictError(
                    f"{person['code']} already works {other['role']}"
                    f" for {other['gala_code']} on {other['shift_on']}"
                    f" {format_time(int(other['start_min']))} to"
                    f" {format_time(int(other['end_min']))}"
                )
            gap = (
                new_start - other_end
                if other_end <= new_start
                else other_start - new_end
            )
            if gap < MIN_REST_MINUTES:
                raise ConflictError(
                    f"{person['code']} needs {MIN_REST_MINUTES // 60} hours'"
                    f" rest between shifts; the {other['role']} shift for"
                    f" {other['gala_code']} on {other['shift_on']} leaves"
                    f" only {gap // 60}h{gap % 60:02d}m"
                )
            if other_day == shift_on:
                day_minutes += int(other["end_min"]) - int(other["start_min"])
            if week_start <= other_day <= week_start + timedelta(days=6):
                week_minutes += int(other["end_min"]) - int(other["start_min"])
        if day_minutes + minutes > MAX_SHIFT_MINUTES:
            raise ConflictError(
                f"{person['code']} would work over {MAX_SHIFT_MINUTES // 60}"
                f" hours on {shift_on.isoformat()}"
            )
        weekly_cap = int(person["max_weekly_minutes"])
        if week_minutes + minutes > weekly_cap:
            raise ConflictError(
                f"{person['code']} would exceed their weekly cap of"
                f" {weekly_cap // 60} hours in the week of"
                f" {week_start.isoformat()}"
            )
        shift_id = store.execute(
            "INSERT INTO gala_shifts (gala_id, person_id, station_id, role,"
            " shift_on, start_min, end_min, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'rostered', ?)",
            (
                row["id"],
                person["id"],
                station_id,
                role,
                shift_on.isoformat(),
                start_min,
                end_min,
                now_iso(),
            ),
        )
        view = _finish(
            store,
            actor,
            "gala.roster_shift",
            int(row["id"]),
            {
                "code": row["code"],
                "person": person["code"],
                "role": role,
                "shift_on": shift_on.isoformat(),
            },
            on,
        )
        shift = store.one("SELECT * FROM gala_shifts WHERE id = ?", (shift_id,))
        view["shift"] = _shift_view(store, shift or {})
        return view


def cancel_shift(
    store: Store,
    actor: str | None,
    ref: str | int,
    shift_id: int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_gala(store, ref)
        if row["status"] in ("closed", "cancelled"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        shift = store.one(
            "SELECT * FROM gala_shifts WHERE id = ? AND gala_id = ?",
            (shift_id, row["id"]),
        )
        if shift is None:
            raise ValidationError(f"shift {shift_id} is not part of {row['code']}")
        if shift["status"] != "rostered":
            raise ConflictError(f"shift {shift_id} is already cancelled")
        store.execute(
            "UPDATE gala_shifts SET status = 'cancelled' WHERE id = ?", (shift_id,)
        )
        view = _finish(
            store,
            actor,
            "gala.cancel_shift",
            int(row["id"]),
            {"code": row["code"], "shift_id": shift_id},
            on,
        )
        updated = store.one("SELECT * FROM gala_shifts WHERE id = ?", (shift_id,))
        view["shift"] = _shift_view(store, updated or {})
        return view


def publish(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Publish the gala: an engine rostered and a service planned."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_gala(store, ref)
        check_transition("gala", row["status"], "published", GALA_STATUSES)
        roster = [
            r for r in _roster_rows(store, int(row["id"])) if r["status"] == "rostered"
        ]
        if not roster:
            raise ConflictError(
                f"{row['code']} cannot publish with no locomotive rostered"
            )
        slots = [
            s for s in _slot_rows(store, int(row["id"])) if s["status"] == "planned"
        ]
        if not slots:
            raise ConflictError(
                f"{row['code']} cannot publish with no gala service planned"
            )
        problems = [p for entry in roster for p in _roster_problems(store, entry)]
        if problems:
            raise FitnessError(f"{row['code']} cannot publish: {'; '.join(problems)}")
        store.execute(
            "UPDATE galas SET status = 'published', published_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        return _finish(
            store, actor, "gala.publish", int(row["id"]), {"code": row["code"]}, on
        )


def start(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Open the gates: published, in dates, and readiness blockers clear."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_gala(store, ref)
        check_transition("gala", row["status"], "running", GALA_STATUSES)
        if (
            not parse_stored_date(row["starts_on"])
            <= on
            <= parse_stored_date(row["ends_on"])
        ):
            raise ConflictError(
                f"{row['code']} runs {row['starts_on']} to {row['ends_on']};"
                f" it cannot start {on.isoformat()}"
            )
        readiness = _readiness(store, row)
        if readiness["blockers"]:
            raise ConflictError(
                f"{row['code']} is not ready to start:"
                f" {'; '.join(str(b) for b in readiness['blockers'])}"
            )
        store.execute("UPDATE galas SET status = 'running' WHERE id = ?", (row["id"],))
        return _finish(
            store, actor, "gala.start", int(row["id"]), {"code": row["code"]}, on
        )


def close(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Close the books once the gala is over and every fee is settled."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_gala(store, ref)
        check_transition("gala", row["status"], "closed", GALA_STATUSES)
        if on <= parse_stored_date(row["ends_on"]):
            raise ConflictError(
                f"{row['code']} runs until {row['ends_on']}; it closes"
                " after the last gala day"
            )
        settlement = _settlement(store, row)
        if not settlement["settled"]:
            owed = [
                f"{r['engine']} ({r['outstanding_cents']} cents)"
                for r in settlement["hire_fees"]
                if int(r["outstanding_cents"]) > 0
            ]
            raise ConflictError(
                f"{row['code']} cannot close unsettled: hire fees still"
                f" owed to {', '.join(owed)}; pay or waive them first"
            )
        store.execute(
            "UPDATE galas SET status = 'closed', closed_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        view = _finish(
            store, actor, "gala.close", int(row["id"]), {"code": row["code"]}, on
        )
        view["settlement"] = _settlement(store, get_gala(store, int(row["id"])))
        return view


def cancel(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Cancel before the gates open: buyers refunded in full."""
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="cancellation reason", max_len=300)
    with store.write():
        row = get_gala(store, ref)
        check_transition("gala", row["status"], "cancelled", GALA_STATUSES)
        refunded = 0
        for sale in _sale_rows(store, int(row["id"])):
            if sale["status"] in ("sold", "checked_in"):
                refunded += int(sale["total_cents"])
                store.execute(
                    "UPDATE gala_sales SET status = 'refunded',"
                    " refunded_cents = total_cents, refund_percent = 100,"
                    " refunded_on = ? WHERE id = ?",
                    (on.isoformat(), sale["id"]),
                )
        store.execute(
            "UPDATE gala_slots SET status = 'cancelled'"
            " WHERE gala_id = ? AND status = 'planned'",
            (row["id"],),
        )
        store.execute(
            "UPDATE gala_shifts SET status = 'cancelled'"
            " WHERE gala_id = ? AND status = 'rostered'",
            (row["id"],),
        )
        store.execute(
            "UPDATE gala_locomotives SET fee_status = 'waived',"
            " waive_reason = 'gala cancelled', fee_settled_on = ?"
            " WHERE gala_id = ? AND fee_status = 'unpaid'",
            (on.isoformat(), row["id"]),
        )
        store.execute(
            "UPDATE galas SET status = 'cancelled', cancelled_on = ?,"
            " cancel_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        view = _finish(
            store,
            actor,
            "gala.cancel",
            int(row["id"]),
            {"code": row["code"], "reason": reason, "refunded_cents": refunded},
            on,
        )
        view["refunded_cents"] = refunded
        return view


def list_galas(
    store: Store,
    *,
    status: str | None = None,
    theme: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, tuple(GALA_STATUSES), "status")
    sql = "SELECT * FROM galas WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if theme is not None:
        sql += " AND lower(theme) LIKE lower(?)"
        params.append(f"%{theme}%")
    sql += " ORDER BY starts_on, id"
    return [_gala_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_gala(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_gala(store, ref)
    gala_id = int(row["id"])
    view = _gala_view(store, row, on)
    view["locomotives"] = [_roster_view(store, r) for r in _roster_rows(store, gala_id)]
    view["slots"] = [_slot_view(store, s) for s in _slot_rows(store, gala_id)]
    view["products"] = [_product_view(store, p) for p in _product_rows(store, gala_id)]
    view["sales"] = [_sale_view(store, s) for s in _sale_rows(store, gala_id)]
    view["shifts"] = [_shift_view(store, s) for s in _shift_rows(store, gala_id)]
    view["readiness"] = _readiness(store, row)
    view["settlement"] = _settlement(store, row)
    return view


def readiness(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    result = _readiness(store, get_gala(store, ref))
    result["on"] = on.isoformat()
    return result


def settlement(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    result = _settlement(store, get_gala(store, ref))
    result["on"] = on.isoformat()
    return result


def _all_rows(store: Store) -> list[dict[str, Any]]:
    return store.all("SELECT * FROM galas ORDER BY starts_on, id")


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    rows = _all_rows(store)
    views = [_gala_view(store, r, on) for r in rows]
    return {
        "on": on.isoformat(),
        "drafts_starting_within_month": [
            {
                "code": v["code"],
                "starts_on": v["starts_on"],
                "blockers": _readiness(store, r)["blockers"],
            }
            for r, v in zip(rows, views, strict=True)
            if v["status"] == "draft" and 0 <= int(v["days_until_start"]) <= 30
        ],
        "published_not_ready": [
            v["code"]
            for r, v in zip(rows, views, strict=True)
            if v["status"] == "published" and _readiness(store, r)["blockers"]
        ],
        "starting_within_week": [
            v["code"]
            for v in views
            if v["status"] == "published" and 0 <= int(v["days_until_start"]) <= 7
        ],
        "running_past_end": [
            v["code"]
            for r, v in zip(rows, views, strict=True)
            if v["status"] == "running" and parse_stored_date(r["ends_on"]) < on
        ],
        "fees_outstanding": [
            {
                "code": v["code"],
                "outstanding_cents": v["hire_fees_outstanding_cents"],
            }
            for v in views
            if v["status"] in GALA_LIVE and int(v["hire_fees_outstanding_cents"]) > 0
        ],
        "sold_out_products": [
            p["code"]
            for r in rows
            if r["status"] in ("published", "running")
            for p in _product_rows(store, int(r["id"]))
            if p["status"] == "on_sale" and _product_view(store, p)["sold_out"]
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    rows = _all_rows(store)
    views = [_gala_view(store, r, on) for r in rows]
    by_status: dict[str, int] = {}
    for view in views:
        by_status[str(view["status"])] = by_status.get(str(view["status"]), 0) + 1
    settlements = [_settlement(store, r) for r in rows]
    return {
        "on": on.isoformat(),
        "galas": len(views),
        "by_status": by_status,
        "tickets_sold": sum(int(v["tickets_sold"]) for v in views),
        "gross_revenue_cents": sum(int(s["gross_revenue_cents"]) for s in settlements),
        "refunds_cents": sum(int(s["refunds_cents"]) for s in settlements),
        "net_revenue_cents": sum(int(s["net_revenue_cents"]) for s in settlements),
        "hire_fees_owed_cents": sum(
            int(s["hire_fees_owed_cents"]) for s in settlements
        ),
        "hire_fees_outstanding_cents": sum(
            int(s["hire_fees_outstanding_cents"]) for s in settlements
        ),
        "net_position_cents": sum(int(s["net_position_cents"]) for s in settlements),
        "next_gala": next(
            (
                v["code"]
                for v in views
                if v["status"] in ("draft", "published")
                and int(v["days_until_start"]) >= 0
            ),
            None,
        ),
        "due": due_list(store, on=on),
    }
