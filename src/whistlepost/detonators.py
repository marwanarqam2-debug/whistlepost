"""Detonators (fog signals): the explosives book.

A detonator is a small explosive charge clipped to the rail head;
a wheel passing over it fires it with a bang the driver cannot
miss.  In fog, when signals cannot be sighted, fogmen place them
at distant signals; in an emergency they protect a failed train
or an obstruction, three in a row on the approach side.  Because
they are explosives they live under a stricter book than any other
small store on the line: batches received into a named store with
their supplier, manufacture and expiry dates, issued only to
named competent people, signal boxes and locomotives, and every
single one accounted for until it is exploded, returned,
quarantined or disposed of under witness.

The accounting is a movement ledger and nothing else.  Every
quantity change -- receipt, issue, return, explosion, misfire
recovery, loss, quarantine, release, disposal, transfer,
stocktake adjustment -- is a row in ``detonator_movements``
carrying one signed delta per bucket (in store, out on issue, in
quarantine, consumed, disposed, lost).  Stock in a store, the
outstanding balance of an issue and what is left in a quarantine
lot are all ``SUM()`` over that ledger, derived at read time, so
no counter can drift from the book and no balance can be talked
below nothing: a movement that would take a bucket negative is
refused inside the same ``BEGIN IMMEDIATE`` transaction that
re-reads the balance.

The rules the book enforces: expired stock is never issued (and
a sweep moves it to quarantine), issues draw the earliest-expiry
batch first, a store with an unresolved stocktake discrepancy or
a failed inspection issues nothing, custodians hold a live
competency for the destination they are taking stock to, fog
working is placed against a fog observation that actually
warrants it, protection is three detonators or it is not
protection, a misfire waits its half hour before anybody goes
near it and raises an incident, damaged or expired returns go
straight to quarantine rather than back on the shelf, and
disposal needs an authorised station master, a different witness
and a certificate reference.  Minimum stock per store is watched
on usable (unexpired, unquarantined) stock only, because a shelf
of expired detonators is not cover for the next fog.

Moments are naive local datetimes stored as ISO text to the
minute, quantities are whole detonators, money is integer cents.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from .crew import get_person, require_competency
from .errors import ConflictError, ValidationError, conflict_or_validation
from .incidents import report_incident
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .signalling import get_asset
from .stock import get_locomotive
from .store import Store, get_record, next_code, now_iso, parse_stored_date
from .values import (
    format_money,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)
from .weather import get_observation

Ref = str | int

STORE_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("closed",),
    "closed": ("active",),
}
HOLDER_KINDS = ("person", "signal_box", "locomotive")
ISSUE_PURPOSES = ("fog_working", "protection", "standing_stock", "training")
USE_PURPOSES = ("fog_working", "protection", "testing")
# A placing is a pattern, not a gesture: fog working puts a pair
# at the distant, protection is the rule-book three, and even a
# test firing is recorded as the one it was.
MIN_PLACED = {"fog_working": 2, "protection": 3, "testing": 1}
USE_STATUSES = (
    "placed",
    "partially_exploded",
    "exploded",
    "misfired",
    "recovered",
    "removed",
    "closed",
)
USE_LIVE = ("placed", "partially_exploded", "misfired")
QUARANTINE_REASONS = ("expired", "damaged", "water_damaged", "suspect", "misfire")
# Reasons whose stock may never go back on the shelf, whatever a
# later inspection says: it leaves only by disposal.
NEVER_RELEASE = ("expired", "misfire")
DISPOSAL_METHODS = (
    "return_to_supplier",
    "contractor_detonation",
    "police_collection",
    "soaking",
)
DISPOSAL_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
INSPECTION_KINDS = ("inspection", "stocktake")
INSPECTION_RESULTS = ("pass", "fail", "discrepancy")
MOVEMENT_KINDS = (
    "receipt",
    "issue",
    "return",
    "return_quarantine",
    "exploded",
    "misfire_recovered",
    "lost",
    "quarantine",
    "release",
    "disposal",
    "transfer_out",
    "transfer_in",
    "stocktake_adjustment",
)
RETURN_CONDITIONS = ("good", "damaged", "water_damaged", "suspect")
# Who may take detonators out, by destination.  A signal box
# holding is a signalman's charge; a locomotive's tin belongs to
# the footplate crew and guard who will place from it.
CUSTODIAN_ROLES = {
    "person": ("signalman", "guard", "driver", "shunter"),
    "signal_box": ("signalman",),
    "locomotive": ("driver", "fireman", "guard"),
}
PLACER_ROLES = ("signalman", "guard", "driver", "shunter")
KEEPER_ROLES = ("station_master", "signalman")
MISFIRE_WAIT_MINUTES = 30  # nobody approaches a misfire sooner
MAX_ISSUE_QUANTITY = 100
MAX_CUSTODIAN_OUTSTANDING = 200
DEFAULT_DUE_BACK_DAYS = {"person": 7, "signal_box": 90, "locomotive": 90}
EXPIRY_WARN_DAYS = 90
QUARANTINE_STALE_DAYS = 30  # quarantined this long wants disposal
MAX_SHELF_LIFE_DAYS = 3653  # ten years, manufacture to expiry


def parse_moment(text: str) -> datetime:
    """Parse 'YYYY-MM-DDTHH:MM' (a space separator is also accepted)."""
    cleaned = text.strip().replace(" ", "T") if isinstance(text, str) else ""
    if "T" not in cleaned:
        raise ValidationError(f"invalid moment (want YYYY-MM-DDTHH:MM): {text!r}")
    try:
        moment = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValidationError(
            f"invalid moment (want YYYY-MM-DDTHH:MM): {text!r}"
        ) from exc
    if moment.tzinfo is not None or moment.second or moment.microsecond:
        raise ValidationError(
            f"moment must be naive local time to the minute: {text!r}"
        )
    return moment


def format_moment(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


def _moment(text: Any) -> datetime:
    return datetime.fromisoformat(str(text))


def _now(now: datetime | None) -> datetime:
    return now or datetime.now().replace(second=0, microsecond=0)


def get_detonator_store(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "detonator_stores", ref, "detonator store")


def get_batch(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "detonator_batches", ref, "detonator batch")


def get_issue(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "detonator_issues", ref, "detonator issue")


def get_use(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "detonator_uses", ref, "detonator use")


def get_quarantine(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "detonator_quarantines", ref, "quarantine lot")


def get_disposal(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "detonator_disposals", ref, "disposal")


def get_inspection(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "detonator_inspections", ref, "inspection")


def get_movement(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "detonator_movements", ref, "movement")


def _person_code(store: Store, person_id: Any) -> str | None:
    if person_id is None:
        return None
    return str(get_person(store, int(person_id))["code"])


def _require_active(person: dict[str, Any], what: str) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['code']} is {person['status']}; {what} is done" " by active staff"
        )


def _require_any_competency(
    store: Store, person: dict[str, Any], roles: tuple[str, ...], on: date
) -> str:
    """The first of ``roles`` the person holds in date, or refusal.

    ``require_competency`` answers for one role; detonator work
    accepts several, so each is tried and the refusal names them
    all rather than whichever happened to be tried last.
    """
    _require_active(person, "detonator work")
    for role in roles:
        try:
            require_competency(store, person, role, on)
        except ConflictError:
            continue
        return role
    raise ConflictError(
        f"{person['code']} holds no live {'/'.join(roles)} competency"
        f" on {on.isoformat()}; detonators go only to competent hands"
    )


def _quantity(value: int, what: str = "quantity", high: int = 10000) -> int:
    return require_int_range(value, what=what, low=1, high=high)


# ------------------------------------------------------------------
# The ledger: every balance is a sum over detonator_movements.
# ------------------------------------------------------------------

_BUCKETS = ("store", "issued", "quarantine", "consumed", "disposed", "lost")


def _bucket_sums(store: Store, where: str, params: tuple[Any, ...]) -> dict[str, int]:
    # ``where`` is a closed literal from the call sites below; the
    # values always travel as bound parameters.
    columns = ", ".join(
        f"COALESCE(SUM({bucket}_delta), 0) AS {bucket}" for bucket in _BUCKETS
    )
    row = store.one(
        f"SELECT {columns} FROM detonator_movements WHERE {where}",  # noqa: S608
        params,
    )
    return {bucket: int(row[bucket]) if row else 0 for bucket in _BUCKETS}


def batch_balances(store: Store, batch_id: int) -> dict[str, int]:
    """Where every detonator of a batch currently sits, by bucket."""
    return _bucket_sums(store, "batch_id = ?", (batch_id,))


def store_batch_balance(store: Store, batch_id: int, store_id: int) -> int:
    """Detonators of ``batch_id`` on the shelf of one store."""
    sums = _bucket_sums(store, "batch_id = ? AND store_id = ?", (batch_id, store_id))
    return sums["store"]


def store_balance(store: Store, store_id: int) -> int:
    """Everything on one store's shelves, expired or not."""
    sums = _bucket_sums(store, "store_id = ?", (store_id,))
    return sums["store"]


def issue_outstanding(store: Store, issue_id: int) -> int:
    """Detonators of an issue not yet returned, used or written off."""
    sums = _bucket_sums(store, "issue_id = ?", (issue_id,))
    return sums["issued"]


def quarantine_remaining(store: Store, quarantine_id: int) -> int:
    """Detonators still held in one quarantine lot."""
    sums = _bucket_sums(store, "quarantine_id = ?", (quarantine_id,))
    return sums["quarantine"]


def _record_movement(
    store: Store,
    *,
    batch_id: int,
    kind: str,
    quantity: int,
    at: datetime,
    by_id: int,
    store_id: int | None = None,
    other_store_id: int | None = None,
    issue_id: int | None = None,
    use_id: int | None = None,
    quarantine_id: int | None = None,
    disposal_id: int | None = None,
    inspection_id: int | None = None,
    deltas: dict[str, int] | None = None,
    reason: str = "",
) -> int:
    """Write one ledger row; the caller has already checked balances.

    ``deltas`` names the bucket changes; kinds with a fixed shape
    get it derived from ``quantity`` here so no call site can
    write an issue that forgets to take stock off the shelf.
    """
    shapes: dict[str, dict[str, int]] = {
        "receipt": {"store": quantity},
        "issue": {"store": -quantity, "issued": quantity},
        "return": {"issued": -quantity, "store": quantity},
        "return_quarantine": {"issued": -quantity, "quarantine": quantity},
        "exploded": {"issued": -quantity, "consumed": quantity},
        "misfire_recovered": {"issued": -quantity, "quarantine": quantity},
        "lost": {"issued": -quantity, "lost": quantity},
        "quarantine": {"store": -quantity, "quarantine": quantity},
        "release": {"quarantine": -quantity, "store": quantity},
        "disposal": {"quarantine": -quantity, "disposed": quantity},
        "transfer_out": {"store": -quantity},
        "transfer_in": {"store": quantity},
    }
    if deltas is None:
        if kind not in shapes:
            raise ValidationError(f"movement kind {kind!r} needs explicit deltas")
        deltas = shapes[kind]
    code = next_code(store, "detonator_movements", "DETM")
    return store.execute(
        "INSERT INTO detonator_movements (code, batch_id, store_id,"
        " other_store_id, issue_id, use_id, quarantine_id, disposal_id,"
        " inspection_id, kind, quantity, store_delta, issued_delta,"
        " quarantine_delta, consumed_delta, disposed_delta, lost_delta,"
        " at, by_id, reason, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
        " ?, ?, ?, ?)",
        (
            code,
            batch_id,
            store_id,
            other_store_id,
            issue_id,
            use_id,
            quarantine_id,
            disposal_id,
            inspection_id,
            kind,
            quantity,
            deltas.get("store", 0),
            deltas.get("issued", 0),
            deltas.get("quarantine", 0),
            deltas.get("consumed", 0),
            deltas.get("disposed", 0),
            deltas.get("lost", 0),
            format_moment(at),
            by_id,
            reason.strip()[:300],
            now_iso(),
        ),
    )


def _audit(
    store: Store,
    actor: str,
    action: str,
    entity: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    store.audit(actor, action, entity, entity_id, details)


def _batch_expired(batch: dict[str, Any], on: date) -> bool:
    return parse_stored_date(batch["expires_on"]) < on


def _store_blockers(store: Store, store_id: int) -> list[str]:
    """Reasons a store may not issue: frozen count, failed checks."""
    blockers: list[str] = []
    open_count = store.one(
        "SELECT code FROM detonator_inspections WHERE store_id = ?"
        " AND kind = 'stocktake' AND status = 'open' ORDER BY id",
        (store_id,),
    )
    if open_count is not None:
        blockers.append(
            f"stocktake {open_count['code']} found a discrepancy and"
            " is unresolved; the store is frozen until it is settled"
        )
    latest = store.one(
        "SELECT code, result, inspected_at FROM detonator_inspections"
        " WHERE store_id = ? AND kind = 'inspection'"
        " ORDER BY inspected_at DESC, id DESC",
        (store_id,),
    )
    if latest is not None and latest["result"] == "fail":
        blockers.append(
            f"inspection {latest['code']} failed on"
            f" {str(latest['inspected_at'])[:10]}; nothing issues"
            " until a fresh inspection passes"
        )
    return blockers


def _require_store_open(store: Store, row: dict[str, Any]) -> None:
    if row["status"] != "active":
        raise ConflictError(f"detonator store {row['code']} is {row['status']}")


def _require_capacity(
    store: Store, row: dict[str, Any], adding: int, what: str
) -> None:
    held = store_balance(store, int(row["id"]))
    if held + adding > int(row["capacity"]):
        raise ConflictError(
            f"{row['code']} holds {held} of its {row['capacity']}"
            f" capacity; {what} of {adding} would overfill the"
            " explosives store"
        )


# ------------------------------------------------------------------
# Views: plain dicts, balances always derived from the ledger.
# ------------------------------------------------------------------


def _store_stock_rows(store: Store, store_id: int, on: date) -> list[dict[str, Any]]:
    """Per-batch shelf balances in one store, earliest expiry first."""
    rows = store.all(
        "SELECT b.*, COALESCE(SUM(m.store_delta), 0) AS balance"
        " FROM detonator_batches b"
        " LEFT JOIN detonator_movements m"
        "   ON m.batch_id = b.id AND m.store_id = ?"
        " GROUP BY b.id HAVING balance <> 0"
        " ORDER BY b.expires_on, b.code",
        (store_id,),
    )
    return [
        {
            "batch": row["code"],
            "supplier": row["supplier"],
            "supplier_batch": row["supplier_batch"],
            "expires_on": row["expires_on"],
            "expired": _batch_expired(row, on),
            "balance": int(row["balance"]),
            "unit_cost_cents": row["unit_cost_cents"],
            "value_cents": int(row["balance"]) * int(row["unit_cost_cents"]),
        }
        for row in rows
    ]


def _last_inspection(store: Store, store_id: int, kind: str) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM detonator_inspections WHERE store_id = ?"
        " AND kind = ? ORDER BY inspected_at DESC, id DESC",
        (store_id, kind),
    )


def _store_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    on = at.date()
    stock = _store_stock_rows(store, int(row["id"]), on)
    usable = sum(int(s["balance"]) for s in stock if not s["expired"])
    expired = sum(int(s["balance"]) for s in stock if s["expired"])
    quarantined = _bucket_sums(store, "store_id = ?", (int(row["id"]),))["quarantine"]
    # Quarantine movements carry the store they were taken from,
    # but a lot recovered from the rail belongs to the issue's
    # store too, so the same sum answers for both.
    inspection = _last_inspection(store, int(row["id"]), "inspection")
    due_on: date | None = None
    if inspection is not None:
        due_on = _moment(inspection["inspected_at"]).date() + timedelta(
            days=int(row["inspection_interval_days"])
        )
    blockers = _store_blockers(store, int(row["id"]))
    problems: list[str] = list(blockers)
    if expired:
        problems.append(
            f"{expired} expired detonators still on the shelf;" " quarantine them"
        )
    if usable < int(row["min_stock"]):
        problems.append(
            f"usable stock {usable} is below the minimum" f" {row['min_stock']}"
        )
    if due_on is None:
        problems.append("never inspected")
    elif due_on < on:
        problems.append(f"inspection fell due {due_on.isoformat()}")
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "station": get_station(store, int(row["station_id"]))["code"],
        "location": row["location"],
        "keeper": _person_code(store, row["keeper_id"]),
        "status": row["status"],
        "min_stock": row["min_stock"],
        "capacity": row["capacity"],
        "inspection_interval_days": row["inspection_interval_days"],
        "on_shelf": usable + expired,
        "usable_stock": usable,
        "expired_on_shelf": expired,
        "quarantined": quarantined,
        "low_stock": usable < int(row["min_stock"]),
        "shortfall": max(0, int(row["min_stock"]) - usable),
        "stock_value_cents": sum(int(s["value_cents"]) for s in stock),
        "stock": stock,
        "last_inspection": inspection["code"] if inspection else None,
        "last_inspection_result": inspection["result"] if inspection else None,
        "inspection_due_on": due_on.isoformat() if due_on else None,
        "inspection_overdue": due_on is None or due_on < on,
        "issue_blockers": blockers,
        "compliant": not problems,
        "problems": problems,
        "closed_at": row["closed_at"],
        "close_reason": row["close_reason"] or None,
        "notes": row["notes"] or None,
    }


def _batch_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    on = at.date()
    balances = batch_balances(store, int(row["id"]))
    accounted = sum(balances.values())
    expires = parse_stored_date(row["expires_on"])
    expired = expires < on
    live = balances["store"] + balances["issued"] + balances["quarantine"]
    if live == 0:
        status = "exhausted"
    elif expired:
        status = "expired"
    else:
        status = "active"
    per_store = store.all(
        "SELECT s.code AS store_code,"
        " COALESCE(SUM(m.store_delta), 0) AS balance"
        " FROM detonator_movements m"
        " JOIN detonator_stores s ON s.id = m.store_id"
        " WHERE m.batch_id = ? GROUP BY s.code"
        " HAVING balance <> 0 ORDER BY s.code",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "store": get_detonator_store(store, int(row["store_id"]))["code"],
        "supplier": row["supplier"],
        "supplier_batch": row["supplier_batch"],
        "quantity_received": row["quantity_received"],
        "unit_cost_cents": row["unit_cost_cents"],
        "total_cost_cents": int(row["quantity_received"]) * int(row["unit_cost_cents"]),
        "total_cost": format_money(
            int(row["quantity_received"]) * int(row["unit_cost_cents"])
        ),
        "manufactured_on": row["manufactured_on"],
        "expires_on": row["expires_on"],
        "days_to_expiry": (expires - on).days,
        "expired": expired,
        "expiring_soon": not expired and (expires - on).days <= EXPIRY_WARN_DAYS,
        "received_at": row["received_at"],
        "received_by": _person_code(store, row["received_by_id"]),
        "status": status,
        "in_store": balances["store"],
        "issued": balances["issued"],
        "quarantined": balances["quarantine"],
        "consumed": balances["consumed"],
        "disposed": balances["disposed"],
        "lost": balances["lost"],
        "accounted": accounted,
        "unaccounted": int(row["quantity_received"]) - accounted,
        "by_store": [
            {"store": r["store_code"], "balance": int(r["balance"])} for r in per_store
        ],
        "notes": row["notes"] or None,
    }


def _holder_label(store: Store, row: dict[str, Any]) -> str:
    if row["holder_kind"] == "person":
        return str(_person_code(store, row["person_id"]))
    if row["holder_kind"] == "signal_box":
        return str(get_asset(store, int(row["signal_asset_id"]))["code"])
    return str(get_locomotive(store, int(row["locomotive_id"]))["number"])


def _placed_live(store: Store, issue_id: int) -> int:
    """Detonators of an issue currently clipped to a rail head."""
    total = 0
    for use in store.all(
        "SELECT * FROM detonator_uses WHERE issue_id = ?", (issue_id,)
    ):
        total += (
            int(use["quantity"])
            - int(use["exploded_quantity"])
            - int(use["misfired_quantity"])
            - int(use["removed_quantity"])
        )
    return total


def _issue_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    outstanding = issue_outstanding(store, int(row["id"]))
    placed = _placed_live(store, int(row["id"]))
    batch = get_batch(store, int(row["batch_id"]))
    if row["status"] == "closed" or outstanding == 0:
        status = "closed"
    elif outstanding < int(row["quantity"]):
        status = "partially_returned"
    else:
        status = "open"
    return {
        "id": row["id"],
        "code": row["code"],
        "batch": batch["code"],
        "batch_expires_on": batch["expires_on"],
        "batch_expired": _batch_expired(batch, at.date()),
        "store": get_detonator_store(store, int(row["store_id"]))["code"],
        "holder_kind": row["holder_kind"],
        "holder": _holder_label(store, row),
        "custodian": _person_code(store, row["custodian_id"]),
        "quantity": row["quantity"],
        "outstanding": outstanding,
        "placed_on_rail": placed,
        "available_to_place": outstanding - placed,
        "purpose": row["purpose"],
        "issued_at": row["issued_at"],
        "issued_by": _person_code(store, row["issued_by_id"]),
        "due_back_on": row["due_back_on"],
        "overdue": status != "closed"
        and str(row["due_back_on"]) < at.date().isoformat(),
        "status": status,
        "closed_at": row["closed_at"],
        "notes": row["notes"] or None,
    }


def _use_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    issue = get_issue(store, int(row["issue_id"]))
    placed_remaining = (
        int(row["quantity"])
        - int(row["exploded_quantity"])
        - int(row["misfired_quantity"])
        - int(row["removed_quantity"])
    )
    misfire_pending = int(row["misfired_quantity"]) - int(row["recovered_quantity"])
    safe_after: datetime | None = None
    if row["misfired_at"] is not None:
        safe_after = _moment(row["misfired_at"]) + timedelta(
            minutes=MISFIRE_WAIT_MINUTES
        )
    incident_code = None
    if row["incident_id"] is not None:
        incident = store.one(
            "SELECT code FROM incidents WHERE id = ?", (row["incident_id"],)
        )
        incident_code = incident["code"] if incident else None
    weather_code = None
    visibility = None
    if row["weather_observation_id"] is not None:
        observation = get_observation(store, int(row["weather_observation_id"]))
        weather_code = observation["code"]
        visibility = observation["visibility_m"]
    return {
        "id": row["id"],
        "code": row["code"],
        "issue": issue["code"],
        "batch": get_batch(store, int(issue["batch_id"]))["code"],
        "purpose": row["purpose"],
        "quantity": row["quantity"],
        "exploded_quantity": row["exploded_quantity"],
        "misfired_quantity": row["misfired_quantity"],
        "recovered_quantity": row["recovered_quantity"],
        "removed_quantity": row["removed_quantity"],
        "placed_remaining": placed_remaining,
        "misfire_pending": misfire_pending,
        "status": row["status"],
        "station": (
            get_station(store, int(row["station_id"]))["code"]
            if row["station_id"] is not None
            else None
        ),
        "section": (
            get_section(store, int(row["section_id"]))["code"]
            if row["section_id"] is not None
            else None
        ),
        "milepost_m": row["milepost_m"],
        "weather_observation": weather_code,
        "visibility_m": visibility,
        "placed_at": row["placed_at"],
        "placed_by": _person_code(store, row["placed_by_id"]),
        "outcome_at": row["outcome_at"],
        "outcome_by": _person_code(store, row["outcome_by_id"]),
        "misfired_at": row["misfired_at"],
        "misfire_safe_after": (format_moment(safe_after) if safe_after else None),
        "misfire_wait_remaining_minutes": (
            max(0, int((safe_after - at).total_seconds() // 60))
            if safe_after is not None and misfire_pending
            else 0
        ),
        "incident": incident_code,
        "notes": row["notes"] or None,
    }


def _quarantine_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    sums = _bucket_sums(store, "quarantine_id = ?", (int(row["id"]),))
    remaining = sums["quarantine"]
    released = -sum(
        int(r["quarantine_delta"])
        for r in store.all(
            "SELECT quarantine_delta FROM detonator_movements"
            " WHERE quarantine_id = ? AND kind = 'release'",
            (row["id"],),
        )
    )
    disposed = sums["disposed"]
    if remaining == 0 and disposed and not released:
        status = "disposed"
    elif remaining == 0:
        status = "cleared"
    elif released or disposed:
        status = "partially_cleared"
    else:
        status = "quarantined"
    planned = store.one(
        "SELECT COALESCE(SUM(quantity), 0) AS n FROM detonator_disposals"
        " WHERE quarantine_id = ? AND status = 'planned'",
        (row["id"],),
    )
    age_days = (at.date() - _moment(row["quarantined_at"]).date()).days
    return {
        "id": row["id"],
        "code": row["code"],
        "batch": get_batch(store, int(row["batch_id"]))["code"],
        "store": get_detonator_store(store, int(row["store_id"]))["code"],
        "quantity": row["quantity"],
        "remaining": remaining,
        "released": released,
        "disposed": disposed,
        "planned_for_disposal": int(planned["n"]) if planned else 0,
        "reason": row["reason"],
        "releasable": row["reason"] not in NEVER_RELEASE and remaining > 0,
        "quarantined_at": row["quarantined_at"],
        "quarantined_by": _person_code(store, row["quarantined_by_id"]),
        "age_days": age_days,
        "stale": remaining > 0 and age_days > QUARANTINE_STALE_DAYS,
        "status": status,
        "issue": (
            get_issue(store, int(row["issue_id"]))["code"]
            if row["issue_id"] is not None
            else None
        ),
        "use": (
            get_use(store, int(row["use_id"]))["code"]
            if row["use_id"] is not None
            else None
        ),
        "notes": row["notes"] or None,
    }


def _disposal_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    quarantine = get_quarantine(store, int(row["quarantine_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "quarantine": quarantine["code"],
        "batch": get_batch(store, int(quarantine["batch_id"]))["code"],
        "quantity": row["quantity"],
        "method": row["method"],
        "authorised_by": _person_code(store, row["authorised_by_id"]),
        "witness": _person_code(store, row["witness_id"]),
        "planned_for": row["planned_for"],
        "status": row["status"],
        "completed_at": row["completed_at"],
        "completed_by": _person_code(store, row["completed_by_id"]),
        "certificate_ref": row["certificate_ref"] or None,
        "cancel_reason": row["cancel_reason"] or None,
        "overdue": row["status"] == "planned"
        and str(row["planned_for"]) < at.date().isoformat(),
        "notes": row["notes"] or None,
    }


def _inspection_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    lines = store.all(
        "SELECT l.*, b.code AS batch_code FROM detonator_stocktake_lines l"
        " JOIN detonator_batches b ON b.id = l.batch_id"
        " WHERE l.inspection_id = ? ORDER BY b.code",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "store": get_detonator_store(store, int(row["store_id"]))["code"],
        "kind": row["kind"],
        "inspector": _person_code(store, row["inspector_id"]),
        "second_checker": _person_code(store, row["second_checker_id"]),
        "inspected_at": row["inspected_at"],
        "security_ok": (
            bool(row["security_ok"]) if row["security_ok"] is not None else None
        ),
        "signage_ok": (
            bool(row["signage_ok"]) if row["signage_ok"] is not None else None
        ),
        "segregation_ok": (
            bool(row["segregation_ok"]) if row["segregation_ok"] is not None else None
        ),
        "dry_ok": bool(row["dry_ok"]) if row["dry_ok"] is not None else None,
        "expected_quantity": row["expected_quantity"],
        "counted_quantity": row["counted_quantity"],
        "discrepancy": row["discrepancy"],
        "result": row["result"],
        "status": row["status"],
        "findings": row["findings"] or None,
        "resolved_at": row["resolved_at"],
        "resolved_by": _person_code(store, row["resolved_by_id"]),
        "resolution": row["resolution"] or None,
        "lines": [
            {
                "batch": line["batch_code"],
                "expected_quantity": line["expected_quantity"],
                "counted_quantity": line["counted_quantity"],
                "discrepancy": line["discrepancy"],
            }
            for line in lines
        ],
    }


def _movement_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    def code_of(table: str, row_id: Any) -> str | None:
        if row_id is None:
            return None
        found = store.one(
            f"SELECT code FROM {table} WHERE id = ?",  # noqa: S608
            (int(row_id),),
        )
        return str(found["code"]) if found else None

    return {
        "id": row["id"],
        "code": row["code"],
        "batch": code_of("detonator_batches", row["batch_id"]),
        "store": code_of("detonator_stores", row["store_id"]),
        "other_store": code_of("detonator_stores", row["other_store_id"]),
        "issue": code_of("detonator_issues", row["issue_id"]),
        "use": code_of("detonator_uses", row["use_id"]),
        "quarantine": code_of("detonator_quarantines", row["quarantine_id"]),
        "disposal": code_of("detonator_disposals", row["disposal_id"]),
        "inspection": code_of("detonator_inspections", row["inspection_id"]),
        "kind": row["kind"],
        "quantity": row["quantity"],
        "store_delta": row["store_delta"],
        "issued_delta": row["issued_delta"],
        "quarantine_delta": row["quarantine_delta"],
        "consumed_delta": row["consumed_delta"],
        "disposed_delta": row["disposed_delta"],
        "lost_delta": row["lost_delta"],
        "at": row["at"],
        "by": _person_code(store, row["by_id"]),
        "reason": row["reason"] or None,
    }


# ------------------------------------------------------------------
# Stores and batches.
# ------------------------------------------------------------------


def add_store(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    station_ref: Ref,
    location: str,
    keeper_ref: Ref,
    min_stock: int = 24,
    capacity: int = 500,
    inspection_interval_days: int = 30,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Register an explosives store under a named keeper."""
    actor = require_actor(actor)
    at = _now(at)
    code = normalize_code(code, what="detonator store code")
    name = require_text(name, what="store name", max_len=120)
    location = require_text(location, what="storage location", max_len=200)
    require_int_range(min_stock, what="min_stock", low=0, high=10000)
    require_int_range(capacity, what="capacity", low=1, high=100000)
    require_int_range(
        inspection_interval_days,
        what="inspection_interval_days",
        low=1,
        high=366,
    )
    if min_stock > capacity:
        raise ValidationError(f"minimum stock {min_stock} exceeds capacity {capacity}")
    with store.write():
        station = get_station(store, station_ref)
        if station["status"] == "closed":
            raise ConflictError(
                f"{station['code']} is closed; explosives are not"
                " stored at a closed station"
            )
        keeper = get_person(store, keeper_ref)
        _require_any_competency(store, keeper, KEEPER_ROLES, at.date())
        try:
            store_id = store.execute(
                "INSERT INTO detonator_stores (code, name, station_id,"
                " location, keeper_id, min_stock, capacity,"
                " inspection_interval_days, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    station["id"],
                    location,
                    keeper["id"],
                    min_stock,
                    capacity,
                    inspection_interval_days,
                    notes.strip()[:500],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"detonator store code already exists: {code}"
            ) from exc
        _audit(
            store,
            actor,
            "detonator.store.add",
            "detonator_store",
            store_id,
            {"code": code, "station": station["code"]},
        )
        return _store_view(store, get_detonator_store(store, store_id), at)


def set_store_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Close a store (empty shelves only) or bring it back."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_detonator_store(store, ref)
        check_transition("detonator store", row["status"], status, STORE_STATUSES)
        if status == "closed":
            reason = require_text(reason, what="close reason", max_len=300)
            held = store_balance(store, int(row["id"]))
            quarantined = _bucket_sums(store, "store_id = ?", (int(row["id"]),))[
                "quarantine"
            ]
            open_issues = store.one(
                "SELECT COUNT(*) AS n FROM detonator_issues"
                " WHERE store_id = ? AND status = 'open'",
                (row["id"],),
            )
            if held or quarantined or (open_issues and int(open_issues["n"])):
                raise ConflictError(
                    f"{row['code']} still holds {held} on the shelf,"
                    f" {quarantined} in quarantine and"
                    f" {int(open_issues['n']) if open_issues else 0}"
                    " open issues; clear the book before closing"
                )
            store.execute(
                "UPDATE detonator_stores SET status = 'closed',"
                " closed_at = ?, close_reason = ? WHERE id = ?",
                (format_moment(at), reason, row["id"]),
            )
        else:
            station = get_station(store, int(row["station_id"]))
            if station["status"] == "closed":
                raise ConflictError(
                    f"{station['code']} is closed; the store stays shut"
                )
            store.execute(
                "UPDATE detonator_stores SET status = 'active',"
                " closed_at = NULL, close_reason = '' WHERE id = ?",
                (row["id"],),
            )
        _audit(
            store,
            actor,
            "detonator.store.status",
            "detonator_store",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _store_view(store, get_detonator_store(store, row["id"]), at)


def set_minimum(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    min_stock: int,
    by_ref: Ref,
    capacity: int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Reset a store's minimum (and optionally capacity) holding."""
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(min_stock, what="min_stock", low=0, high=10000)
    if capacity is not None:
        require_int_range(capacity, what="capacity", low=1, high=100000)
    with store.write():
        row = get_detonator_store(store, ref)
        _require_store_open(store, row)
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        new_capacity = capacity if capacity is not None else int(row["capacity"])
        if min_stock > new_capacity:
            raise ValidationError(
                f"minimum stock {min_stock} exceeds capacity {new_capacity}"
            )
        held = store_balance(store, int(row["id"]))
        if new_capacity < held:
            raise ConflictError(
                f"{row['code']} holds {held}; capacity cannot be set"
                f" below the shelf at {new_capacity}"
            )
        store.execute(
            "UPDATE detonator_stores SET min_stock = ?, capacity = ?" " WHERE id = ?",
            (min_stock, new_capacity, row["id"]),
        )
        _audit(
            store,
            actor,
            "detonator.store.minimum",
            "detonator_store",
            int(row["id"]),
            {"code": row["code"], "min_stock": min_stock},
        )
        return _store_view(store, get_detonator_store(store, row["id"]), at)


def receive_batch(
    store: Store,
    actor: str | None,
    *,
    store_ref: Ref,
    supplier: str,
    supplier_batch: str,
    quantity: int,
    manufactured_on: date,
    expires_on: date,
    received_by_ref: Ref,
    unit_cost_cents: int = 0,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Book a delivered batch into a store; the receipt movement
    is the one place stock enters the ledger."""
    actor = require_actor(actor)
    at = _now(at)
    supplier = require_text(supplier, what="supplier", max_len=120)
    supplier_batch = require_text(supplier_batch, what="supplier batch", max_len=60)
    _quantity(quantity)
    require_int_range(unit_cost_cents, what="unit_cost_cents", low=0, high=1000000)
    if expires_on <= manufactured_on:
        raise ValidationError("expiry must be after manufacture")
    if (expires_on - manufactured_on).days > MAX_SHELF_LIFE_DAYS:
        raise ValidationError(
            "shelf life over ten years is not credible for a detonator"
        )
    if manufactured_on > at.date():
        raise ValidationError("manufacture date is in the future")
    if expires_on < at.date():
        raise ConflictError(
            f"batch expired {expires_on.isoformat()}; expired"
            " explosives are refused at the door, not booked in"
        )
    with store.write():
        row = get_detonator_store(store, store_ref)
        _require_store_open(store, row)
        blockers = _store_blockers(store, int(row["id"]))
        if any("frozen" in blocker for blocker in blockers):
            raise ConflictError(blockers[0])
        receiver = get_person(store, received_by_ref)
        _require_any_competency(store, receiver, KEEPER_ROLES, at.date())
        _require_capacity(store, row, quantity, "a receipt")
        code = next_code(store, "detonator_batches", "DETB")
        try:
            batch_id = store.execute(
                "INSERT INTO detonator_batches (code, store_id, supplier,"
                " supplier_batch, quantity_received, unit_cost_cents,"
                " manufactured_on, expires_on, received_at,"
                " received_by_id, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    row["id"],
                    supplier,
                    supplier_batch,
                    quantity,
                    unit_cost_cents,
                    manufactured_on.isoformat(),
                    expires_on.isoformat(),
                    format_moment(at),
                    receiver["id"],
                    notes.strip()[:500],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc,
                f"supplier batch already booked in: {supplier}" f" {supplier_batch}",
            ) from exc
        _record_movement(
            store,
            batch_id=batch_id,
            kind="receipt",
            quantity=quantity,
            at=at,
            by_id=int(receiver["id"]),
            store_id=int(row["id"]),
            reason=f"{supplier} {supplier_batch}",
        )
        _audit(
            store,
            actor,
            "detonator.batch.receive",
            "detonator_batch",
            batch_id,
            {"code": code, "store": row["code"], "quantity": quantity},
        )
        return _batch_view(store, get_batch(store, batch_id), at)


def transfer(
    store: Store,
    actor: str | None,
    *,
    batch_ref: Ref,
    from_store_ref: Ref,
    to_store_ref: Ref,
    quantity: int,
    by_ref: Ref,
    reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Move shelf stock between stores as a matched pair of
    movements, so each store's balance stays a ledger sum."""
    actor = require_actor(actor)
    at = _now(at)
    _quantity(quantity)
    with store.write():
        batch = get_batch(store, batch_ref)
        source = get_detonator_store(store, from_store_ref)
        dest = get_detonator_store(store, to_store_ref)
        if source["id"] == dest["id"]:
            raise ValidationError("transfer needs two different stores")
        _require_store_open(store, source)
        _require_store_open(store, dest)
        for row in (source, dest):
            blockers = _store_blockers(store, int(row["id"]))
            if any("frozen" in blocker for blocker in blockers):
                raise ConflictError(blockers[0])
        if _batch_expired(batch, at.date()):
            raise ConflictError(
                f"{batch['code']} expired {batch['expires_on']};"
                " expired stock is quarantined, not transferred"
            )
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        balance = store_batch_balance(store, int(batch["id"]), int(source["id"]))
        if quantity > balance:
            raise ConflictError(
                f"{source['code']} holds {balance} of {batch['code']};"
                f" cannot transfer {quantity}"
            )
        _require_capacity(store, dest, quantity, "a transfer")
        _record_movement(
            store,
            batch_id=int(batch["id"]),
            kind="transfer_out",
            quantity=quantity,
            at=at,
            by_id=int(by["id"]),
            store_id=int(source["id"]),
            other_store_id=int(dest["id"]),
            reason=reason,
        )
        _record_movement(
            store,
            batch_id=int(batch["id"]),
            kind="transfer_in",
            quantity=quantity,
            at=at,
            by_id=int(by["id"]),
            store_id=int(dest["id"]),
            other_store_id=int(source["id"]),
            reason=reason,
        )
        _audit(
            store,
            actor,
            "detonator.transfer",
            "detonator_batch",
            int(batch["id"]),
            {
                "batch": batch["code"],
                "from": source["code"],
                "to": dest["code"],
                "quantity": quantity,
            },
        )
        return {
            "batch": _batch_view(store, batch, at),
            "from_store": _store_view(store, source, at),
            "to_store": _store_view(store, dest, at),
            "quantity": quantity,
        }


# ------------------------------------------------------------------
# Issues, returns and losses.
# ------------------------------------------------------------------


def _custodian_outstanding(store: Store, custodian_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(m.issued_delta), 0) AS n"
        " FROM detonator_movements m"
        " JOIN detonator_issues i ON i.id = m.issue_id"
        " WHERE i.custodian_id = ?",
        (custodian_id,),
    )
    return int(row["n"]) if row else 0


def _close_issue_if_settled(store: Store, issue_id: int, at: datetime) -> None:
    row = get_issue(store, issue_id)
    if row["status"] == "open" and issue_outstanding(store, issue_id) == 0:
        store.execute(
            "UPDATE detonator_issues SET status = 'closed',"
            " closed_at = ? WHERE id = ?",
            (format_moment(at), issue_id),
        )


def issue(
    store: Store,
    actor: str | None,
    *,
    batch_ref: Ref,
    store_ref: Ref,
    quantity: int,
    issued_by_ref: Ref,
    custodian_ref: Ref | None = None,
    person_ref: Ref | None = None,
    signal_box_ref: Ref | None = None,
    locomotive_ref: Ref | None = None,
    purpose: str = "standing_stock",
    due_back_on: date | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Issue detonators to a person, a signal box or a locomotive.

    Exactly one destination, under a custodian competent for that
    destination; the batch must be the earliest-expiry usable
    stock on that store's shelf, because detonators are used in
    the order they age.
    """
    actor = require_actor(actor)
    at = _now(at)
    _quantity(quantity, high=MAX_ISSUE_QUANTITY)
    require_choice(purpose, ISSUE_PURPOSES, "purpose")
    destinations = [
        kind
        for kind, ref in (
            ("person", person_ref),
            ("signal_box", signal_box_ref),
            ("locomotive", locomotive_ref),
        )
        if ref is not None
    ]
    if len(destinations) != 1:
        raise ValidationError(
            "name exactly one destination: a person, a signal box" " or a locomotive"
        )
    holder_kind = destinations[0]
    if due_back_on is not None and due_back_on < at.date():
        raise ValidationError("due-back date is before the issue")
    with store.write():
        batch = get_batch(store, batch_ref)
        row = get_detonator_store(store, store_ref)
        _require_store_open(store, row)
        blockers = _store_blockers(store, int(row["id"]))
        if blockers:
            raise ConflictError(blockers[0])
        if _batch_expired(batch, at.date()):
            raise ConflictError(
                f"{batch['code']} expired {batch['expires_on']};"
                " expired detonators are never issued"
            )
        balance = store_batch_balance(store, int(batch["id"]), int(row["id"]))
        if quantity > balance:
            raise ConflictError(
                f"{row['code']} holds {balance} of {batch['code']};"
                f" cannot issue {quantity}"
            )
        earlier = [
            stock_row
            for stock_row in _store_stock_rows(store, int(row["id"]), at.date())
            if not stock_row["expired"]
            and str(stock_row["expires_on"]) < str(batch["expires_on"])
            and int(stock_row["balance"]) > 0
        ]
        if earlier:
            first = earlier[0]
            raise ConflictError(
                f"{first['batch']} expires {first['expires_on']},"
                f" before {batch['code']} ({batch['expires_on']}),"
                f" with {first['balance']} on the shelf; issue the"
                " earliest-expiry batch first"
            )
        issuer = get_person(store, issued_by_ref)
        _require_any_competency(store, issuer, KEEPER_ROLES, at.date())
        person_id = signal_asset_id = locomotive_id = None
        if holder_kind == "person":
            holder = get_person(store, person_ref)  # type: ignore[arg-type]
            if custodian_ref is not None:
                custodian = get_person(store, custodian_ref)
                if custodian["id"] != holder["id"]:
                    raise ValidationError(
                        "a personal issue is in that person's own charge"
                    )
            custodian = holder
            person_id = int(holder["id"])
        elif holder_kind == "signal_box":
            asset = get_asset(store, signal_box_ref)  # type: ignore[arg-type]
            if asset["kind"] != "signal_box":
                raise ConflictError(
                    f"{asset['code']} is a {asset['kind']}, not a signal box"
                )
            if asset["status"] != "active":
                raise ConflictError(f"signal box {asset['code']} is {asset['status']}")
            if custodian_ref is None:
                raise ValidationError(
                    "a signal box issue needs its signalman as custodian"
                )
            custodian = get_person(store, custodian_ref)
            signal_asset_id = int(asset["id"])
        else:
            loco = get_locomotive(store, locomotive_ref)  # type: ignore[arg-type]
            if loco["status"] == "withdrawn":
                raise ConflictError(
                    f"{loco['number']} is withdrawn; its detonator"
                    " tin is not replenished"
                )
            if custodian_ref is None:
                raise ValidationError("a locomotive issue needs a footplate custodian")
            custodian = get_person(store, custodian_ref)
            locomotive_id = int(loco["id"])
        _require_any_competency(
            store, custodian, CUSTODIAN_ROLES[holder_kind], at.date()
        )
        outstanding = _custodian_outstanding(store, int(custodian["id"]))
        if outstanding + quantity > MAX_CUSTODIAN_OUTSTANDING:
            raise ConflictError(
                f"{custodian['code']} already answers for"
                f" {outstanding} detonators; the charge limit is"
                f" {MAX_CUSTODIAN_OUTSTANDING}"
            )
        due = due_back_on or (
            at.date() + timedelta(days=DEFAULT_DUE_BACK_DAYS[holder_kind])
        )
        code = next_code(store, "detonator_issues", "DETI")
        issue_id = store.execute(
            "INSERT INTO detonator_issues (code, batch_id, store_id,"
            " holder_kind, person_id, signal_asset_id, locomotive_id,"
            " custodian_id, quantity, purpose, issued_at, issued_by_id,"
            " due_back_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                batch["id"],
                row["id"],
                holder_kind,
                person_id,
                signal_asset_id,
                locomotive_id,
                custodian["id"],
                quantity,
                purpose,
                format_moment(at),
                issuer["id"],
                due.isoformat(),
                notes.strip()[:500],
                now_iso(),
            ),
        )
        _record_movement(
            store,
            batch_id=int(batch["id"]),
            kind="issue",
            quantity=quantity,
            at=at,
            by_id=int(issuer["id"]),
            store_id=int(row["id"]),
            issue_id=issue_id,
            reason=purpose,
        )
        _audit(
            store,
            actor,
            "detonator.issue",
            "detonator_issue",
            issue_id,
            {
                "code": code,
                "batch": batch["code"],
                "holder_kind": holder_kind,
                "custodian": custodian["code"],
                "quantity": quantity,
            },
        )
        return _issue_view(store, get_issue(store, issue_id), at)


def _open_issue(store: Store, ref: Ref) -> dict[str, Any]:
    row = get_issue(store, ref)
    if row["status"] != "open":
        raise ConflictError(f"issue {row['code']} is closed")
    return row


def _new_quarantine_lot(
    store: Store,
    *,
    batch_id: int,
    store_id: int,
    quantity: int,
    reason: str,
    by_id: int,
    at: datetime,
    issue_id: int | None = None,
    use_id: int | None = None,
    notes: str = "",
) -> int:
    code = next_code(store, "detonator_quarantines", "DETQ")
    return store.execute(
        "INSERT INTO detonator_quarantines (code, batch_id, store_id,"
        " quantity, reason, quarantined_at, quarantined_by_id,"
        " issue_id, use_id, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            batch_id,
            store_id,
            quantity,
            reason,
            format_moment(at),
            by_id,
            issue_id,
            use_id,
            notes.strip()[:500],
            now_iso(),
        ),
    )


def return_stock(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    quantity: int,
    by_ref: Ref,
    condition: str = "good",
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Take detonators back from an issue.

    Sound stock returns to the shelf of the store it left;
    damaged, wet or suspect stock -- and anything whose batch has
    expired while it was out -- goes straight into quarantine and
    never touches the shelf.
    """
    actor = require_actor(actor)
    at = _now(at)
    _quantity(quantity)
    require_choice(condition, RETURN_CONDITIONS, "condition")
    with store.write():
        row = _open_issue(store, ref)
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        if at < _moment(row["issued_at"]):
            raise ValidationError("return predates the issue")
        outstanding = issue_outstanding(store, int(row["id"]))
        placed = _placed_live(store, int(row["id"]))
        returnable = outstanding - placed
        if quantity > returnable:
            raise ConflictError(
                f"{row['code']} has {outstanding} outstanding,"
                f" {placed} of them on the rail; only {returnable}"
                f" can come back, not {quantity}"
            )
        batch = get_batch(store, int(row["batch_id"]))
        quarantine_code = None
        if condition == "good" and not _batch_expired(batch, at.date()):
            dest = get_detonator_store(store, int(row["store_id"]))
            _require_capacity(store, dest, quantity, "a return")
            _record_movement(
                store,
                batch_id=int(batch["id"]),
                kind="return",
                quantity=quantity,
                at=at,
                by_id=int(by["id"]),
                store_id=int(row["store_id"]),
                issue_id=int(row["id"]),
                reason=notes,
            )
        else:
            reason = "expired" if condition == "good" else condition
            lot_id = _new_quarantine_lot(
                store,
                batch_id=int(batch["id"]),
                store_id=int(row["store_id"]),
                quantity=quantity,
                reason=reason,
                by_id=int(by["id"]),
                at=at,
                issue_id=int(row["id"]),
                notes=notes,
            )
            quarantine_code = get_quarantine(store, lot_id)["code"]
            _record_movement(
                store,
                batch_id=int(batch["id"]),
                kind="return_quarantine",
                quantity=quantity,
                at=at,
                by_id=int(by["id"]),
                store_id=int(row["store_id"]),
                issue_id=int(row["id"]),
                quarantine_id=lot_id,
                reason=reason,
            )
        _close_issue_if_settled(store, int(row["id"]), at)
        _audit(
            store,
            actor,
            "detonator.return",
            "detonator_issue",
            int(row["id"]),
            {
                "code": row["code"],
                "quantity": quantity,
                "condition": condition,
                "quarantine": quarantine_code,
            },
        )
        view = _issue_view(store, get_issue(store, row["id"]), at)
        view["returned"] = quantity
        view["quarantine"] = quarantine_code
        return view


def report_lost(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    quantity: int,
    by_ref: Ref,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Write off detonators that cannot be accounted for.

    A lost explosive is an incident, not a stock adjustment: the
    movement keeps the book honest and the incident keeps the
    railway honest.
    """
    actor = require_actor(actor)
    at = _now(at)
    _quantity(quantity)
    reason = require_text(reason, what="loss reason", max_len=500)
    with store.write():
        row = _open_issue(store, ref)
        by = get_person(store, by_ref)
        _require_active(by, "reporting a loss")
        outstanding = issue_outstanding(store, int(row["id"]))
        placed = _placed_live(store, int(row["id"]))
        if quantity > outstanding - placed:
            raise ConflictError(
                f"{row['code']} has {outstanding - placed} detonators"
                f" in hand; cannot lose {quantity}"
            )
        batch = get_batch(store, int(row["batch_id"]))
        incident = report_incident(
            store,
            actor,
            kind="other",
            severity="major",
            occurred_on=at.date(),
            occurred_min=at.hour * 60 + at.minute,
            title=f"{quantity} detonators lost from issue {row['code']}",
            description=reason,
            immediate_action=(
                "Custodian to search the route and the tin; store" " keeper notified."
            ),
            reported_by=by["code"],
            on=at.date(),
        )
        _record_movement(
            store,
            batch_id=int(batch["id"]),
            kind="lost",
            quantity=quantity,
            at=at,
            by_id=int(by["id"]),
            store_id=int(row["store_id"]),
            issue_id=int(row["id"]),
            reason=reason,
        )
        _close_issue_if_settled(store, int(row["id"]), at)
        _audit(
            store,
            actor,
            "detonator.lost",
            "detonator_issue",
            int(row["id"]),
            {
                "code": row["code"],
                "quantity": quantity,
                "incident": incident["code"],
            },
        )
        view = _issue_view(store, get_issue(store, row["id"]), at)
        view["lost"] = quantity
        view["incident"] = incident["code"]
        return view


# ------------------------------------------------------------------
# Use on the rail: placed, exploded, misfired, recovered, removed.
# ------------------------------------------------------------------


def place(
    store: Store,
    actor: str | None,
    *,
    issue_ref: Ref,
    quantity: int,
    placed_by_ref: Ref,
    purpose: str,
    station_ref: Ref | None = None,
    section_ref: Ref | None = None,
    milepost_m: int | None = None,
    weather_observation_ref: Ref | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Clip detonators to the rail head from an open issue.

    Placement changes no bucket -- the detonators are still the
    custodian's charge until they explode, come off unused or
    misfire -- but it does reserve them: what is on the rail
    cannot also be returned or placed twice.  Fog working must
    answer to a fog observation whose visibility actually
    warrants it; protection is three, spaced on the approach.
    """
    actor = require_actor(actor)
    at = _now(at)
    _quantity(quantity, high=MAX_ISSUE_QUANTITY)
    require_choice(purpose, USE_PURPOSES, "purpose")
    if quantity < MIN_PLACED[purpose]:
        raise ConflictError(
            f"{purpose.replace('_', ' ')} takes at least"
            f" {MIN_PLACED[purpose]} detonators, not {quantity}"
        )
    if (station_ref is None) == (section_ref is None):
        raise ValidationError("name exactly one of a station or a section")
    if milepost_m is not None:
        require_int_range(milepost_m, what="milepost_m", low=0, high=10000000)
    with store.write():
        row = _open_issue(store, issue_ref)
        placer = get_person(store, placed_by_ref)
        _require_any_competency(store, placer, PLACER_ROLES, at.date())
        if at < _moment(row["issued_at"]):
            raise ValidationError("placing predates the issue")
        batch = get_batch(store, int(row["batch_id"]))
        if _batch_expired(batch, at.date()):
            raise ConflictError(
                f"{batch['code']} expired {batch['expires_on']};"
                " expired detonators are not placed on the rail"
            )
        outstanding = issue_outstanding(store, int(row["id"]))
        placed = _placed_live(store, int(row["id"]))
        if quantity > outstanding - placed:
            raise ConflictError(
                f"{row['code']} has {outstanding - placed} detonators"
                f" in hand; cannot place {quantity}"
            )
        station_id = section_id = None
        if station_ref is not None:
            station = get_station(store, station_ref)
            station_id = int(station["id"])
            if (
                milepost_m is not None
                and abs(milepost_m - int(station["milepost_m"])) > 1000
            ):
                raise ConflictError(
                    f"milepost {milepost_m}m is over a kilometre from"
                    f" station {station['code']}"
                )
        else:
            section = get_section(store, section_ref)  # type: ignore[arg-type]
            section_id = int(section["id"])
            if milepost_m is not None:
                ends = [
                    get_station(store, int(section["from_station_id"])),
                    get_station(store, int(section["to_station_id"])),
                ]
                low = min(int(s["milepost_m"]) for s in ends)
                high = max(int(s["milepost_m"]) for s in ends)
                if not low <= milepost_m <= high:
                    raise ConflictError(
                        f"milepost {milepost_m}m is not on section"
                        f" {section['code']} ({low}-{high}m)"
                    )
        observation_id = None
        if purpose == "fog_working":
            if weather_observation_ref is None:
                raise ValidationError(
                    "fog working is placed against a fog observation;" " name it"
                )
            observation = get_observation(store, weather_observation_ref)
            if observation["condition"] != "fog":
                raise ConflictError(
                    f"{observation['code']} records"
                    f" {observation['condition']}, not fog"
                )
            visibility = observation["visibility_m"]
            if visibility is None or int(visibility) >= 500:
                raise ConflictError(
                    f"visibility {visibility}m is workable; fog"
                    " working is not warranted"
                )
            if str(observation["observed_on"]) != at.date().isoformat():
                raise ConflictError(
                    f"fog observation {observation['code']} is from"
                    f" {observation['observed_on']}, not today"
                )
            observation_id = int(observation["id"])
        elif weather_observation_ref is not None:
            observation_id = int(get_observation(store, weather_observation_ref)["id"])
        code = next_code(store, "detonator_uses", "DETU")
        use_id = store.execute(
            "INSERT INTO detonator_uses (code, issue_id, purpose,"
            " quantity, station_id, section_id, milepost_m,"
            " weather_observation_id, placed_at, placed_by_id, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                purpose,
                quantity,
                station_id,
                section_id,
                milepost_m,
                observation_id,
                format_moment(at),
                placer["id"],
                notes.strip()[:500],
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "detonator.place",
            "detonator_use",
            use_id,
            {"code": code, "issue": row["code"], "quantity": quantity},
        )
        return _use_view(store, get_use(store, use_id), at)


def _use_remaining(row: dict[str, Any]) -> int:
    return (
        int(row["quantity"])
        - int(row["exploded_quantity"])
        - int(row["misfired_quantity"])
        - int(row["removed_quantity"])
    )


def _refresh_use_status(store: Store, use_id: int) -> None:
    row = get_use(store, use_id)
    quantity = int(row["quantity"])
    exploded = int(row["exploded_quantity"])
    misfired = int(row["misfired_quantity"])
    recovered = int(row["recovered_quantity"])
    removed = int(row["removed_quantity"])
    remaining = _use_remaining(row)
    if remaining > 0:
        status = "partially_exploded" if exploded else "placed"
        if misfired > recovered:
            status = "misfired"
    elif exploded == quantity:
        status = "exploded"
    elif removed == quantity:
        status = "removed"
    elif misfired and recovered == misfired and not exploded and not removed:
        status = "recovered"
    elif misfired > recovered:
        status = "misfired"
    else:
        status = "closed"
    store.execute(
        "UPDATE detonator_uses SET status = ? WHERE id = ?",
        (status, use_id),
    )


def _outcome(
    store: Store,
    actor: str,
    row: dict[str, Any],
    *,
    quantity: int | None,
    by_ref: Ref,
    at: datetime,
    what: str,
) -> tuple[dict[str, Any], int]:
    by = get_person(store, by_ref)
    _require_any_competency(store, by, PLACER_ROLES, at.date())
    if at < _moment(row["placed_at"]):
        raise ValidationError(f"{what} predates the placing")
    remaining = _use_remaining(row)
    if remaining == 0:
        raise ConflictError(
            f"{row['code']} is {row['status']}; nothing is left" " on the rail"
        )
    count = remaining if quantity is None else _quantity(quantity)
    if count > remaining:
        raise ConflictError(
            f"{row['code']} has {remaining} detonators on the rail;"
            f" cannot record {count}"
        )
    return by, count


def record_explosion(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    quantity: int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record detonators fired by a passing wheel: consumed for
    good, out of every bucket but the ledger's memory."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_use(store, ref)
        by, count = _outcome(
            store,
            actor,
            row,
            quantity=quantity,
            by_ref=by_ref,
            at=at,
            what="explosion",
        )
        issue_row = get_issue(store, int(row["issue_id"]))
        store.execute(
            "UPDATE detonator_uses SET exploded_quantity ="
            " exploded_quantity + ?, outcome_at = ?,"
            " outcome_by_id = ? WHERE id = ?",
            (count, format_moment(at), by["id"], row["id"]),
        )
        _record_movement(
            store,
            batch_id=int(issue_row["batch_id"]),
            kind="exploded",
            quantity=count,
            at=at,
            by_id=int(by["id"]),
            store_id=int(issue_row["store_id"]),
            issue_id=int(issue_row["id"]),
            use_id=int(row["id"]),
            reason=notes,
        )
        _refresh_use_status(store, int(row["id"]))
        _close_issue_if_settled(store, int(issue_row["id"]), at)
        _audit(
            store,
            actor,
            "detonator.exploded",
            "detonator_use",
            int(row["id"]),
            {"code": row["code"], "quantity": count},
        )
        return _use_view(store, get_use(store, row["id"]), at)


def record_misfire(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    quantity: int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record detonators that failed to fire.

    They stay in the issued bucket -- still live explosives on
    the rail -- and the half-hour wait starts now.  A misfire is
    an incident: the next train must not find it by surprise.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_use(store, ref)
        by, count = _outcome(
            store,
            actor,
            row,
            quantity=quantity,
            by_ref=by_ref,
            at=at,
            what="misfire",
        )
        issue_row = get_issue(store, int(row["issue_id"]))
        incident = report_incident(
            store,
            actor,
            kind="other",
            severity="major",
            occurred_on=at.date(),
            occurred_min=at.hour * 60 + at.minute,
            title=f"{count} detonators misfired ({row['code']})",
            description=notes.strip()
            or "Detonators placed on the rail failed to explode.",
            immediate_action=(
                f"Keep clear for {MISFIRE_WAIT_MINUTES} minutes;"
                " recover into quarantine under a signalman."
            ),
            reported_by=by["code"],
            on=at.date(),
        )
        store.execute(
            "UPDATE detonator_uses SET misfired_quantity ="
            " misfired_quantity + ?, misfired_at = ?,"
            " outcome_at = ?, outcome_by_id = ?, incident_id = ?"
            " WHERE id = ?",
            (
                count,
                format_moment(at),
                format_moment(at),
                by["id"],
                incident["id"],
                row["id"],
            ),
        )
        _refresh_use_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "detonator.misfire",
            "detonator_use",
            int(row["id"]),
            {
                "code": row["code"],
                "quantity": count,
                "incident": incident["code"],
                "issue": issue_row["code"],
            },
        )
        view = _use_view(store, get_use(store, row["id"]), at)
        view["incident"] = incident["code"]
        return view


def recover_misfire(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Recover misfired detonators after the wait, into quarantine.

    A misfire is never returned to the shelf and never re-placed:
    it leaves the book only by witnessed disposal.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_use(store, ref)
        pending = int(row["misfired_quantity"]) - int(row["recovered_quantity"])
        if pending == 0:
            raise ConflictError(f"{row['code']} has no misfire to recover")
        by = get_person(store, by_ref)
        _require_any_competency(store, by, ("signalman", "station_master"), at.date())
        safe_after = _moment(row["misfired_at"]) + timedelta(
            minutes=MISFIRE_WAIT_MINUTES
        )
        if at < safe_after:
            raise ConflictError(
                f"misfire at {row['misfired_at']}; nobody approaches"
                f" before {format_moment(safe_after)}"
                f" ({MISFIRE_WAIT_MINUTES} minutes)"
            )
        issue_row = get_issue(store, int(row["issue_id"]))
        lot_id = _new_quarantine_lot(
            store,
            batch_id=int(issue_row["batch_id"]),
            store_id=int(issue_row["store_id"]),
            quantity=pending,
            reason="misfire",
            by_id=int(by["id"]),
            at=at,
            issue_id=int(issue_row["id"]),
            use_id=int(row["id"]),
            notes=notes,
        )
        # Status moves in the same UPDATE as the counter: the
        # schema CHECK refuses a 'misfired' row whose recovery is
        # already complete, even for the length of a statement.
        settled = (
            "recovered"
            if _use_remaining(row) == 0
            and int(row["exploded_quantity"]) == 0
            and int(row["removed_quantity"]) == 0
            else "closed"
            if _use_remaining(row) == 0
            else "placed"
        )
        store.execute(
            "UPDATE detonator_uses SET recovered_quantity ="
            " recovered_quantity + ?, outcome_at = ?,"
            " outcome_by_id = ?, status = ? WHERE id = ?",
            (pending, format_moment(at), by["id"], settled, row["id"]),
        )
        _record_movement(
            store,
            batch_id=int(issue_row["batch_id"]),
            kind="misfire_recovered",
            quantity=pending,
            at=at,
            by_id=int(by["id"]),
            store_id=int(issue_row["store_id"]),
            issue_id=int(issue_row["id"]),
            use_id=int(row["id"]),
            quarantine_id=lot_id,
            reason=notes,
        )
        _refresh_use_status(store, int(row["id"]))
        _close_issue_if_settled(store, int(issue_row["id"]), at)
        _audit(
            store,
            actor,
            "detonator.misfire.recovered",
            "detonator_use",
            int(row["id"]),
            {"code": row["code"], "quantity": pending},
        )
        view = _use_view(store, get_use(store, row["id"]), at)
        view["quarantine"] = get_quarantine(store, lot_id)["code"]
        return view


def remove_unused(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    quantity: int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Take unfired detonators off the rail, back into the
    custodian's hand; no bucket changes until they are returned."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_use(store, ref)
        by, count = _outcome(
            store,
            actor,
            row,
            quantity=quantity,
            by_ref=by_ref,
            at=at,
            what="removal",
        )
        store.execute(
            "UPDATE detonator_uses SET removed_quantity ="
            " removed_quantity + ?, outcome_at = ?,"
            " outcome_by_id = ? WHERE id = ?",
            (count, format_moment(at), by["id"], row["id"]),
        )
        _refresh_use_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "detonator.removed",
            "detonator_use",
            int(row["id"]),
            {"code": row["code"], "quantity": count, "notes": notes},
        )
        return _use_view(store, get_use(store, row["id"]), at)


# ------------------------------------------------------------------
# Quarantine and disposal.
# ------------------------------------------------------------------


def quarantine_stock(
    store: Store,
    actor: str | None,
    *,
    batch_ref: Ref,
    store_ref: Ref,
    quantity: int,
    reason: str,
    by_ref: Ref,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Move shelf stock into a quarantine lot."""
    actor = require_actor(actor)
    at = _now(at)
    _quantity(quantity)
    require_choice(reason, QUARANTINE_REASONS, "reason")
    if reason == "misfire":
        raise ValidationError(
            "a misfire reaches quarantine by recovery, not from the shelf"
        )
    with store.write():
        batch = get_batch(store, batch_ref)
        row = get_detonator_store(store, store_ref)
        _require_store_open(store, row)
        if reason == "expired" and not _batch_expired(batch, at.date()):
            raise ConflictError(
                f"{batch['code']} expires {batch['expires_on']}; it is"
                " not expired stock"
            )
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        balance = store_batch_balance(store, int(batch["id"]), int(row["id"]))
        if quantity > balance:
            raise ConflictError(
                f"{row['code']} holds {balance} of {batch['code']};"
                f" cannot quarantine {quantity}"
            )
        lot_id = _new_quarantine_lot(
            store,
            batch_id=int(batch["id"]),
            store_id=int(row["id"]),
            quantity=quantity,
            reason=reason,
            by_id=int(by["id"]),
            at=at,
            notes=notes,
        )
        _record_movement(
            store,
            batch_id=int(batch["id"]),
            kind="quarantine",
            quantity=quantity,
            at=at,
            by_id=int(by["id"]),
            store_id=int(row["id"]),
            quarantine_id=lot_id,
            reason=reason,
        )
        _audit(
            store,
            actor,
            "detonator.quarantine",
            "detonator_quarantine",
            lot_id,
            {"batch": batch["code"], "quantity": quantity, "reason": reason},
        )
        return _quarantine_view(store, get_quarantine(store, lot_id), at)


def quarantine_expired(
    store: Store,
    actor: str | None,
    *,
    by_ref: Ref,
    store_ref: Ref | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Sweep every expired shelf balance into quarantine.

    Expired stock out on issue is reported, not swept: it is in
    somebody's tin, and the book says whose.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        stores = (
            [get_detonator_store(store, store_ref)]
            if store_ref is not None
            else store.all(
                "SELECT * FROM detonator_stores WHERE status = 'active'"
                " ORDER BY code"
            )
        )
        lots: list[dict[str, Any]] = []
        swept = 0
        for row in stores:
            for stock_row in _store_stock_rows(store, int(row["id"]), at.date()):
                if not stock_row["expired"] or int(stock_row["balance"]) <= 0:
                    continue
                batch = get_batch(store, str(stock_row["batch"]))
                quantity = int(stock_row["balance"])
                lot_id = _new_quarantine_lot(
                    store,
                    batch_id=int(batch["id"]),
                    store_id=int(row["id"]),
                    quantity=quantity,
                    reason="expired",
                    by_id=int(by["id"]),
                    at=at,
                    notes=f"swept on expiry {batch['expires_on']}",
                )
                _record_movement(
                    store,
                    batch_id=int(batch["id"]),
                    kind="quarantine",
                    quantity=quantity,
                    at=at,
                    by_id=int(by["id"]),
                    store_id=int(row["id"]),
                    quarantine_id=lot_id,
                    reason="expired",
                )
                lots.append(_quarantine_view(store, get_quarantine(store, lot_id), at))
                swept += quantity
        issued_expired = [
            _issue_view(store, row, at)
            for row in store.all(
                "SELECT i.* FROM detonator_issues i"
                " JOIN detonator_batches b ON b.id = i.batch_id"
                " WHERE i.status = 'open' AND b.expires_on < ?"
                " ORDER BY i.code",
                (at.date().isoformat(),),
            )
            if issue_outstanding(store, int(row["id"])) > 0
        ]
        _audit(
            store,
            actor,
            "detonator.quarantine.expired",
            "detonator_store",
            int(stores[0]["id"]) if len(stores) == 1 else None,
            {"swept": swept, "lots": len(lots)},
        )
        return {
            "at": format_moment(at),
            "swept": swept,
            "lots": lots,
            "expired_on_issue": issued_expired,
        }


def release_quarantine(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    quantity: int | None = None,
    reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Return a quarantine lot to the shelf after examination.

    Expired and misfired stock never comes back; suspect stock
    comes back only with the reason recorded.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_quarantine(store, ref)
        if row["reason"] in NEVER_RELEASE:
            raise ConflictError(
                f"{row['code']} is {row['reason']} stock; it leaves"
                " quarantine only by disposal"
            )
        reason = require_text(reason, what="release reason", max_len=300)
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        batch = get_batch(store, int(row["batch_id"]))
        if _batch_expired(batch, at.date()):
            raise ConflictError(
                f"{batch['code']} expired {batch['expires_on']};"
                " it stays quarantined for disposal"
            )
        remaining = quarantine_remaining(store, int(row["id"]))
        count = remaining if quantity is None else _quantity(quantity)
        if count == 0 or count > remaining:
            raise ConflictError(
                f"{row['code']} holds {remaining}; cannot release {count}"
            )
        dest = get_detonator_store(store, int(row["store_id"]))
        _require_store_open(store, dest)
        _require_capacity(store, dest, count, "a release")
        _record_movement(
            store,
            batch_id=int(batch["id"]),
            kind="release",
            quantity=count,
            at=at,
            by_id=int(by["id"]),
            store_id=int(row["store_id"]),
            quarantine_id=int(row["id"]),
            reason=reason,
        )
        _audit(
            store,
            actor,
            "detonator.quarantine.release",
            "detonator_quarantine",
            int(row["id"]),
            {"code": row["code"], "quantity": count, "reason": reason},
        )
        return _quarantine_view(store, get_quarantine(store, row["id"]), at)


def plan_disposal(
    store: Store,
    actor: str | None,
    *,
    quarantine_ref: Ref,
    quantity: int,
    method: str,
    authorised_by_ref: Ref,
    witness_ref: Ref,
    planned_for: date,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Plan the witnessed destruction or removal of a lot.

    The authoriser is a station master and the witness is somebody
    else: explosives do not leave the book on one signature.
    """
    actor = require_actor(actor)
    at = _now(at)
    _quantity(quantity)
    require_choice(method, DISPOSAL_METHODS, "method")
    if planned_for < at.date():
        raise ValidationError("disposal is planned ahead, not backdated")
    with store.write():
        row = get_quarantine(store, quarantine_ref)
        authorised = get_person(store, authorised_by_ref)
        require_competency(store, authorised, "station_master", at.date())
        witness = get_person(store, witness_ref)
        _require_active(witness, "witnessing a disposal")
        if witness["id"] == authorised["id"]:
            raise ValidationError(
                "the witness must be somebody other than the authoriser"
            )
        remaining = quarantine_remaining(store, int(row["id"]))
        planned = store.one(
            "SELECT COALESCE(SUM(quantity), 0) AS n"
            " FROM detonator_disposals WHERE quarantine_id = ?"
            " AND status = 'planned'",
            (row["id"],),
        )
        committed = int(planned["n"]) if planned else 0
        if quantity > remaining - committed:
            raise ConflictError(
                f"{row['code']} holds {remaining} with {committed}"
                f" already planned; cannot plan {quantity} more"
            )
        code = next_code(store, "detonator_disposals", "DETD")
        disposal_id = store.execute(
            "INSERT INTO detonator_disposals (code, quarantine_id,"
            " quantity, method, authorised_by_id, witness_id,"
            " planned_for, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                quantity,
                method,
                authorised["id"],
                witness["id"],
                planned_for.isoformat(),
                notes.strip()[:500],
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "detonator.disposal.plan",
            "detonator_disposal",
            disposal_id,
            {"code": code, "quarantine": row["code"], "quantity": quantity},
        )
        return _disposal_view(store, get_disposal(store, disposal_id), at)


def complete_disposal(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    certificate_ref: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Complete a planned disposal under its authoriser, with the
    contractor's or authority's certificate on the record."""
    actor = require_actor(actor)
    at = _now(at)
    certificate_ref = require_text(
        certificate_ref, what="certificate reference", max_len=120
    )
    with store.write():
        row = get_disposal(store, ref)
        check_transition("disposal", row["status"], "completed", DISPOSAL_STATUSES)
        by = get_person(store, by_ref)
        if int(by["id"]) != int(row["authorised_by_id"]):
            raise ConflictError(
                "the disposal is completed by its authoriser,"
                f" {_person_code(store, row['authorised_by_id'])}"
            )
        require_competency(store, by, "station_master", at.date())
        if at.date().isoformat() < str(row["planned_for"]):
            raise ConflictError(
                f"disposal is planned for {row['planned_for']};"
                " it is not brought forward on paper"
            )
        quarantine = get_quarantine(store, int(row["quarantine_id"]))
        remaining = quarantine_remaining(store, int(quarantine["id"]))
        if int(row["quantity"]) > remaining:
            raise ConflictError(
                f"{quarantine['code']} holds {remaining}; the planned"
                f" {row['quantity']} are no longer there"
            )
        store.execute(
            "UPDATE detonator_disposals SET status = 'completed',"
            " completed_at = ?, completed_by_id = ?,"
            " certificate_ref = ? WHERE id = ?",
            (format_moment(at), by["id"], certificate_ref, row["id"]),
        )
        _record_movement(
            store,
            batch_id=int(quarantine["batch_id"]),
            kind="disposal",
            quantity=int(row["quantity"]),
            at=at,
            by_id=int(by["id"]),
            store_id=int(quarantine["store_id"]),
            quarantine_id=int(quarantine["id"]),
            disposal_id=int(row["id"]),
            reason=f"{row['method']} {certificate_ref}",
        )
        _audit(
            store,
            actor,
            "detonator.disposal.complete",
            "detonator_disposal",
            int(row["id"]),
            {"code": row["code"], "certificate": certificate_ref},
        )
        return _disposal_view(store, get_disposal(store, row["id"]), at)


def cancel_disposal(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="cancel reason", max_len=300)
    with store.write():
        row = get_disposal(store, ref)
        check_transition("disposal", row["status"], "cancelled", DISPOSAL_STATUSES)
        store.execute(
            "UPDATE detonator_disposals SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        _audit(
            store,
            actor,
            "detonator.disposal.cancel",
            "detonator_disposal",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _disposal_view(store, get_disposal(store, row["id"]), at)


# ------------------------------------------------------------------
# Inspections and stocktakes.
# ------------------------------------------------------------------


def record_inspection(
    store: Store,
    actor: str | None,
    *,
    store_ref: Ref,
    inspector_ref: Ref,
    security_ok: bool,
    signage_ok: bool,
    segregation_ok: bool,
    dry_ok: bool,
    findings: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """The periodic store inspection.

    The verdict is derived, not asserted: any failed check, or
    expired stock still on the shelf, fails the store, and a
    failed store issues nothing until a fresh inspection passes.
    The inspector is never the keeper marking their own homework.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_detonator_store(store, store_ref)
        _require_store_open(store, row)
        inspector = get_person(store, inspector_ref)
        _require_any_competency(store, inspector, KEEPER_ROLES, at.date())
        if int(inspector["id"]) == int(row["keeper_id"]):
            raise ConflictError(
                "the keeper does not inspect their own store;"
                " independence is the point of the check"
            )
        checks = {
            "security": security_ok,
            "signage": signage_ok,
            "segregation": segregation_ok,
            "dry storage": dry_ok,
        }
        failed = [name for name, ok in checks.items() if not ok]
        expired = sum(
            int(s["balance"])
            for s in _store_stock_rows(store, int(row["id"]), at.date())
            if s["expired"]
        )
        if expired:
            failed.append(f"{expired} expired on the shelf")
        result = "fail" if failed else "pass"
        note = findings.strip()
        if failed:
            summary = "Failed: " + ", ".join(failed)
            note = f"{summary}. {note}".strip()[:1000]
        code = next_code(store, "detonator_inspections", "DETN")
        inspection_id = store.execute(
            "INSERT INTO detonator_inspections (code, store_id, kind,"
            " inspector_id, inspected_at, security_ok, signage_ok,"
            " segregation_ok, dry_ok, result, status, findings,"
            " created_at) VALUES (?, ?, 'inspection', ?, ?, ?, ?, ?,"
            " ?, ?, 'closed', ?, ?)",
            (
                code,
                row["id"],
                inspector["id"],
                format_moment(at),
                int(security_ok),
                int(signage_ok),
                int(segregation_ok),
                int(dry_ok),
                result,
                note,
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "detonator.inspection",
            "detonator_inspection",
            inspection_id,
            {"code": code, "store": row["code"], "result": result},
        )
        return _inspection_view(store, get_inspection(store, inspection_id), at)


def record_stocktake(
    store: Store,
    actor: str | None,
    *,
    store_ref: Ref,
    inspector_ref: Ref,
    second_checker_ref: Ref,
    counts: dict[str, int],
    findings: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Count the shelf, batch by batch, against the ledger.

    Every batch the book says is on the shelf must be counted,
    and anything counted that the book does not know is a line
    too.  A discrepancy freezes the store until a station master
    settles it; the adjustment is then written as movements, so
    the ledger still explains every detonator.
    """
    actor = require_actor(actor)
    at = _now(at)
    if not counts:
        raise ValidationError("a stocktake counts something; give counts")
    for batch_code, counted in counts.items():
        require_int_range(counted, what=f"count for {batch_code}", low=0, high=100000)
    with store.write():
        row = get_detonator_store(store, store_ref)
        _require_store_open(store, row)
        inspector = get_person(store, inspector_ref)
        _require_any_competency(store, inspector, KEEPER_ROLES, at.date())
        if int(inspector["id"]) == int(row["keeper_id"]):
            raise ConflictError("the keeper does not count their own store")
        checker = get_person(store, second_checker_ref)
        _require_active(checker, "second-checking a stocktake")
        if checker["id"] == inspector["id"]:
            raise ValidationError(
                "the second checker is somebody other than the counter"
            )
        open_count = store.one(
            "SELECT code FROM detonator_inspections WHERE store_id = ?"
            " AND kind = 'stocktake' AND status = 'open'",
            (row["id"],),
        )
        if open_count is not None:
            raise ConflictError(
                f"stocktake {open_count['code']} is still unresolved;"
                " settle it before counting again"
            )
        shelf = {
            str(s["batch"]): int(s["balance"])
            for s in _store_stock_rows(store, int(row["id"]), at.date())
        }
        missing = [code for code in shelf if code not in counts]
        if missing:
            raise ValidationError(
                "every batch on the shelf is counted; missing"
                f" {', '.join(sorted(missing))}"
            )
        lines: list[tuple[int, int, int]] = []
        for batch_code in sorted(set(shelf) | set(counts)):
            batch = get_batch(store, batch_code)
            expected = shelf.get(batch_code, 0)
            counted = counts.get(batch_code, 0)
            lines.append((int(batch["id"]), expected, counted))
        expected_total = sum(line[1] for line in lines)
        counted_total = sum(line[2] for line in lines)
        discrepancy = counted_total - expected_total
        line_discrepancy = any(counted != expected for _, expected, counted in lines)
        result = "discrepancy" if line_discrepancy else "pass"
        status = "open" if line_discrepancy else "closed"
        code = next_code(store, "detonator_inspections", "DETN")
        inspection_id = store.execute(
            "INSERT INTO detonator_inspections (code, store_id, kind,"
            " inspector_id, second_checker_id, inspected_at,"
            " expected_quantity, counted_quantity, discrepancy,"
            " result, status, findings, created_at)"
            " VALUES (?, ?, 'stocktake', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                inspector["id"],
                checker["id"],
                format_moment(at),
                expected_total,
                counted_total,
                discrepancy,
                result,
                status,
                findings.strip()[:1000],
                now_iso(),
            ),
        )
        for batch_id, expected, counted in lines:
            store.execute(
                "INSERT INTO detonator_stocktake_lines (inspection_id,"
                " batch_id, expected_quantity, counted_quantity,"
                " discrepancy, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    inspection_id,
                    batch_id,
                    expected,
                    counted,
                    counted - expected,
                    now_iso(),
                ),
            )
        _audit(
            store,
            actor,
            "detonator.stocktake",
            "detonator_inspection",
            inspection_id,
            {
                "code": code,
                "store": row["code"],
                "expected": expected_total,
                "counted": counted_total,
                "discrepancy": discrepancy,
            },
        )
        return _inspection_view(store, get_inspection(store, inspection_id), at)


def resolve_stocktake(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    resolution: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Settle a discrepancy: the count stands, the ledger is
    adjusted to it line by line, and the store unfreezes."""
    actor = require_actor(actor)
    at = _now(at)
    resolution = require_text(resolution, what="resolution", max_len=1000)
    with store.write():
        row = get_inspection(store, ref)
        if row["kind"] != "stocktake" or row["status"] != "open":
            raise ConflictError(
                f"{row['code']} is a {row['kind']} ({row['status']});"
                " only an open stocktake is resolved"
            )
        by = get_person(store, by_ref)
        require_competency(store, by, "station_master", at.date())
        if int(by["id"]) == int(row["inspector_id"]):
            raise ConflictError("the counter does not settle their own discrepancy")
        if at < _moment(row["inspected_at"]):
            raise ValidationError("resolution predates the count")
        lines = store.all(
            "SELECT * FROM detonator_stocktake_lines"
            " WHERE inspection_id = ? ORDER BY id",
            (row["id"],),
        )
        for line in lines:
            delta = int(line["discrepancy"])
            if delta == 0:
                continue
            _record_movement(
                store,
                batch_id=int(line["batch_id"]),
                kind="stocktake_adjustment",
                quantity=abs(delta),
                at=at,
                by_id=int(by["id"]),
                store_id=int(row["store_id"]),
                inspection_id=int(row["id"]),
                deltas={"store": delta},
                reason=resolution,
            )
        store.execute(
            "UPDATE detonator_inspections SET status = 'resolved',"
            " resolved_at = ?, resolved_by_id = ?, resolution = ?"
            " WHERE id = ?",
            (format_moment(at), by["id"], resolution, row["id"]),
        )
        _audit(
            store,
            actor,
            "detonator.stocktake.resolve",
            "detonator_inspection",
            int(row["id"]),
            {"code": row["code"], "discrepancy": row["discrepancy"]},
        )
        return _inspection_view(store, get_inspection(store, row["id"]), at)


# ------------------------------------------------------------------
# Lists, due work and the report.
# ------------------------------------------------------------------


def list_stores(
    store: Store, *, status: str | None = None, at: datetime | None = None
) -> list[dict[str, Any]]:
    at = _now(at)
    if status is not None and status not in STORE_STATUSES:
        raise ValidationError(f"unknown store status: {status!r}")
    sql = "SELECT * FROM detonator_stores"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY code"
    return [_store_view(store, row, at) for row in store.all(sql, params)]


def show_store(store: Store, ref: Ref, *, at: datetime | None = None) -> dict[str, Any]:
    return _store_view(store, get_detonator_store(store, ref), _now(at))


def list_batches(
    store: Store,
    *,
    store_ref: Ref | None = None,
    status: str | None = None,
    at: datetime | None = None,
) -> list[dict[str, Any]]:
    at = _now(at)
    if status is not None and status not in ("active", "expired", "exhausted"):
        raise ValidationError(f"unknown batch status: {status!r}")
    sql = "SELECT * FROM detonator_batches"
    params: tuple[Any, ...] = ()
    if store_ref is not None:
        sql += " WHERE store_id = ?"
        params = (int(get_detonator_store(store, store_ref)["id"]),)
    sql += " ORDER BY expires_on, code"
    views = [_batch_view(store, row, at) for row in store.all(sql, params)]
    if status is not None:
        views = [view for view in views if view["status"] == status]
    return views


def show_batch(store: Store, ref: Ref, *, at: datetime | None = None) -> dict[str, Any]:
    at = _now(at)
    view = _batch_view(store, get_batch(store, ref), at)
    view["movements"] = list_movements(store, batch_ref=ref)
    return view


def list_issues(
    store: Store,
    *,
    holder_kind: str | None = None,
    custodian_ref: Ref | None = None,
    open_only: bool = False,
    at: datetime | None = None,
) -> list[dict[str, Any]]:
    at = _now(at)
    if holder_kind is not None:
        require_choice(holder_kind, HOLDER_KINDS, "holder_kind")
    sql = "SELECT * FROM detonator_issues WHERE 1 = 1"
    params: list[Any] = []
    if holder_kind is not None:
        sql += " AND holder_kind = ?"
        params.append(holder_kind)
    if custodian_ref is not None:
        sql += " AND custodian_id = ?"
        params.append(int(get_person(store, custodian_ref)["id"]))
    if open_only:
        sql += " AND status = 'open'"
    sql += " ORDER BY issued_at, code"
    return [_issue_view(store, row, at) for row in store.all(sql, tuple(params))]


def show_issue(store: Store, ref: Ref, *, at: datetime | None = None) -> dict[str, Any]:
    at = _now(at)
    row = get_issue(store, ref)
    view = _issue_view(store, row, at)
    view["uses"] = [
        _use_view(store, use, at)
        for use in store.all(
            "SELECT * FROM detonator_uses WHERE issue_id = ?"
            " ORDER BY placed_at, code",
            (row["id"],),
        )
    ]
    view["movements"] = list_movements(store, issue_ref=ref)
    return view


def list_uses(
    store: Store,
    *,
    status: str | None = None,
    issue_ref: Ref | None = None,
    at: datetime | None = None,
) -> list[dict[str, Any]]:
    at = _now(at)
    if status is not None and status not in USE_STATUSES:
        raise ValidationError(f"unknown use status: {status!r}")
    sql = "SELECT * FROM detonator_uses WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if issue_ref is not None:
        sql += " AND issue_id = ?"
        params.append(int(get_issue(store, issue_ref)["id"]))
    sql += " ORDER BY placed_at, code"
    return [_use_view(store, row, at) for row in store.all(sql, tuple(params))]


def show_use(store: Store, ref: Ref, *, at: datetime | None = None) -> dict[str, Any]:
    return _use_view(store, get_use(store, ref), _now(at))


def list_quarantines(
    store: Store,
    *,
    reason: str | None = None,
    open_only: bool = False,
    at: datetime | None = None,
) -> list[dict[str, Any]]:
    at = _now(at)
    if reason is not None:
        require_choice(reason, QUARANTINE_REASONS, "reason")
    sql = "SELECT * FROM detonator_quarantines"
    params: tuple[Any, ...] = ()
    if reason is not None:
        sql += " WHERE reason = ?"
        params = (reason,)
    sql += " ORDER BY quarantined_at, code"
    views = [_quarantine_view(store, row, at) for row in store.all(sql, params)]
    if open_only:
        views = [view for view in views if int(view["remaining"]) > 0]
    return views


def list_disposals(
    store: Store,
    *,
    status: str | None = None,
    at: datetime | None = None,
) -> list[dict[str, Any]]:
    at = _now(at)
    if status is not None and status not in DISPOSAL_STATUSES:
        raise ValidationError(f"unknown disposal status: {status!r}")
    sql = "SELECT * FROM detonator_disposals"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY planned_for, code"
    return [_disposal_view(store, row, at) for row in store.all(sql, params)]


def list_inspections(
    store: Store,
    *,
    store_ref: Ref | None = None,
    kind: str | None = None,
    at: datetime | None = None,
) -> list[dict[str, Any]]:
    at = _now(at)
    if kind is not None:
        require_choice(kind, INSPECTION_KINDS, "kind")
    sql = "SELECT * FROM detonator_inspections WHERE 1 = 1"
    params: list[Any] = []
    if store_ref is not None:
        sql += " AND store_id = ?"
        params.append(int(get_detonator_store(store, store_ref)["id"]))
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY inspected_at, code"
    return [_inspection_view(store, row, at) for row in store.all(sql, tuple(params))]


def list_movements(
    store: Store,
    *,
    batch_ref: Ref | None = None,
    store_ref: Ref | None = None,
    issue_ref: Ref | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    """The ledger itself, filtered; the audit answer to any
    question about where a detonator went."""
    if kind is not None:
        require_choice(kind, MOVEMENT_KINDS, "kind")
    sql = "SELECT * FROM detonator_movements WHERE 1 = 1"
    params: list[Any] = []
    if batch_ref is not None:
        sql += " AND batch_id = ?"
        params.append(int(get_batch(store, batch_ref)["id"]))
    if store_ref is not None:
        sql += " AND store_id = ?"
        params.append(int(get_detonator_store(store, store_ref)["id"]))
    if issue_ref is not None:
        sql += " AND issue_id = ?"
        params.append(int(get_issue(store, issue_ref)["id"]))
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if on is not None:
        sql += " AND substr(at, 1, 10) = ?"
        params.append(on.isoformat())
    sql += " ORDER BY at, id"
    return [_movement_view(store, row) for row in store.all(sql, tuple(params))]


def low_stock(store: Store, *, at: datetime | None = None) -> dict[str, Any]:
    """Stores below their minimum usable holding, worst first."""
    at = _now(at)
    views = [
        view for view in list_stores(store, status="active", at=at) if view["low_stock"]
    ]
    views.sort(key=lambda view: (-int(view["shortfall"]), str(view["code"])))
    return {
        "at": format_moment(at),
        "low_stock": [
            {
                "store": view["code"],
                "station": view["station"],
                "usable_stock": view["usable_stock"],
                "min_stock": view["min_stock"],
                "shortfall": view["shortfall"],
                "expired_on_shelf": view["expired_on_shelf"],
            }
            for view in views
        ],
        "count": len(views),
    }


def compliance(store: Store, ref: Ref, *, at: datetime | None = None) -> dict[str, Any]:
    """One store's compliance answer, problems spelled out."""
    at = _now(at)
    view = show_store(store, ref, at=at)
    return {
        "store": view["code"],
        "at": format_moment(at),
        "compliant": view["compliant"],
        "problems": view["problems"],
        "usable_stock": view["usable_stock"],
        "min_stock": view["min_stock"],
        "expired_on_shelf": view["expired_on_shelf"],
        "quarantined": view["quarantined"],
        "inspection_due_on": view["inspection_due_on"],
        "issue_blockers": view["issue_blockers"],
    }


def due_list(store: Store, *, at: datetime | None = None) -> dict[str, Any]:
    """Everything the explosives book wants done: inspections
    due, batches expiring, issues overdue, quarantine going
    stale, misfires waiting and shelves below minimum."""
    at = _now(at)
    stores = list_stores(store, status="active", at=at)
    batches = list_batches(store, at=at)
    issues = list_issues(store, open_only=True, at=at)
    quarantines = list_quarantines(store, open_only=True, at=at)
    uses = list_uses(store, at=at)
    return {
        "at": format_moment(at),
        "inspections_due": [
            {
                "store": view["code"],
                "inspection_due_on": view["inspection_due_on"],
                "last_inspection_result": view["last_inspection_result"],
            }
            for view in stores
            if view["inspection_overdue"]
        ],
        "expiring_batches": [
            {
                "batch": view["code"],
                "expires_on": view["expires_on"],
                "days_to_expiry": view["days_to_expiry"],
                "in_store": view["in_store"],
                "issued": view["issued"],
            }
            for view in batches
            if view["expiring_soon"] or view["expired"]
        ],
        "overdue_issues": [
            {
                "issue": view["code"],
                "holder": view["holder"],
                "custodian": view["custodian"],
                "outstanding": view["outstanding"],
                "due_back_on": view["due_back_on"],
            }
            for view in issues
            if view["overdue"] and int(view["outstanding"]) > 0
        ],
        "stale_quarantine": [
            {
                "quarantine": view["code"],
                "batch": view["batch"],
                "remaining": view["remaining"],
                "reason": view["reason"],
                "age_days": view["age_days"],
            }
            for view in quarantines
            if view["stale"]
        ],
        "misfires_pending": [
            {
                "use": view["code"],
                "misfire_pending": view["misfire_pending"],
                "misfired_at": view["misfired_at"],
                "safe_after": view["misfire_safe_after"],
            }
            for view in uses
            if int(view["misfire_pending"]) > 0
        ],
        "low_stock": low_stock(store, at=at)["low_stock"],
        "blocked_stores": [
            {"store": view["code"], "blockers": view["issue_blockers"]}
            for view in stores
            if view["issue_blockers"]
        ],
    }


def report(store: Store, *, at: datetime | None = None) -> dict[str, Any]:
    """The whole book in one answer, every figure a ledger sum."""
    at = _now(at)
    stores = list_stores(store, at=at)
    batches = list_batches(store, at=at)
    issues = list_issues(store, at=at)
    uses = list_uses(store, at=at)
    quarantines = list_quarantines(store, at=at)
    disposals = list_disposals(store, at=at)
    movements = store.all(
        "SELECT kind, COUNT(*) AS rows_n,"
        " COALESCE(SUM(quantity), 0) AS quantity"
        " FROM detonator_movements GROUP BY kind ORDER BY kind"
    )
    totals = _bucket_sums(store, "1 = 1", ())
    received = sum(int(b["quantity_received"]) for b in batches)
    usable_value = sum(
        int(view["stock_value_cents"]) for view in stores if view["status"] == "active"
    )
    return {
        "at": format_moment(at),
        "stores": len(stores),
        "active_stores": sum(1 for v in stores if v["status"] == "active"),
        "batches": len(batches),
        "received": received,
        "in_store": totals["store"],
        "issued": totals["issued"],
        "quarantined": totals["quarantine"],
        "consumed": totals["consumed"],
        "disposed": totals["disposed"],
        "lost": totals["lost"],
        "accounted": sum(totals.values()),
        "unaccounted": received - sum(totals.values()),
        "usable_stock": sum(int(v["usable_stock"]) for v in stores),
        "expired_on_shelf": sum(int(v["expired_on_shelf"]) for v in stores),
        "stock_value_cents": usable_value,
        "stock_value": format_money(usable_value),
        "open_issues": sum(1 for v in issues if v["status"] != "closed"),
        "overdue_issues": sum(1 for v in issues if v["overdue"]),
        "uses": len(uses),
        "exploded": sum(int(v["exploded_quantity"]) for v in uses),
        "misfires": sum(int(v["misfired_quantity"]) for v in uses),
        "misfires_pending": sum(int(v["misfire_pending"]) for v in uses),
        "quarantine_lots": len(quarantines),
        "quarantine_open": sum(1 for v in quarantines if int(v["remaining"]) > 0),
        "disposals_planned": sum(1 for v in disposals if v["status"] == "planned"),
        "disposals_completed": sum(1 for v in disposals if v["status"] == "completed"),
        "low_stock_stores": [view["code"] for view in stores if view["low_stock"]],
        "noncompliant_stores": [
            view["code"] for view in stores if not view["compliant"]
        ],
        "movements_by_kind": [
            {
                "kind": row["kind"],
                "movements": int(row["rows_n"]),
                "quantity": int(row["quantity"]),
            }
            for row in movements
        ],
        "due": due_list(store, at=at),
    }
