"""Visiting locomotives: other railways' engines hired in for galas.

A visitor is not home stock and never joins the locomotive register:
its identity, boiler certificate or diesel exam, insurance and hire
terms live on the visit agreement, because the engine goes home when
the gala ends.  That separates a visit from a plain locomotive hire:
the agreement carries the whole apparatus of receiving a stranger's
engine safely.  Insurance must span arrival to departure and the
deposit must be in hand before it may arrive.  Transport is booked
as movements -- under its own power (papers and cover in date for
the move), on a low-loader rated to carry its weight, or as rail
freight under a consignment reference.

Route availability is assessed section by section.  Sections carry
no weight limit, so the assessing engineer records the section's
axle limit and a gauging verdict for this engine; it may traverse a
section only where its axle load is within that limit, gauging did
not fail, and the section is not closed.  A restricted gauging
carries a speed cap, and permitted speed never exceeds the section
limit, the engine's maximum, or a steep-gradient cap.  An overall
gauging check by a fitter must pass before the first running day,
and that day needs a home pilot -- driver or fireman, competency
running to departure -- riding while the visiting crew learn the road.

Money is integer cents.  Each running day charges the daily hire fee
plus coal and water recharged at the agreed rates; the invoice adds
transport and the railway's share of damage.  Damage carries a
liability split, the owner must be notified before departure, and
settlement waits for actual costs.  Extending re-checks insurance
and pilot cover; leaving early still pays any shortfall against the
agreed minimum running days.  Cancelling before arrival charges by
notice -- sixty days or more free, then a tenth, a quarter, a half,
three quarters inside a week -- with booked transport always
payable.  Instalments pay against the amount due, never beyond it.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person, require_competency
from .errors import ConflictError, FitnessError, ValidationError
from .line import get_section
from .lookups import child_rows, person_code
from .mutations import require_actor
from .store import Store, get_record, next_code, now_iso, parse_stored_date
from .values import (
    format_money,
    format_tonnes,
    require_choice,
    require_int_range,
    require_text,
)

KINDS = ("steam", "diesel")
TRANSPORT_MODES = ("own_power", "low_loader", "rail_freight")
VISIT_STATUSES = ("agreed", "on_site", "departed", "settled", "cancelled")
VISIT_LIVE = ("agreed", "on_site")
DIRECTIONS = ("inbound", "outbound")
GAUGING_RESULTS = ("passed", "failed")
CLEARANCE_GAUGING = ("passed", "restricted", "failed")
PILOT_ROLES = ("driver", "fireman")
LIABILITIES = ("railway", "owner", "shared")
DAMAGE_STATUSES = ("reported", "notified", "resolved")
PAYMENT_METHODS = ("cash", "card", "transfer", "cheque")
MIN_COVER_CENTS = 5_000_000
DEFAULT_COAL_RATE_CENTS_PER_KG = 50
DEFAULT_WATER_RATE_CENTS_PER_KL = 300
STEEP_GRADIENT_DENOMINATOR = 50
STEEP_GRADIENT_CAP_KMH = 25


def get_visit(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "visiting_locomotives", ref, "visiting locomotive")


def get_damage(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "visiting_damage", ref, "damage report")


def _axle_load_kg(row: dict[str, Any]) -> int:
    return -(-int(row["weight_kg"]) // int(row["axle_count"]))


def _cert_problems(row: dict[str, Any], on: date) -> list[str]:
    """Reasons the engine's own papers do not cover ``on``."""
    problems: list[str] = []
    if row["kind"] == "steam":
        cert = row["boiler_cert_expires"]
        if cert is None:
            problems.append("no boiler certificate recorded")
        elif parse_stored_date(cert) < on:
            problems.append(f"boiler certificate expired {cert}")
    if parse_stored_date(row["exam_due"]) < on:
        problems.append(f"exam overdue since {row['exam_due']}")
    return problems


def _insurance_spans(row: dict[str, Any], start: date, end: date) -> bool:
    return row["insurance_starts_on"] is not None and (
        parse_stored_date(row["insurance_starts_on"]) <= start
        and parse_stored_date(row["insurance_expires_on"]) >= end
    )


def _require_insurance(row: dict[str, Any]) -> None:
    if row["insurance_starts_on"] is None:
        raise ConflictError(
            f"{row['code']} has no insurance recorded; cover must span"
            f" {row['arrival_on']} to {row['departure_on']}"
        )
    if not _insurance_spans(
        row,
        parse_stored_date(row["arrival_on"]),
        parse_stored_date(row["departure_on"]),
    ):
        raise ConflictError(
            f"insurance for {row['code']} runs {row['insurance_starts_on']}"
            f" to {row['insurance_expires_on']}; it must span the visit"
            f" {row['arrival_on']} to {row['departure_on']}"
        )


def _movements(store: Store, visit_id: int) -> list[dict[str, Any]]:
    return child_rows(store, "visiting_movements", "visit_id", visit_id, "id")


def _running_days(store: Store, visit_id: int) -> list[dict[str, Any]]:
    return child_rows(
        store, "visiting_running_days", "visit_id", visit_id, "run_on, id"
    )


def _damage_rows(store: Store, visit_id: int) -> list[dict[str, Any]]:
    return child_rows(store, "visiting_damage", "visit_id", visit_id, "id")


def _live_movement(
    store: Store, visit_id: int, direction: str
) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM visiting_movements WHERE visit_id = ?"
        " AND direction = ? AND status <> 'cancelled'",
        (visit_id, direction),
    )


def _live_visit(store: Store, ref: str | int) -> dict[str, Any]:
    row = get_visit(store, ref)
    if row["status"] not in VISIT_LIVE:
        raise ConflictError(f"{row['code']} is {row['status']}")
    return row


def _railway_share_cents(damage: dict[str, Any]) -> int:
    cost = damage["actual_cost_cents"]
    if cost is None:
        cost = damage["estimated_cost_cents"]
    return -(-int(cost) * int(damage["railway_share_percent"]) // 100)


def _transport_cents(store: Store, visit_id: int) -> int:
    return sum(
        int(m["cost_cents"])
        for m in _movements(store, visit_id)
        if m["status"] != "cancelled"
    )


def _invoice(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    """The settlement summary: what the visit costs, by ingredient."""
    days = _running_days(store, int(row["id"]))
    hire = sum(int(d["hire_fee_cents"]) for d in days)
    coal = sum(int(d["coal_cents"]) for d in days)
    water = sum(int(d["water_cents"]) for d in days)
    transport = _transport_cents(store, int(row["id"]))
    damage = sum(_railway_share_cents(d) for d in _damage_rows(store, int(row["id"])))
    shortfall_days = (
        max(0, int(row["min_running_days"]) - len(days))
        if row["status"] in ("departed", "settled")
        else 0
    )
    shortfall = shortfall_days * int(row["daily_hire_fee_cents"])
    estimated_hire = int(row["planned_running_days"]) * int(row["daily_hire_fee_cents"])
    total = hire + shortfall + transport + coal + water + damage
    estimated_total = estimated_hire + transport + damage
    paid = int(row["paid_cents"])
    if row["status"] == "cancelled":
        due = int(row["cancellation_fee_cents"] or 0)
    elif row["status"] in ("departed", "settled"):
        due = total
    else:
        due = max(int(row["deposit_cents"]), estimated_total + coal + water)
    return {
        "running_days": len(days),
        "planned_running_days": row["planned_running_days"],
        "min_running_days": row["min_running_days"],
        "shortfall_days": shortfall_days,
        "hire_cents": hire,
        "shortfall_cents": shortfall,
        "transport_cents": transport,
        "coal_cents": coal,
        "water_cents": water,
        "damage_railway_cents": damage,
        "estimated_hire_cents": estimated_hire,
        "estimated_total_cents": estimated_total,
        "total_cents": total,
        "total": format_money(total),
        "cancellation_fee_cents": row["cancellation_fee_cents"],
        "deposit_cents": row["deposit_cents"],
        "paid_cents": paid,
        "amount_due_cents": due,
        "balance_cents": max(0, due - paid),
        "refund_due_cents": (
            max(0, paid - due)
            if row["status"] in ("departed", "settled", "cancelled")
            else 0
        ),
    }


def _clearance_view(
    store: Store, visit: dict[str, Any], row: dict[str, Any]
) -> dict[str, Any]:
    section = get_section(store, int(row["section_id"]))
    axle_load = _axle_load_kg(visit)
    reasons: list[str] = []
    if row["gauging"] == "failed":
        reasons.append("gauging failed")
    if axle_load > int(row["section_axle_limit_kg"]):
        reasons.append(
            f"axle load {format_tonnes(axle_load)} over the section limit"
            f" {format_tonnes(int(row['section_axle_limit_kg']))}"
        )
    if section["status"] == "closed":
        reasons.append(f"section {section['code']} is closed")
    speed = min(int(section["speed_limit_kmh"]), int(visit["max_speed_kmh"]))
    if row["speed_cap_kmh"] is not None:
        speed = min(speed, int(row["speed_cap_kmh"]))
    gradient = int(section["gradient_denominator"])
    if 0 < gradient < STEEP_GRADIENT_DENOMINATOR:
        speed = min(speed, STEEP_GRADIENT_CAP_KMH)
    return {
        "section": section["code"],
        "section_status": section["status"],
        "gradient": gradient,
        "section_axle_limit_kg": row["section_axle_limit_kg"],
        "axle_load_kg": axle_load,
        "gauging": row["gauging"],
        "speed_cap_kmh": row["speed_cap_kmh"],
        "permitted": not reasons,
        "permitted_speed_kmh": speed if not reasons else None,
        "refusal_reasons": reasons,
        "assessed_by": get_person(store, int(row["assessed_by_id"]))["code"],
        "assessed_on": row["assessed_on"],
        "notes": row["notes"] or None,
    }


def _clearances(store: Store, visit: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        _clearance_view(store, visit, r)
        for r in child_rows(
            store, "visiting_clearances", "visit_id", int(visit["id"]), "id"
        )
    ]


def _movement_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "direction": row["direction"],
        "mode": row["mode"],
        "movement_on": row["movement_on"],
        "carrier": row["carrier"] or None,
        "reference": row["reference"] or None,
        "capacity_kg": row["capacity_kg"],
        "cost_cents": row["cost_cents"],
        "status": row["status"],
    }


def _damage_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "visit": get_visit(store, int(row["visit_id"]))["code"],
        "occurred_on": row["occurred_on"],
        "description": row["description"],
        "liability": row["liability"],
        "railway_share_percent": row["railway_share_percent"],
        "estimated_cost_cents": row["estimated_cost_cents"],
        "actual_cost_cents": row["actual_cost_cents"],
        "railway_share_cents": _railway_share_cents(row),
        "owner_notified_on": row["owner_notified_on"],
        "resolved_on": row["resolved_on"],
        "status": row["status"],
    }


def _running_day_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    pilot = None
    if row.get("pilot_id") is not None:
        pilot = get_person(store, int(row["pilot_id"]))["code"]
    return {
        "run_on": row["run_on"],
        "pilot": pilot,
        "coal_kg": row["coal_kg"],
        "water_litres": row["water_litres"],
        "hire_fee_cents": row["hire_fee_cents"],
        "coal_cents": row["coal_cents"],
        "water_cents": row["water_cents"],
        "day_total_cents": int(row["hire_fee_cents"])
        + int(row["coal_cents"])
        + int(row["water_cents"]),
        "notes": row["notes"] or None,
    }


def _expiring_during_visit(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Papers and cover that run out between arrival and departure."""
    arrival, departure = (
        parse_stored_date(row["arrival_on"]),
        parse_stored_date(row["departure_on"]),
    )
    papers = (
        ("boiler_certificate", row["boiler_cert_expires"]),
        ("exam", row["exam_due"]),
        ("insurance", row["insurance_expires_on"]),
    )
    return [
        {"visit": row["code"], "what": what, "expires_on": expires}
        for what, expires in papers
        if expires is not None and arrival <= parse_stored_date(expires) < departure
    ]


def _visit_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    arrival, departure = (
        parse_stored_date(row["arrival_on"]),
        parse_stored_date(row["departure_on"]),
    )
    invoice = _invoice(store, row)
    return {
        "id": row["id"],
        "code": row["code"],
        "owner_name": row["owner_name"],
        "owner_contact": row["owner_contact"] or None,
        "home_railway": row["home_railway"] or None,
        "loco_number": row["loco_number"],
        "loco_name": row["loco_name"],
        "loco_class": row["loco_class"] or None,
        "kind": row["kind"],
        "wheel_arrangement": row["wheel_arrangement"] or None,
        "weight": format_tonnes(int(row["weight_kg"])),
        "weight_kg": row["weight_kg"],
        "axle_count": row["axle_count"],
        "axle_load_kg": _axle_load_kg(row),
        "length_m": row["length_m"],
        "max_speed_kmh": row["max_speed_kmh"],
        "boiler_cert_expires": row["boiler_cert_expires"],
        "exam_due": row["exam_due"],
        "arrival_on": row["arrival_on"],
        "departure_on": row["departure_on"],
        "arrived_on": row["arrived_on"],
        "departed_on": row["departed_on"],
        "visit_days": (departure - arrival).days + 1,
        "transport_mode": row["transport_mode"],
        "daily_hire_fee_cents": row["daily_hire_fee_cents"],
        "daily_hire_fee": format_money(int(row["daily_hire_fee_cents"])),
        "coal_rate_cents_per_kg": row["coal_rate_cents_per_kg"],
        "water_rate_cents_per_kl": row["water_rate_cents_per_kl"],
        "insurer": row["insurer"] or None,
        "policy_ref": row["policy_ref"] or None,
        "cover_value_cents": row["cover_value_cents"],
        "insurance_starts_on": row["insurance_starts_on"],
        "insurance_expires_on": row["insurance_expires_on"],
        "insurance_spans_visit": _insurance_spans(row, arrival, departure),
        "gauged_on": row["gauged_on"],
        "gauging_result": row["gauging_result"],
        "gauged_by": person_code(store, row["gauged_by_id"]),
        "pilot": person_code(store, row["pilot_id"]),
        "pilot_role": row["pilot_role"],
        "status": row["status"],
        "early_return": row["departed_on"] is not None
        and parse_stored_date(row["departed_on"]) < departure,
        "cancelled_on": row["cancelled_on"],
        "cancel_reason": row["cancel_reason"] or None,
        "permitted_sections": [
            c["section"] for c in _clearances(store, row) if c["permitted"]
        ],
        "expiring_during_visit": _expiring_during_visit(row),
        "days_until_arrival": (arrival - on).days,
        "days_until_departure": (departure - on).days,
        "invoice": invoice,
        "balance_cents": invoice["balance_cents"],
        "refund_due_cents": invoice["refund_due_cents"],
    }


def _finish(
    store: Store,
    actor: str,
    action: str,
    visit_id: int,
    details: dict[str, Any],
    on: date,
) -> dict[str, Any]:
    """Audit a visit mutation and return its fresh view."""
    store.audit(actor, action, "visiting_locomotive", visit_id, details)
    return _visit_view(store, get_visit(store, visit_id), on)


def add_visit(
    store: Store,
    actor: str | None,
    *,
    owner_name: str,
    loco_number: str,
    kind: str,
    weight_kg: int,
    axle_count: int,
    length_m: int,
    max_speed_kmh: int,
    exam_due: date,
    arrival_on: date,
    departure_on: date,
    transport_mode: str,
    daily_hire_fee_cents: int,
    planned_running_days: int,
    owner_contact: str = "",
    home_railway: str = "",
    loco_name: str | None = None,
    loco_class: str = "",
    wheel_arrangement: str = "",
    boiler_cert_expires: date | None = None,
    min_running_days: int = 0,
    deposit_cents: int | None = None,
    coal_rate_cents_per_kg: int = DEFAULT_COAL_RATE_CENTS_PER_KG,
    water_rate_cents_per_kl: int = DEFAULT_WATER_RATE_CENTS_PER_KL,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    owner_name = require_text(owner_name, what="owner name", max_len=160)
    loco_number = require_text(loco_number, what="locomotive number", max_len=20)
    if any(ch.isspace() for ch in loco_number):
        raise ValidationError(
            f"locomotive number must not contain spaces: {loco_number!r}"
        )
    kind = require_choice(kind, KINDS, "kind")
    transport_mode = require_choice(transport_mode, TRANSPORT_MODES, "transport mode")
    if kind == "steam" and boiler_cert_expires is None:
        raise ValidationError("a steam visitor needs a boiler certificate expiry")
    if kind == "diesel" and boiler_cert_expires is not None:
        raise ValidationError("a diesel visitor has no boiler certificate")
    for value, what, low, high in (
        (weight_kg, "weight_kg", 1000, 300_000),
        (axle_count, "axle count", 2, 12),
        (length_m, "length_m", 3, 40),
        (max_speed_kmh, "max_speed_kmh", 5, 160),
        (daily_hire_fee_cents, "daily hire fee", 1, 100_000_000),
        (coal_rate_cents_per_kg, "coal rate", 0, 100_000),
        (water_rate_cents_per_kl, "water rate", 0, 1_000_000),
    ):
        require_int_range(value, what=what, low=low, high=high)
    if departure_on < arrival_on:
        raise ValidationError("the visit departs before it arrives")
    if arrival_on < on:
        raise ValidationError("a visit cannot be agreed to arrive in the past")
    visit_days = (departure_on - arrival_on).days + 1
    require_int_range(
        planned_running_days, what="planned running days", low=1, high=visit_days
    )
    require_int_range(
        min_running_days, what="minimum running days", low=0, high=planned_running_days
    )
    if boiler_cert_expires is not None and boiler_cert_expires < arrival_on:
        raise FitnessError(
            f"boiler certificate expires {boiler_cert_expires.isoformat()}"
            f" before arrival {arrival_on.isoformat()}"
        )
    if exam_due < arrival_on:
        raise FitnessError(
            f"exam is due {exam_due.isoformat()} before arrival"
            f" {arrival_on.isoformat()}"
        )
    if deposit_cents is None:
        deposit_cents = -(-planned_running_days * daily_hire_fee_cents // 4)
    require_int_range(deposit_cents, what="deposit", low=0, high=1_000_000_000)
    with store.write():
        clash = store.one(
            "SELECT code, arrival_on, departure_on FROM visiting_locomotives"
            " WHERE lower(owner_name) = lower(?) AND loco_number = ?"
            " AND status IN ('agreed', 'on_site')"
            " AND arrival_on <= ? AND departure_on >= ?",
            (owner_name, loco_number, departure_on.isoformat(), arrival_on.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{loco_number} is already promised to visit {clash['code']}"
                f" ({clash['arrival_on']} to {clash['departure_on']})"
            )
        code = next_code(store, "visiting_locomotives", "VIS")
        visit_id = store.execute(
            "INSERT INTO visiting_locomotives (code, owner_name, owner_contact,"
            " home_railway, loco_number, loco_name, loco_class, kind,"
            " wheel_arrangement, weight_kg, axle_count, length_m, max_speed_kmh,"
            " boiler_cert_expires, exam_due, arrival_on, departure_on,"
            " transport_mode, daily_hire_fee_cents, planned_running_days,"
            " min_running_days, coal_rate_cents_per_kg, water_rate_cents_per_kl,"
            " deposit_cents, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'agreed', ?)",
            (
                code,
                owner_name,
                owner_contact.strip(),
                home_railway.strip(),
                loco_number,
                loco_name.strip() if loco_name else None,
                loco_class.strip(),
                kind,
                wheel_arrangement.strip(),
                weight_kg,
                axle_count,
                length_m,
                max_speed_kmh,
                boiler_cert_expires.isoformat() if boiler_cert_expires else None,
                exam_due.isoformat(),
                arrival_on.isoformat(),
                departure_on.isoformat(),
                transport_mode,
                daily_hire_fee_cents,
                planned_running_days,
                min_running_days,
                coal_rate_cents_per_kg,
                water_rate_cents_per_kl,
                deposit_cents,
                now_iso(),
            ),
        )
        return _finish(
            store,
            actor,
            "visitor.add",
            visit_id,
            {"code": code, "loco_number": loco_number, "owner": owner_name},
            on,
        )


def record_insurance(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    insurer: str,
    policy_ref: str,
    cover_value_cents: int,
    starts_on: date,
    expires_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    """Record the owner's cover; it must span the whole visit."""
    actor = require_actor(actor)
    on = on or date.today()
    insurer = require_text(insurer, what="insurer", max_len=160)
    policy_ref = require_text(policy_ref, what="policy reference", max_len=80)
    require_int_range(cover_value_cents, what="cover value", low=1, high=10_000_000_000)
    if cover_value_cents < MIN_COVER_CENTS:
        raise ValidationError(
            f"cover of {format_money(cover_value_cents)} is below the"
            f" {format_money(MIN_COVER_CENTS)} minimum for a visiting engine"
        )
    if expires_on < starts_on:
        raise ValidationError("insurance expires before it starts")
    with store.write():
        row = _live_visit(store, ref)
        if not (
            starts_on <= parse_stored_date(row["arrival_on"])
            and expires_on >= parse_stored_date(row["departure_on"])
        ):
            raise ConflictError(
                f"insurance {starts_on.isoformat()} to {expires_on.isoformat()}"
                f" must span the visit {row['arrival_on']}"
                f" to {row['departure_on']}"
            )
        store.execute(
            "UPDATE visiting_locomotives SET insurer = ?, policy_ref = ?,"
            " cover_value_cents = ?, insurance_starts_on = ?,"
            " insurance_expires_on = ? WHERE id = ?",
            (
                insurer,
                policy_ref,
                cover_value_cents,
                starts_on.isoformat(),
                expires_on.isoformat(),
                row["id"],
            ),
        )
        return _finish(
            store,
            actor,
            "visitor.insurance",
            int(row["id"]),
            {"code": row["code"], "insurer": insurer, "policy_ref": policy_ref},
            on,
        )


def book_movement(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    direction: str,
    mode: str,
    movement_on: date,
    carrier: str = "",
    reference: str = "",
    capacity_kg: int | None = None,
    cost_cents: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    direction = require_choice(direction, DIRECTIONS, "direction")
    mode = require_choice(mode, TRANSPORT_MODES, "transport mode")
    require_int_range(cost_cents, what="movement cost", low=0, high=100_000_000)
    if capacity_kg is not None:
        require_int_range(capacity_kg, what="capacity_kg", low=1, high=500_000)
    with store.write():
        row = _live_visit(store, ref)
        if mode != row["transport_mode"]:
            raise ValidationError(
                f"the agreement moves {row['code']} by {row['transport_mode']},"
                f" not {mode}"
            )
        arrival, departure = (
            parse_stored_date(row["arrival_on"]),
            parse_stored_date(row["departure_on"]),
        )
        if direction == "inbound":
            if row["status"] != "agreed":
                raise ConflictError(f"{row['code']} is already on site")
            if not arrival - timedelta(days=7) <= movement_on <= arrival:
                raise ValidationError(
                    "an inbound movement lands in the week up to arrival"
                    f" {row['arrival_on']}"
                )
        elif not departure <= movement_on <= departure + timedelta(days=7):
            raise ValidationError(
                "an outbound movement leaves in the week from departure"
                f" {row['departure_on']}"
            )
        existing = _live_movement(store, int(row["id"]), direction)
        if existing is not None:
            raise ConflictError(
                f"{row['code']} already has a {direction} movement booked"
                f" for {existing['movement_on']}; cancel it to rebook"
            )
        if mode == "low_loader":
            if not carrier.strip():
                raise ValidationError("a low-loader movement names its carrier")
            if capacity_kg is None:
                raise ValidationError(
                    "a low-loader movement states the loader's capacity"
                )
            if capacity_kg < int(row["weight_kg"]):
                raise FitnessError(
                    f"the loader carries {format_tonnes(capacity_kg)};"
                    f" {row['loco_number']} weighs"
                    f" {format_tonnes(int(row['weight_kg']))}"
                )
        if mode == "rail_freight" and not reference.strip():
            raise ValidationError(
                "a rail-freight movement needs its consignment reference"
            )
        if mode == "own_power":
            problems = _cert_problems(row, movement_on)
            if problems:
                raise FitnessError(
                    f"{row['loco_number']} cannot move under its own power"
                    f" on {movement_on.isoformat()}: {'; '.join(problems)}"
                )
            if not _insurance_spans(row, movement_on, movement_on):
                raise ConflictError(
                    "insurance must be in force for an own-power movement"
                    f" on {movement_on.isoformat()}"
                )
        movement_id = store.execute(
            "INSERT INTO visiting_movements (visit_id, direction, mode,"
            " movement_on, carrier, reference, capacity_kg, cost_cents,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'booked', ?)",
            (
                row["id"],
                direction,
                mode,
                movement_on.isoformat(),
                carrier.strip(),
                reference.strip(),
                capacity_kg,
                cost_cents,
                now_iso(),
            ),
        )
        view = _finish(
            store,
            actor,
            "visitor.movement",
            int(row["id"]),
            {"code": row["code"], "direction": direction, "mode": mode},
            on,
        )
        movement = store.one(
            "SELECT * FROM visiting_movements WHERE id = ?", (movement_id,)
        )
        view["movement"] = _movement_view(movement or {})
        return view


def cancel_movement(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    direction: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    direction = require_choice(direction, DIRECTIONS, "direction")
    with store.write():
        row = get_visit(store, ref)
        movement = _live_movement(store, int(row["id"]), direction)
        if movement is None:
            raise ConflictError(
                f"{row['code']} has no live {direction} movement to cancel"
            )
        if movement["status"] != "booked":
            raise ConflictError(
                f"the {direction} movement is {movement['status']};"
                " it cannot be cancelled now"
            )
        store.execute(
            "UPDATE visiting_movements SET status = 'cancelled' WHERE id = ?",
            (movement["id"],),
        )
        return _finish(
            store,
            actor,
            "visitor.cancel_movement",
            int(row["id"]),
            {"code": row["code"], "direction": direction},
            on,
        )


def arrive(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """The engine is here: cover spans, deposit in, movement landed."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_visit(store, ref)
        if row["status"] != "agreed":
            raise ConflictError(f"{row['code']} is {row['status']}, not agreed")
        arrival, departure = (
            parse_stored_date(row["arrival_on"]),
            parse_stored_date(row["departure_on"]),
        )
        if on < arrival - timedelta(days=7) or on > departure:
            raise ConflictError(
                f"{row['code']} arrives between"
                f" {(arrival - timedelta(days=7)).isoformat()} and"
                f" {row['departure_on']}, not {on.isoformat()}"
            )
        _require_insurance(row)
        if int(row["paid_cents"]) < int(row["deposit_cents"]):
            raise ConflictError(
                f"{row['code']} needs its {row['deposit_cents']}-cent deposit"
                f" before arrival; {row['paid_cents']} paid"
            )
        movement = _live_movement(store, int(row["id"]), "inbound")
        if movement is None:
            raise ConflictError(
                f"{row['code']} has no inbound movement booked;"
                " book the transport before it arrives"
            )
        if parse_stored_date(movement["movement_on"]) > on:
            raise ConflictError(
                f"the inbound movement lands {movement['movement_on']};"
                f" {row['code']} cannot arrive {on.isoformat()}"
            )
        problems = _cert_problems(row, on)
        if problems:
            raise FitnessError(
                f"{row['loco_number']} may not arrive out of papers:"
                f" {'; '.join(problems)}"
            )
        store.execute(
            "UPDATE visiting_movements SET status = 'completed' WHERE id = ?",
            (movement["id"],),
        )
        store.execute(
            "UPDATE visiting_locomotives SET status = 'on_site',"
            " arrived_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        return _finish(
            store,
            actor,
            "visitor.arrive",
            int(row["id"]),
            {"code": row["code"], "arrived_on": on.isoformat()},
            on,
        )


def assess_section(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    section_ref: str | int,
    section_axle_limit_kg: int,
    gauging: str,
    assessed_by_ref: str | int,
    speed_cap_kmh: int | None = None,
    notes: str = "",
    assessed_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Record route availability for one section, engineer-assessed."""
    actor = require_actor(actor)
    on = on or date.today()
    assessed_on = assessed_on or on
    gauging = require_choice(gauging, CLEARANCE_GAUGING, "gauging")
    require_int_range(
        section_axle_limit_kg, what="section axle limit", low=1000, high=100_000
    )
    if speed_cap_kmh is not None:
        require_int_range(speed_cap_kmh, what="speed cap", low=5, high=160)
    with store.write():
        row = _live_visit(store, ref)
        section = get_section(store, section_ref)
        if gauging == "restricted" and speed_cap_kmh is None:
            raise ValidationError("a restricted gauging carries a speed cap")
        if (
            gauging == "restricted"
            and speed_cap_kmh is not None
            and speed_cap_kmh >= int(section["speed_limit_kmh"])
        ):
            raise ValidationError(
                "a restricted speed cap must be below the section limit"
                f" of {section['speed_limit_kmh']} km/h"
            )
        assessor = get_person(store, assessed_by_ref)
        try:
            require_competency(store, assessor, "structures_examiner", assessed_on)
        except ConflictError:
            try:
                require_competency(store, assessor, "fitter", assessed_on)
            except ConflictError as exc:
                raise ConflictError(
                    f"{assessor['code']} holds neither structures_examiner"
                    " nor fitter competency in date; route availability"
                    " is assessed by one of those"
                ) from exc
        store.execute(
            "INSERT INTO visiting_clearances (visit_id, section_id,"
            " section_axle_limit_kg, gauging, speed_cap_kmh, assessed_by_id,"
            " assessed_on, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (visit_id, section_id) DO UPDATE SET"
            " section_axle_limit_kg = excluded.section_axle_limit_kg,"
            " gauging = excluded.gauging,"
            " speed_cap_kmh = excluded.speed_cap_kmh,"
            " assessed_by_id = excluded.assessed_by_id,"
            " assessed_on = excluded.assessed_on, notes = excluded.notes",
            (
                row["id"],
                section["id"],
                section_axle_limit_kg,
                gauging,
                speed_cap_kmh,
                assessor["id"],
                assessed_on.isoformat(),
                notes.strip(),
                now_iso(),
            ),
        )
        view = _finish(
            store,
            actor,
            "visitor.assess_section",
            int(row["id"]),
            {"code": row["code"], "section": section["code"], "gauging": gauging},
            on,
        )
        view["clearance"] = next(
            c for c in _clearances(store, row) if c["section"] == section["code"]
        )
        return view


def record_gauging(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    result: str,
    checked_by_ref: str | int,
    gauged_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """The overall gauging check, passed before the first steaming."""
    actor = require_actor(actor)
    on = on or date.today()
    gauged_on = gauged_on or on
    result = require_choice(result, GAUGING_RESULTS, "gauging result")
    with store.write():
        row = _live_visit(store, ref)
        if row["arrived_on"] is not None and gauged_on < parse_stored_date(
            row["arrived_on"]
        ):
            raise ValidationError("gauging is checked once the engine is here")
        checker = get_person(store, checked_by_ref)
        require_competency(store, checker, "fitter", gauged_on)
        store.execute(
            "UPDATE visiting_locomotives SET gauged_on = ?, gauging_result = ?,"
            " gauged_by_id = ? WHERE id = ?",
            (gauged_on.isoformat(), result, checker["id"], row["id"]),
        )
        return _finish(
            store,
            actor,
            "visitor.gauging",
            int(row["id"]),
            {"code": row["code"], "result": result, "by": checker["code"]},
            on,
        )


def assign_pilot(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    pilot_ref: str | int,
    role: str,
    on: date | None = None,
) -> dict[str, Any]:
    """A home driver or fireman to ride the first running day."""
    actor = require_actor(actor)
    on = on or date.today()
    role = require_choice(role, PILOT_ROLES, "pilot role")
    with store.write():
        row = _live_visit(store, ref)
        pilot = get_person(store, pilot_ref)
        require_competency(store, pilot, role, parse_stored_date(row["departure_on"]))
        store.execute(
            "UPDATE visiting_locomotives SET pilot_id = ?, pilot_role = ?"
            " WHERE id = ?",
            (pilot["id"], role, row["id"]),
        )
        return _finish(
            store,
            actor,
            "visitor.pilot",
            int(row["id"]),
            {"code": row["code"], "pilot": pilot["code"], "role": role},
            on,
        )


def record_running_day(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    run_on: date,
    coal_kg: int = 0,
    water_litres: int = 0,
    pilot_ref: str | int | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """One steaming/running day: hire fee plus coal and water recharge."""
    actor = require_actor(actor)
    on = on or run_on
    require_int_range(coal_kg, what="coal_kg", low=0, high=100_000)
    require_int_range(water_litres, what="water_litres", low=0, high=1_000_000)
    with store.write():
        row = get_visit(store, ref)
        if row["status"] != "on_site":
            raise ConflictError(
                f"{row['code']} is {row['status']}; only an engine on site"
                " has running days"
            )
        if (
            not parse_stored_date(row["arrived_on"])
            <= run_on
            <= parse_stored_date(row["departure_on"])
        ):
            raise ValidationError(
                f"a running day falls between arrival {row['arrived_on']}"
                f" and departure {row['departure_on']}"
            )
        if row["kind"] == "diesel" and coal_kg:
            raise ValidationError("a diesel visitor burns no coal to recharge")
        problems = _cert_problems(row, run_on)
        if problems:
            raise FitnessError(
                f"{row['loco_number']} may not run on {run_on.isoformat()}:"
                f" {'; '.join(problems)}"
            )
        if not _insurance_spans(row, run_on, run_on):
            raise ConflictError(
                f"insurance does not cover {run_on.isoformat()};"
                " the engine does not steam uninsured"
            )
        if row["gauging_result"] != "passed" or (
            row["gauged_on"] is not None
            and parse_stored_date(row["gauged_on"]) > run_on
        ):
            raise ConflictError(
                f"{row['code']} has no passed gauging check recorded;"
                " gauging comes before the first steaming"
            )
        if not [c for c in _clearances(store, row) if c["permitted"]]:
            raise ConflictError(
                f"{row['code']} is cleared for no section; assess route"
                " availability before it runs"
            )
        existing = _running_days(store, int(row["id"]))
        if any(parse_stored_date(d["run_on"]) == run_on for d in existing):
            raise ConflictError(
                f"{row['code']} already has a running day on {run_on.isoformat()}"
            )
        pilot_id = None
        if pilot_ref is not None:
            pilot = get_person(store, pilot_ref)
            require_competency(store, pilot, row["pilot_role"] or "driver", run_on)
            pilot_id = int(pilot["id"])
        elif not existing:
            if row["pilot_id"] is None:
                raise ConflictError(
                    "the first running day needs a home pilot recorded"
                    " for crew familiarisation"
                )
            pilot = get_person(store, int(row["pilot_id"]))
            require_competency(store, pilot, str(row["pilot_role"]), run_on)
            pilot_id = int(pilot["id"])
        coal_cents = coal_kg * int(row["coal_rate_cents_per_kg"])
        water_cents = -(-water_litres * int(row["water_rate_cents_per_kl"]) // 1000)
        day_id = store.execute(
            "INSERT INTO visiting_running_days (visit_id, run_on, pilot_id,"
            " coal_kg, water_litres, hire_fee_cents, coal_cents, water_cents,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                run_on.isoformat(),
                pilot_id,
                coal_kg,
                water_litres,
                row["daily_hire_fee_cents"],
                coal_cents,
                water_cents,
                notes.strip(),
                now_iso(),
            ),
        )
        view = _finish(
            store,
            actor,
            "visitor.running_day",
            int(row["id"]),
            {
                "code": row["code"],
                "run_on": run_on.isoformat(),
                "coal_kg": coal_kg,
                "water_litres": water_litres,
            },
            on,
        )
        day = store.one("SELECT * FROM visiting_running_days WHERE id = ?", (day_id,))
        view["running_day"] = _running_day_view(store, day or {})
        return view


def report_damage(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    occurred_on: date,
    description: str,
    liability: str,
    estimated_cost_cents: int,
    railway_share_percent: int | None = None,
    owner_notified_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    description = require_text(description, what="damage description", max_len=300)
    liability = require_choice(liability, LIABILITIES, "liability")
    require_int_range(
        estimated_cost_cents, what="estimated cost", low=1, high=1_000_000_000
    )
    if liability == "railway":
        share = 100
    elif liability == "owner":
        share = 0
    elif railway_share_percent is None:
        raise ValidationError("shared liability states the railway's share percent")
    else:
        share = require_int_range(
            railway_share_percent, what="railway share percent", low=1, high=99
        )
    if railway_share_percent is not None and railway_share_percent != share:
        raise ValidationError(
            f"{liability} liability means a {share}% railway share,"
            f" not {railway_share_percent}%"
        )
    if owner_notified_on is not None and owner_notified_on < occurred_on:
        raise ValidationError("the owner cannot be notified before the damage")
    with store.write():
        row = get_visit(store, ref)
        if row["status"] not in ("on_site", "departed"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; damage is reported while"
                " the engine is here or just gone"
            )
        last = parse_stored_date(row["departed_on"] or row["departure_on"])
        if not parse_stored_date(row["arrived_on"]) <= occurred_on <= last:
            raise ValidationError(
                f"damage occurred between arrival {row['arrived_on']}"
                f" and departure {last.isoformat()}"
            )
        code = next_code(store, "visiting_damage", "VDAM")
        damage_id = store.execute(
            "INSERT INTO visiting_damage (code, visit_id, occurred_on,"
            " description, liability, railway_share_percent,"
            " estimated_cost_cents, owner_notified_on, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                occurred_on.isoformat(),
                description,
                liability,
                share,
                estimated_cost_cents,
                owner_notified_on.isoformat() if owner_notified_on else None,
                "notified" if owner_notified_on is not None else "reported",
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "visitor.damage",
            "visiting_damage",
            damage_id,
            {"code": code, "visit": row["code"], "liability": liability},
        )
        return _damage_view(store, get_damage(store, damage_id))


def notify_damage(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    notified_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    notified_on = notified_on or on or date.today()
    with store.write():
        row = get_damage(store, ref)
        if row["status"] != "reported":
            raise ConflictError(f"{row['code']} is {row['status']}")
        if notified_on < parse_stored_date(row["occurred_on"]):
            raise ValidationError("the owner cannot be notified before the damage")
        store.execute(
            "UPDATE visiting_damage SET status = 'notified',"
            " owner_notified_on = ? WHERE id = ?",
            (notified_on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "visitor.notify_damage",
            "visiting_damage",
            int(row["id"]),
            {"code": row["code"], "notified_on": notified_on.isoformat()},
        )
        return _damage_view(store, get_damage(store, int(row["id"])))


def resolve_damage(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    actual_cost_cents: int,
    resolved_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    resolved_on = resolved_on or on or date.today()
    require_int_range(actual_cost_cents, what="actual cost", low=0, high=1_000_000_000)
    with store.write():
        row = get_damage(store, ref)
        if row["status"] == "resolved":
            raise ConflictError(f"{row['code']} is already resolved")
        if row["status"] == "reported":
            raise ConflictError(
                f"{row['code']} is not yet notified to the owner;"
                " notify before resolving"
            )
        if resolved_on < parse_stored_date(row["occurred_on"]):
            raise ValidationError("damage cannot resolve before it occurred")
        store.execute(
            "UPDATE visiting_damage SET status = 'resolved',"
            " actual_cost_cents = ?, resolved_on = ? WHERE id = ?",
            (actual_cost_cents, resolved_on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "visitor.resolve_damage",
            "visiting_damage",
            int(row["id"]),
            {"code": row["code"], "actual_cost_cents": actual_cost_cents},
        )
        return _damage_view(store, get_damage(store, int(row["id"])))


def extend(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    new_departure_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    """Keep the engine longer; cover and pilot must stretch with it."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = _live_visit(store, ref)
        if new_departure_on <= parse_stored_date(row["departure_on"]):
            raise ValidationError(
                f"an extension moves departure past {row['departure_on']};"
                " leaving sooner is an early departure"
            )
        if row["insurance_expires_on"] is not None and (
            parse_stored_date(row["insurance_expires_on"]) < new_departure_on
        ):
            raise ConflictError(
                f"insurance expires {row['insurance_expires_on']}, before the"
                f" extended departure {new_departure_on.isoformat()};"
                " renew the cover first"
            )
        if row["pilot_id"] is not None:
            pilot = get_person(store, int(row["pilot_id"]))
            require_competency(store, pilot, str(row["pilot_role"]), new_departure_on)
        outbound = _live_movement(store, int(row["id"]), "outbound")
        if (
            outbound is not None
            and parse_stored_date(outbound["movement_on"]) < new_departure_on
        ):
            raise ConflictError(
                f"the outbound movement is booked {outbound['movement_on']},"
                " before the extended departure; cancel and rebook it"
            )
        store.execute(
            "UPDATE visiting_locomotives SET departure_on = ? WHERE id = ?",
            (new_departure_on.isoformat(), row["id"]),
        )
        return _finish(
            store,
            actor,
            "visitor.extend",
            int(row["id"]),
            {
                "code": row["code"],
                "from": row["departure_on"],
                "to": new_departure_on.isoformat(),
            },
            on,
        )


def depart(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """The engine goes home, early or on time; fees recalculate."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_visit(store, ref)
        if row["status"] != "on_site":
            raise ConflictError(f"{row['code']} is {row['status']}, not on site")
        if on < parse_stored_date(row["arrived_on"]):
            raise ValidationError("the engine cannot depart before it arrived")
        future = [
            d["run_on"]
            for d in _running_days(store, int(row["id"]))
            if parse_stored_date(d["run_on"]) > on
        ]
        if future:
            raise ConflictError(
                f"running days are recorded after {on.isoformat()}:"
                f" {', '.join(str(d) for d in future)}"
            )
        unnotified = [
            d["code"]
            for d in _damage_rows(store, int(row["id"]))
            if d["status"] == "reported"
        ]
        if unnotified:
            raise ConflictError(
                "the owner has not been notified of damage"
                f" {', '.join(str(c) for c in unnotified)};"
                " notify before the engine departs"
            )
        outbound = _live_movement(store, int(row["id"]), "outbound")
        if outbound is None:
            raise ConflictError(
                f"{row['code']} has no outbound movement booked;"
                " book the journey home first"
            )
        if parse_stored_date(outbound["movement_on"]) < on:
            raise ConflictError(
                f"the outbound movement was booked {outbound['movement_on']},"
                f" before departure {on.isoformat()}; cancel and rebook it"
            )
        store.execute(
            "UPDATE visiting_movements SET status = 'completed' WHERE id = ?",
            (outbound["id"],),
        )
        store.execute(
            "UPDATE visiting_locomotives SET status = 'departed',"
            " departed_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        return _finish(
            store,
            actor,
            "visitor.depart",
            int(row["id"]),
            {"code": row["code"], "departed_on": on.isoformat()},
            on,
        )


def cancellation_fee_percent(notice_days: int) -> int:
    if notice_days >= 60:
        return 0
    if notice_days >= 30:
        return 10
    if notice_days >= 14:
        return 25
    if notice_days >= 7:
        return 50
    return 75


def cancel(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Cancel before arrival; the fee follows the notice given."""
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="cancellation reason", max_len=300)
    with store.write():
        row = get_visit(store, ref)
        if row["status"] != "agreed":
            raise ConflictError(
                f"{row['code']} is {row['status']}; an engine already here"
                " departs, it is not cancelled"
            )
        notice = (parse_stored_date(row["arrival_on"]) - on).days
        percent = cancellation_fee_percent(notice)
        estimated_hire = int(row["planned_running_days"]) * int(
            row["daily_hire_fee_cents"]
        )
        fee = estimated_hire * percent // 100 + _transport_cents(store, int(row["id"]))
        store.execute(
            "UPDATE visiting_movements SET status = 'cancelled'"
            " WHERE visit_id = ? AND status = 'booked'",
            (row["id"],),
        )
        store.execute(
            "UPDATE visiting_locomotives SET status = 'cancelled',"
            " cancelled_on = ?, cancel_reason = ?, cancellation_fee_cents = ?"
            " WHERE id = ?",
            (on.isoformat(), reason, fee, row["id"]),
        )
        view = _finish(
            store,
            actor,
            "visitor.cancel",
            int(row["id"]),
            {"code": row["code"], "notice_days": notice, "fee_cents": fee},
            on,
        )
        view["notice_days"] = notice
        view["cancellation_fee_percent"] = percent
        return view


def record_payment(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    method: str = "transfer",
    on: date | None = None,
) -> dict[str, Any]:
    """A deposit or balance instalment, never beyond the amount due."""
    actor = require_actor(actor)
    on = on or date.today()
    method = require_choice(method, PAYMENT_METHODS, "method")
    require_int_range(amount_cents, what="payment", low=1, high=1_000_000_000)
    with store.write():
        row = get_visit(store, ref)
        if row["status"] == "settled":
            raise ConflictError(f"{row['code']} is settled; nothing is due")
        balance = int(_invoice(store, row)["balance_cents"])
        if balance <= 0:
            raise ConflictError(f"{row['code']} owes nothing further")
        if amount_cents > balance:
            raise ConflictError(
                f"{row['code']} owes {balance} cents; {amount_cents} overpays it"
            )
        store.execute(
            "INSERT INTO visiting_payments (visit_id, amount_cents, method,"
            " paid_on, created_at) VALUES (?, ?, ?, ?, ?)",
            (row["id"], amount_cents, method, on.isoformat(), now_iso()),
        )
        store.execute(
            "UPDATE visiting_locomotives SET paid_cents = paid_cents + ?"
            " WHERE id = ?",
            (amount_cents, row["id"]),
        )
        return _finish(
            store,
            actor,
            "visitor.pay",
            int(row["id"]),
            {"code": row["code"], "amount_cents": amount_cents, "method": method},
            on,
        )


def settle(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Close the visit once damage is resolved and the bill is paid."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_visit(store, ref)
        if row["status"] != "departed":
            raise ConflictError(f"{row['code']} is {row['status']}, not departed")
        unresolved = [
            d["code"]
            for d in _damage_rows(store, int(row["id"]))
            if d["status"] != "resolved"
        ]
        if unresolved:
            raise ConflictError(
                f"damage {', '.join(str(c) for c in unresolved)} is still"
                " unresolved; settlement waits for actual costs"
            )
        invoice = _invoice(store, row)
        if int(invoice["balance_cents"]) > 0:
            raise ConflictError(
                f"{row['code']} still owes {invoice['balance_cents']} cents;"
                " settlement waits for payment"
            )
        refund = int(invoice["refund_due_cents"])
        store.execute(
            "UPDATE visiting_locomotives SET status = 'settled',"
            " refund_due_cents = ? WHERE id = ?",
            (refund, row["id"]),
        )
        return _finish(
            store,
            actor,
            "visitor.settle",
            int(row["id"]),
            {"code": row["code"], "refund_due_cents": refund},
            on,
        )


def list_visits(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    owner: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, VISIT_STATUSES, "status")
    if kind is not None:
        require_choice(kind, KINDS, "kind")
    sql = "SELECT * FROM visiting_locomotives WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if owner is not None:
        sql += " AND lower(owner_name) LIKE lower(?)"
        params.append(f"%{owner}%")
    sql += " ORDER BY arrival_on, id"
    return [_visit_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_visit(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_visit(store, ref)
    view = _visit_view(store, row, on)
    view["movements"] = [_movement_view(m) for m in _movements(store, int(row["id"]))]
    view["clearances"] = _clearances(store, row)
    view["running_day_rows"] = [
        _running_day_view(store, d) for d in _running_days(store, int(row["id"]))
    ]
    view["damage_rows"] = [
        _damage_view(store, d) for d in _damage_rows(store, int(row["id"]))
    ]
    view["payments"] = [
        {
            "amount_cents": p["amount_cents"],
            "method": p["method"],
            "paid_on": p["paid_on"],
        }
        for p in child_rows(
            store, "visiting_payments", "visit_id", int(row["id"]), "id"
        )
    ]
    return view


def invoice_summary(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_visit(store, ref)
    summary = _invoice(store, row)
    summary.update(
        {
            "code": row["code"],
            "owner_name": row["owner_name"],
            "loco_number": row["loco_number"],
            "status": row["status"],
            "on": on.isoformat(),
        }
    )
    return summary


def _all_rows(store: Store) -> list[dict[str, Any]]:
    return store.all("SELECT * FROM visiting_locomotives ORDER BY arrival_on, id")


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    rows = _all_rows(store)
    views = [_visit_view(store, r, on) for r in rows]
    live = [v for v in views if v["status"] in VISIT_LIVE]
    expiring = [
        item
        for row in rows
        if row["status"] in VISIT_LIVE
        for item in _expiring_during_visit(row)
    ]
    return {
        "on": on.isoformat(),
        "deposit_outstanding": [
            {
                "code": v["code"],
                "arrival_on": v["arrival_on"],
                "deposit_cents": v["invoice"]["deposit_cents"],
                "paid_cents": v["invoice"]["paid_cents"],
            }
            for v in live
            if v["status"] == "agreed"
            and v["invoice"]["paid_cents"] < v["invoice"]["deposit_cents"]
        ],
        "insurance_missing": [
            v["code"] for v in live if not v["insurance_spans_visit"]
        ],
        "gauging_outstanding": [
            v["code"] for v in live if v["gauging_result"] != "passed"
        ],
        "certs_expiring_during_visit": expiring,
        "unnotified_damage": [
            d["code"]
            for d in store.all(
                "SELECT code FROM visiting_damage WHERE status = 'reported'"
                " ORDER BY id"
            )
        ],
        "arriving_within_week": [
            v["code"]
            for v in live
            if v["status"] == "agreed" and 0 <= v["days_until_arrival"] <= 7
        ],
        "departing_within_week": [
            v["code"]
            for v in live
            if v["status"] == "on_site" and 0 <= v["days_until_departure"] <= 7
        ],
        "balance_due": [
            {"code": v["code"], "balance_cents": v["balance_cents"]}
            for v in views
            if v["status"] in ("departed", "cancelled") and v["balance_cents"] > 0
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    rows = _all_rows(store)
    views = [_visit_view(store, r, on) for r in rows]
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for view in views:
        by_status[str(view["status"])] = by_status.get(str(view["status"]), 0) + 1
        by_kind[str(view["kind"])] = by_kind.get(str(view["kind"]), 0) + 1
    invoices = [v["invoice"] for v in views]
    totals = {
        key: sum(int(i[key]) for i in invoices)
        for key in (
            "running_days",
            "hire_cents",
            "transport_cents",
            "coal_cents",
            "water_cents",
            "damage_railway_cents",
            "paid_cents",
        )
    }
    return {
        "on": on.isoformat(),
        "visits": len(views),
        "by_status": by_status,
        "by_kind": by_kind,
        **totals,
        "cancellation_fees_cents": sum(
            int(i["cancellation_fee_cents"] or 0) for i in invoices
        ),
        "fees_due_cents": sum(int(v["balance_cents"]) for v in views),
        "certs_expiring_during_visit": [
            item
            for row in rows
            if row["status"] in VISIT_LIVE
            for item in _expiring_during_visit(row)
        ],
        "next_arrival": next(
            (
                v["code"]
                for v in views
                if v["status"] == "agreed" and v["days_until_arrival"] >= 0
            ),
            None,
        ),
        "due": due_list(store, on=on),
    }
