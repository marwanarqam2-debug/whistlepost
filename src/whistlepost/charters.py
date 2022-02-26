"""Charters, footplate experiences and station hires.

A hire moves enquiry -> quoted -> confirmed -> completed (or cancelled
from any live state). Confirming is where the railway's other rules
bite: the formation or locomotive must be fit on the day, the party
must fit the seats (or the footplate), and the window must not clash
with timetabled services on single line, engineering possessions, or
another confirmed hire of the same stock or station.

Money follows the state machine through billing's once-only charge
invoices: confirming raises the deposit invoice, completing raises
the balance, and cancelling applies notice-based tiers against the
deposit — voiding an unpaid deposit invoice, invoicing any shortfall,
and reporting any refund due when money already moved.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import billing
from .errors import ConflictError, FitnessError, NotFoundError, ValidationError
from .line import get_station, sections_between
from .mutations import check_transition, require_actor
from .schema import INVOICE_SOURCE_TYPES
from .stock import get_locomotive, locomotive_fitness
from .store import Store, lookup_code_or_id, now_iso
from .trains import (
    formation_problems,
    formation_vehicles,
    get_formation,
    service_conflicts,
)
from .values import format_money, format_time, normalize_code, require_int_range

CHARTER_KINDS = ("charter_train", "footplate", "station_event")
CHARTER_STATUSES = ("enquiry", "quoted", "confirmed", "completed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "enquiry": ("quoted", "cancelled"),
    "quoted": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
# The footplate carries the participant and one guest beside the crew.
FOOTPLATE_MAX_PARTY = 2
STATION_EVENT_MAX_PARTY = 500
# Cancellation fee as a share of the deposit, by notice given.
_FEE_TIERS = ((30, 0), (7, 50), (0, 100))


def get_charter(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "charters", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such charter: {ref!r}")
    return row


def _charter_view(
    store: Store, row: dict[str, Any], *, detail: bool = False
) -> dict[str, Any]:
    customer = billing.get_customer(store, row["customer_id"])
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "customer": customer["code"],
        "customer_name": customer["name"],
        "kind": row["kind"],
        "hire_date": row["hire_date"],
        "starts": format_time(row["starts_min"]),
        "ends": format_time(row["ends_min"]),
        "party_size": row["party_size"],
        "price_cents": row["price_cents"],
        "price": (
            format_money(row["price_cents"]) if row["price_cents"] is not None else None
        ),
        "deposit_cents": row["deposit_cents"],
        "deposit": format_money(row["deposit_cents"]),
        "status": row["status"],
        "notes": row["notes"],
    }
    if row["formation_id"] is not None:
        view["formation"] = get_formation(store, row["formation_id"])["code"]
    if row["locomotive_id"] is not None:
        view["locomotive"] = get_locomotive(store, row["locomotive_id"])["number"]
    if row["station_id"] is not None:
        view["station"] = get_station(store, row["station_id"])["code"]
    if row["from_station_id"] is not None:
        view["from_station"] = get_station(store, row["from_station_id"])["code"]
        view["to_station"] = get_station(store, row["to_station_id"])["code"]
    if row["status"] == "cancelled":
        view["cancelled_on"] = row["cancelled_on"]
        view["cancel_reason"] = row["cancel_reason"]
        view["cancellation_fee_cents"] = row["cancellation_fee_cents"]
        view["refund_due_cents"] = row["refund_due_cents"]
    if detail:
        invoices = []
        for source in INVOICE_SOURCE_TYPES:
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


def create_charter(
    store: Store,
    actor: str | None,
    *,
    customer: str | int,
    kind: str,
    hire_date: date,
    starts_min: int,
    ends_min: int,
    party_size: int = 1,
    formation: str | int | None = None,
    locomotive: str | int | None = None,
    station: str | int | None = None,
    from_station: str | int | None = None,
    to_station: str | int | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in CHARTER_KINDS:
        raise ValidationError(f"kind must be one of {CHARTER_KINDS}: {kind!r}")
    require_int_range(starts_min, what="starts minute", low=0, high=1439)
    require_int_range(ends_min, what="ends minute", low=1, high=1440)
    if ends_min <= starts_min:
        raise ValidationError("hire must end after it starts")
    require_int_range(party_size, what="party size", low=1, high=2000)
    notes = notes.strip()
    if len(notes) > 500:
        raise ValidationError("notes are longer than 500 characters")
    on = on or date.today()
    if hire_date < on:
        raise ValidationError(f"hire date {hire_date.isoformat()} is in the past")
    with store.write():
        customer_row = billing.get_customer(store, customer)
        if customer_row["status"] != "active":
            raise ConflictError(f"customer {customer_row['code']} is blocked")
        formation_id = locomotive_id = station_id = None
        from_id = to_id = None
        if kind == "charter_train":
            if formation is None or from_station is None or to_station is None:
                raise ValidationError(
                    "a charter train needs --formation, --from and --to"
                )
            formation_id = get_formation(store, formation)["id"]
            from_id = get_station(store, from_station)["id"]
            to_id = get_station(store, to_station)["id"]
            if from_id == to_id:
                raise ValidationError("charter must run between two stations")
        elif kind == "footplate":
            if locomotive is None:
                raise ValidationError("a footplate experience needs --locomotive")
            if party_size > FOOTPLATE_MAX_PARTY:
                raise ValidationError(
                    f"the footplate carries at most {FOOTPLATE_MAX_PARTY} guests,"
                    f" not {party_size}"
                )
            locomotive_id = get_locomotive(store, locomotive)["id"]
        else:
            if station is None:
                raise ValidationError("a station event needs --station")
            if party_size > STATION_EVENT_MAX_PARTY:
                raise ValidationError(
                    f"a station event holds at most {STATION_EVENT_MAX_PARTY},"
                    f" not {party_size}"
                )
            station_id = get_station(store, station)["id"]
        code = billing.next_code(store, "charters", "CH")
        charter_id = store.execute(
            "INSERT INTO charters (code, customer_id, kind, formation_id,"
            " locomotive_id, station_id, from_station_id, to_station_id,"
            " hire_date, starts_min, ends_min, party_size, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                customer_row["id"],
                kind,
                formation_id,
                locomotive_id,
                station_id,
                from_id,
                to_id,
                hire_date.isoformat(),
                starts_min,
                ends_min,
                party_size,
                notes,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "charter.create",
            "charter",
            charter_id,
            {"code": code, "kind": kind, "hire_date": hire_date.isoformat()},
        )
        return _charter_view(store, get_charter(store, charter_id))


def quote_charter(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    price_cents: int,
    deposit_cents: int = 0,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(price_cents, what="price cents", low=1, high=100_000_000)
    require_int_range(deposit_cents, what="deposit cents", low=0, high=100_000_000)
    if deposit_cents > price_cents:
        raise ValidationError("deposit cannot exceed the price")
    with store.write():
        charter = get_charter(store, ref)
        if charter["status"] not in ("enquiry", "quoted"):
            raise ConflictError(
                f"charter {charter['code']} is {charter['status']};"
                " only an enquiry can be quoted"
            )
        store.execute(
            "UPDATE charters SET status = 'quoted', price_cents = ?,"
            " deposit_cents = ? WHERE id = ?",
            (price_cents, deposit_cents, charter["id"]),
        )
        store.audit(
            actor,
            "charter.quote",
            "charter",
            charter["id"],
            {"price_cents": price_cents, "deposit_cents": deposit_cents},
        )
        return _charter_view(store, get_charter(store, charter["id"]))


def _overlapping_charters(
    store: Store, charter: dict[str, Any]
) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM charters WHERE id <> ? AND hire_date = ?"
        " AND status IN ('confirmed', 'completed')"
        " AND starts_min < ? AND ? < ends_min",
        (
            charter["id"],
            charter["hire_date"],
            charter["ends_min"],
            charter["starts_min"],
        ),
    )


def _locomotive_busy(
    store: Store, charter: dict[str, Any], locomotive_id: int
) -> list[str]:
    problems: list[str] = []
    for other in _overlapping_charters(store, charter):
        other_loco = other["locomotive_id"]
        if other_loco is None and other["formation_id"] is not None:
            other_loco = get_formation(store, other["formation_id"])["locomotive_id"]
        if other_loco == locomotive_id:
            window = (
                f"{format_time(other['starts_min'])}-{format_time(other['ends_min'])}"
            )
            problems.append(f"locomotive is already hired on {other['code']} {window}")
    services = store.all(
        "SELECT s.* FROM services s JOIN formations f ON f.id = s.formation_id"
        " WHERE f.locomotive_id = ? AND s.service_date = ?"
        " AND s.status IN ('planned', 'confirmed')"
        " AND s.depart_min < ? AND ? < s.arrive_min",
        (
            locomotive_id,
            charter["hire_date"],
            charter["ends_min"],
            charter["starts_min"],
        ),
    )
    for service in services:
        window = (
            f"{format_time(service['depart_min'])}"
            f"-{format_time(service['arrive_min'])}"
        )
        problems.append(f"locomotive is booked on service {service['code']} {window}")
    return problems


def _confirm_problems(store: Store, charter: dict[str, Any]) -> list[str]:
    hire_date = date.fromisoformat(charter["hire_date"])
    problems: list[str] = []
    if charter["kind"] == "charter_train":
        formation = get_formation(store, charter["formation_id"])
        if formation["status"] == "disbanded":
            problems.append(f"formation {formation['code']} is disbanded")
        problems.extend(formation_problems(store, formation, hire_date))
        seats = sum(v["seats"] for v in formation_vehicles(store, formation["id"]))
        if charter["party_size"] > seats:
            problems.append(
                f"party of {charter['party_size']} exceeds the formation's"
                f" {seats} seats"
            )
        sections = sections_between(
            store, charter["from_station_id"], charter["to_station_id"]
        )
        if not sections:
            problems.append("no sections join the charter's stations")
        problems.extend(
            service_conflicts(
                store,
                service_date=hire_date,
                formation_id=formation["id"],
                sections=sections,
                depart_min=charter["starts_min"],
                arrive_min=charter["ends_min"],
            )
        )
        for section in sections:
            for possession in store.all(
                "SELECT * FROM possessions WHERE section_id = ?"
                " AND possession_date = ?"
                " AND status IN ('planned', 'active')"
                " AND starts_min < ? AND ? < ends_min",
                (
                    section["id"],
                    charter["hire_date"],
                    charter["ends_min"],
                    charter["starts_min"],
                ),
            ):
                problems.append(
                    f"section {section['code']} is under possession"
                    f" {format_time(possession['starts_min'])}"
                    f"-{format_time(possession['ends_min'])}"
                    f" ({possession['reason']})"
                )
        problems.extend(_locomotive_busy(store, charter, formation["locomotive_id"]))
    elif charter["kind"] == "footplate":
        loco = get_locomotive(store, charter["locomotive_id"])
        for reason in locomotive_fitness(loco, hire_date):
            problems.append(f"locomotive {loco['number']}: {reason}")
        problems.extend(_locomotive_busy(store, charter, loco["id"]))
    else:
        station = get_station(store, charter["station_id"])
        if station["status"] == "closed":
            problems.append(f"station {station['code']} is closed")
        for other in _overlapping_charters(store, charter):
            if other["station_id"] == station["id"]:
                window = (
                    f"{format_time(other['starts_min'])}"
                    f"-{format_time(other['ends_min'])}"
                )
                problems.append(
                    f"station {station['code']} is already hired on"
                    f" {other['code']} {window}"
                )
    return problems


def confirm_charter(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        charter = get_charter(store, ref)
        check_transition("charter", charter["status"], "confirmed", _TRANSITIONS)
        if charter["hire_date"] < on.isoformat():
            raise ConflictError(f"charter {charter['code']} hire date has passed")
        problems = _confirm_problems(store, charter)
        if problems:
            raise FitnessError(
                f"charter {charter['code']} cannot be confirmed: " + "; ".join(problems)
            )
        store.execute(
            "UPDATE charters SET status = 'confirmed' WHERE id = ?",
            (charter["id"],),
        )
        store.audit(actor, "charter.confirm", "charter", charter["id"], {})
        if charter["deposit_cents"] > 0:
            hire_date = date.fromisoformat(charter["hire_date"])
            billing.issue_charge_invoice(
                store,
                actor,
                customer_id=charter["customer_id"],
                source_type="charter_deposit",
                source_id=charter["id"],
                description=(
                    f"Deposit for {charter['kind'].replace('_', ' ')}"
                    f" {charter['code']} on {charter['hire_date']}"
                ),
                amount_cents=charter["deposit_cents"],
                on=on,
                due_on=min(on + timedelta(days=7), hire_date),
            )
        return _charter_view(store, get_charter(store, charter["id"]), detail=True)


def complete_charter(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        charter = get_charter(store, ref)
        check_transition("charter", charter["status"], "completed", _TRANSITIONS)
        if on.isoformat() < charter["hire_date"]:
            raise ConflictError(
                f"charter {charter['code']} runs on {charter['hire_date']};"
                " it cannot be completed before then"
            )
        store.execute(
            "UPDATE charters SET status = 'completed' WHERE id = ?",
            (charter["id"],),
        )
        store.audit(actor, "charter.complete", "charter", charter["id"], {})
        balance = int(charter["price_cents"]) - int(charter["deposit_cents"])
        if balance > 0:
            billing.issue_charge_invoice(
                store,
                actor,
                customer_id=charter["customer_id"],
                source_type="charter_balance",
                source_id=charter["id"],
                description=(
                    f"Balance for {charter['kind'].replace('_', ' ')}"
                    f" {charter['code']} on {charter['hire_date']}"
                ),
                amount_cents=balance,
                on=on,
                due_on=on + timedelta(days=billing.DEFAULT_DUE_DAYS),
            )
        return _charter_view(store, get_charter(store, charter["id"]), detail=True)


def cancellation_fee_cents(deposit_cents: int, notice_days: int) -> int:
    """Fee retained from the deposit, by notice given before the hire."""
    for threshold, percent in _FEE_TIERS:
        if notice_days >= threshold:
            return deposit_cents * percent // 100
    return deposit_cents  # pragma: no cover - tiers end at 0


def cancel_charter(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = reason.strip()
    if len(reason) > 200:
        raise ValidationError("cancel reason is longer than 200 characters")
    with store.write():
        charter = get_charter(store, ref)
        check_transition("charter", charter["status"], "cancelled", _TRANSITIONS)
        fee = 0
        refund_due = 0
        if charter["status"] == "confirmed" and charter["deposit_cents"] > 0:
            notice = (date.fromisoformat(charter["hire_date"]) - on).days
            fee = cancellation_fee_cents(charter["deposit_cents"], notice)
            deposit_invoice = billing.find_charge_invoice(
                store, "charter_deposit", charter["id"]
            )
            paid = 0
            if deposit_invoice is not None:
                view = billing.show_invoice(store, deposit_invoice["id"], on=on)
                paid = int(view["paid_cents"])
                balance = int(view["balance_cents"])
                if balance > 0 and paid == 0:
                    billing.void_invoice(
                        store,
                        actor,
                        deposit_invoice["id"],
                        reason=f"charter {charter['code']} cancelled",
                    )
                elif balance > 0:
                    # Part-paid: credit away the unpaid remainder so the
                    # invoice settles at the money that actually moved.
                    billing.apply_credit(
                        store,
                        actor,
                        deposit_invoice["id"],
                        amount_cents=balance,
                        description=(f"Credit: charter {charter['code']} cancelled"),
                    )
            if paid > fee:
                refund_due = paid - fee
            elif fee > paid:
                billing.issue_charge_invoice(
                    store,
                    actor,
                    customer_id=charter["customer_id"],
                    source_type="charter_cancellation",
                    source_id=charter["id"],
                    description=(
                        f"Cancellation fee for {charter['code']}"
                        f" ({notice} days' notice)"
                    ),
                    amount_cents=fee - paid,
                    on=on,
                    due_on=on + timedelta(days=billing.DEFAULT_DUE_DAYS),
                )
        store.execute(
            "UPDATE charters SET status = 'cancelled', cancelled_on = ?,"
            " cancel_reason = ?, cancellation_fee_cents = ?,"
            " refund_due_cents = ? WHERE id = ?",
            (on.isoformat(), reason, fee, refund_due, charter["id"]),
        )
        store.audit(
            actor,
            "charter.cancel",
            "charter",
            charter["id"],
            {"fee_cents": fee, "refund_due_cents": refund_due},
        )
        return _charter_view(store, get_charter(store, charter["id"]), detail=True)


def list_charters(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in CHARTER_STATUSES:
        raise ValidationError(f"unknown charter status: {status!r}")
    if kind is not None and kind not in CHARTER_KINDS:
        raise ValidationError(f"unknown charter kind: {kind!r}")
    sql = "SELECT * FROM charters WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if from_date is not None:
        sql += " AND hire_date >= ?"
        params.append(from_date.isoformat())
    if to_date is not None:
        sql += " AND hire_date <= ?"
        params.append(to_date.isoformat())
    sql += " ORDER BY hire_date, starts_min, code"
    return [_charter_view(store, r) for r in store.all(sql, tuple(params))]


def show_charter(store: Store, ref: str | int) -> dict[str, Any]:
    return _charter_view(store, get_charter(store, ref), detail=True)


def charter_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM charters WHERE hire_date BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_status = {status: 0 for status in CHARTER_STATUSES}
    by_kind = {kind: 0 for kind in CHARTER_KINDS}
    confirmed_value = 0
    deposits = 0
    fees = 0
    refunds = 0
    for row in rows:
        by_status[row["status"]] += 1
        by_kind[row["kind"]] += 1
        if row["status"] in ("confirmed", "completed"):
            confirmed_value += int(row["price_cents"] or 0)
            deposits += int(row["deposit_cents"])
        fees += int(row["cancellation_fee_cents"])
        refunds += int(row["refund_due_cents"])
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "charters_by_status": by_status,
        "charters_by_kind": by_kind,
        "confirmed_value_cents": confirmed_value,
        "confirmed_value": format_money(confirmed_value),
        "deposits_cents": deposits,
        "deposits": format_money(deposits),
        "cancellation_fees_cents": fees,
        "cancellation_fees": format_money(fees),
        "refunds_due_cents": refunds,
        "refunds_due": format_money(refunds),
    }
