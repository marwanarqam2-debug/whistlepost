"""Locomotive lifecycle cost and the overhaul sinking fund.

A locomotive's true cost is scattered: coal and diesel issues in
the fuel book, exam and repair bills in the workshop book, the
season-long spend of an overhaul project, and the work it actually
did in steamings and completed services.  This module folds those
books together per locomotive over any period -- total cost, cost
per kilometre hauled, cost per steaming -- deriving every figure
from the source rows at read time, in batched aggregate queries
rather than a query per locomotive per book.

The other half is paying for the next overhaul before it arrives.
A fund names one locomotive, a target and the cycle over which the
money should accumulate; contributions build the balance, and a
release may only pay against real overhaul-project spend on that
same locomotive, never more than the project has spent or the fund
holds.  Pace is straight-line against the cycle: expected balance
today, funded share of target, and the monthly contribution still
needed to land on target by cycle end.  A fund closes only at a
zero balance -- money set aside for an overhaul does not quietly
evaporate -- and closing it frees the locomotive for the next
cycle's fund.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .errors import ConflictError, ValidationError
from .lookups import child_rows
from .mutations import require_actor
from .overhauls import get_project
from .stock import get_locomotive
from .store import Store, get_record, next_code, now_iso
from .values import add_months, format_money, require_int_range, require_text

MOVEMENT_KINDS = ("contribution", "release")
FUND_STATUSES = ("active", "closed")
MAX_TARGET_CENTS = 2_000_000_000


def get_fund(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "lifecycle_funds", ref, "overhaul fund")


def _movements(store: Store, fund_id: int) -> list[dict[str, Any]]:
    return child_rows(store, "lifecycle_movements", "fund_id", fund_id, "on_date, id")


def _balance(movements: list[dict[str, Any]]) -> tuple[int, int, int]:
    contributed = sum(
        int(m["amount_cents"]) for m in movements if m["kind"] == "contribution"
    )
    released = sum(int(m["amount_cents"]) for m in movements if m["kind"] == "release")
    return contributed, released, contributed - released


def _fund_view(
    store: Store, row: dict[str, Any], *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    loco = get_locomotive(store, int(row["locomotive_id"]))
    movements = _movements(store, int(row["id"]))
    contributed, released, balance = _balance(movements)
    start = date.fromisoformat(str(row["cycle_start_on"]))
    end = add_months(start, int(row["interval_months"]))
    target = int(row["target_cents"])
    cycle_days = max(1, (end - start).days)
    elapsed_days = min(max(0, (on - start).days), cycle_days)
    expected = target * elapsed_days // cycle_days
    remaining_days = max(0, (end - on).days)
    shortfall = max(0, target - balance)
    if balance >= target:
        pace = "funded"
    elif balance >= expected:
        pace = "ahead"
    elif balance * 10 >= expected * 9:
        pace = "on_track"
    else:
        pace = "behind"
    projects = {
        int(p["id"]): str(p["code"])
        for p in store.all("SELECT id, code FROM overhaul_projects")
    }
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": loco["number"],
        "locomotive_name": loco["name"],
        "status": row["status"],
        "target_cents": target,
        "target": format_money(target),
        "cycle_start_on": row["cycle_start_on"],
        "cycle_end_on": end.isoformat(),
        "interval_months": row["interval_months"],
        "contributed_cents": contributed,
        "released_cents": released,
        "balance_cents": balance,
        "balance": format_money(balance),
        "expected_cents": expected,
        "funded_percent": round(100.0 * balance / target, 1),
        "pace": pace,
        "shortfall_cents": shortfall,
        "monthly_needed_cents": (
            -(-shortfall * 30 // remaining_days) if remaining_days else shortfall
        ),
        "closed_on": row["closed_on"],
        "close_reason": row["close_reason"] or None,
        "movements": [
            {
                "kind": m["kind"],
                "amount_cents": m["amount_cents"],
                "on": m["on_date"],
                "project": (
                    projects.get(int(m["project_id"]))
                    if m["project_id"] is not None
                    else None
                ),
                "note": m["note"],
            }
            for m in movements
        ],
    }


def create_fund(
    store: Store,
    actor: str | None,
    *,
    locomotive_ref: str | int,
    target_cents: int,
    cycle_start_on: date,
    interval_months: int,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(target_cents, what="target", low=1, high=MAX_TARGET_CENTS)
    require_int_range(interval_months, what="interval months", low=6, high=240)
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        if loco["status"] == "withdrawn":
            raise ConflictError(
                f"{loco['number']} is withdrawn; an overhaul fund"
                " belongs to a locomotive with a future"
            )
        active = store.one(
            "SELECT code FROM lifecycle_funds"
            " WHERE locomotive_id = ? AND status = 'active'",
            (loco["id"],),
        )
        if active is not None:
            raise ConflictError(
                f"{loco['number']} already has active fund"
                f" {active['code']}; close it before starting a new cycle"
            )
        code = next_code(store, "lifecycle_funds", "FND")
        fund_id = store.execute(
            "INSERT INTO lifecycle_funds (code, locomotive_id,"
            " target_cents, cycle_start_on, interval_months, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                loco["id"],
                target_cents,
                cycle_start_on.isoformat(),
                interval_months,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "lifecycle.fund_create",
            "lifecycle_fund",
            fund_id,
            {"code": code, "locomotive": loco["number"]},
        )
        return _fund_view(store, get_fund(store, fund_id), on=cycle_start_on)


def _record_movement(
    store: Store,
    actor: str,
    fund: dict[str, Any],
    *,
    kind: str,
    amount_cents: int,
    on: date,
    project_id: int | None,
    note: str,
) -> dict[str, Any]:
    movement_id = store.execute(
        "INSERT INTO lifecycle_movements (fund_id, kind, amount_cents,"
        " on_date, project_id, note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (fund["id"], kind, amount_cents, on.isoformat(), project_id, note, now_iso()),
    )
    store.audit(
        actor,
        f"lifecycle.{kind}",
        "lifecycle_fund",
        int(fund["id"]),
        {"code": fund["code"], "amount_cents": amount_cents},
    )
    del movement_id
    return _fund_view(store, get_fund(store, int(fund["id"])), on=on)


def _require_active_fund(
    store: Store, ref: str | int, *, amount_cents: int, on: date
) -> dict[str, Any]:
    require_int_range(amount_cents, what="amount", low=1, high=MAX_TARGET_CENTS)
    fund = get_fund(store, ref)
    if fund["status"] != "active":
        raise ConflictError(
            f"fund {fund['code']} is {fund['status']}; movements need" " an active fund"
        )
    if on.isoformat() < str(fund["cycle_start_on"]):
        raise ValidationError(
            f"movement dated {on.isoformat()} before fund"
            f" {fund['code']} cycle start {fund['cycle_start_on']}"
        )
    return fund


def contribute(
    store: Store,
    actor: str | None,
    fund_ref: str | int,
    *,
    amount_cents: int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    note = require_text(note, what="note", max_len=300) if note.strip() else ""
    with store.write():
        fund = _require_active_fund(store, fund_ref, amount_cents=amount_cents, on=on)
        return _record_movement(
            store,
            actor,
            fund,
            kind="contribution",
            amount_cents=amount_cents,
            on=on,
            project_id=None,
            note=note,
        )


def release(
    store: Store,
    actor: str | None,
    fund_ref: str | int,
    *,
    amount_cents: int,
    project_ref: str | int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Pay fund money against real overhaul spend on the same engine."""
    actor = require_actor(actor)
    on = on or date.today()
    note = require_text(note, what="note", max_len=300) if note.strip() else ""
    with store.write():
        fund = _require_active_fund(store, fund_ref, amount_cents=amount_cents, on=on)
        project = get_project(store, project_ref)
        if project["locomotive_id"] is None or int(project["locomotive_id"]) != int(
            fund["locomotive_id"]
        ):
            raise ConflictError(
                f"project {project['code']} is not an overhaul of the"
                f" locomotive fund {fund['code']} saves for"
            )
        if project["status"] in ("planned", "cancelled"):
            raise ConflictError(
                f"project {project['code']} is {project['status']};"
                " releases pay for work under way or done"
            )
        _, _, balance = _balance(_movements(store, int(fund["id"])))
        if amount_cents > balance:
            raise ConflictError(
                f"release {format_money(amount_cents)} exceeds fund"
                f" {fund['code']} balance {format_money(balance)}"
            )
        spent_row = store.one(
            "SELECT COALESCE(SUM(amount_cents), 0) AS n"
            " FROM overhaul_costs WHERE project_id = ?",
            (project["id"],),
        )
        released_row = store.one(
            "SELECT COALESCE(SUM(amount_cents), 0) AS n"
            " FROM lifecycle_movements"
            " WHERE kind = 'release' AND project_id = ?",
            (project["id"],),
        )
        spent = int(spent_row["n"]) if spent_row else 0
        already = int(released_row["n"]) if released_row else 0
        if amount_cents > spent - already:
            raise ConflictError(
                f"project {project['code']} has spent"
                f" {format_money(spent)} with {format_money(already)}"
                " already released against it; a release cannot pay"
                " for spend that has not happened"
            )
        return _record_movement(
            store,
            actor,
            fund,
            kind="release",
            amount_cents=amount_cents,
            on=on,
            project_id=int(project["id"]),
            note=note,
        )


def close_fund(
    store: Store,
    actor: str | None,
    fund_ref: str | int,
    *,
    on: date | None = None,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="close reason", max_len=300)
    with store.write():
        fund = get_fund(store, fund_ref)
        if fund["status"] != "active":
            raise ConflictError(f"fund {fund['code']} is already {fund['status']}")
        _, _, balance = _balance(_movements(store, int(fund["id"])))
        if balance != 0:
            raise ConflictError(
                f"fund {fund['code']} still holds {format_money(balance)};"
                " release it against overhaul spend before closing"
            )
        store.execute(
            "UPDATE lifecycle_funds SET status = 'closed',"
            " closed_on = ?, close_reason = ? WHERE id = ?",
            (on.isoformat(), reason, fund["id"]),
        )
        store.audit(
            actor,
            "lifecycle.fund_close",
            "lifecycle_fund",
            int(fund["id"]),
            {"code": fund["code"], "reason": reason},
        )
        return _fund_view(store, get_fund(store, int(fund["id"])), on=on)


def list_funds(
    store: Store,
    *,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in FUND_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(FUND_STATUSES)}")
    sql = "SELECT * FROM lifecycle_funds"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY cycle_start_on, id"
    return [_fund_view(store, row, on=on) for row in store.all(sql, params)]


def show_fund(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _fund_view(store, get_fund(store, ref), on=on)


def _period_rows(
    store: Store, from_date: date, to_date: date
) -> dict[int, dict[str, Any]]:
    """Per-locomotive cost and work aggregates for one period.

    One aggregate query per source book, keyed by locomotive, so
    the report's query count is constant however big the fleet is.
    """
    rows: dict[int, dict[str, Any]] = {}

    def slot(loco_id: int) -> dict[str, Any]:
        return rows.setdefault(
            loco_id,
            {
                "fuel_cents": 0,
                "fuel_by_commodity": {},
                "workshop_cents": 0,
                "workshop_jobs": 0,
                "overhaul_cents": 0,
                "steamings": 0,
                "steaming_distance_m": 0,
                "coal_kg": 0,
                "services": 0,
                "service_distance_m": 0,
                "defects_reported": 0,
                "defects_resolved": 0,
            },
        )

    window = (from_date.isoformat(), to_date.isoformat())
    for row in store.all(
        "SELECT locomotive_id, commodity, SUM(total_cents) AS cents,"
        " SUM(quantity) AS qty FROM fuel_movements"
        " WHERE kind = 'issue' AND on_date BETWEEN ? AND ?"
        " GROUP BY locomotive_id, commodity",
        window,
    ):
        entry = slot(int(row["locomotive_id"]))
        entry["fuel_cents"] += int(row["cents"])
        entry["fuel_by_commodity"][str(row["commodity"])] = {
            "quantity": abs(int(row["qty"])),
            "cents": int(row["cents"]),
        }
    for row in store.all(
        "SELECT locomotive_id, SUM(cost_cents) AS cents, COUNT(*) AS n"
        " FROM workshop_jobs"
        " WHERE locomotive_id IS NOT NULL AND status = 'completed'"
        " AND completed_on BETWEEN ? AND ? GROUP BY locomotive_id",
        window,
    ):
        entry = slot(int(row["locomotive_id"]))
        entry["workshop_cents"] += int(row["cents"])
        entry["workshop_jobs"] += int(row["n"])
    for row in store.all(
        "SELECT p.locomotive_id AS locomotive_id,"
        " SUM(c.amount_cents) AS cents FROM overhaul_costs c"
        " JOIN overhaul_projects p ON p.id = c.project_id"
        " WHERE p.locomotive_id IS NOT NULL"
        " AND c.spent_on BETWEEN ? AND ? GROUP BY p.locomotive_id",
        window,
    ):
        slot(int(row["locomotive_id"]))["overhaul_cents"] += int(row["cents"])
    for row in store.all(
        "SELECT locomotive_id, COUNT(*) AS n,"
        " COALESCE(SUM(distance_m), 0) AS dist,"
        " COALESCE(SUM(coal_kg), 0) AS coal FROM steamings"
        " WHERE status = 'disposed' AND steaming_date BETWEEN ? AND ?"
        " GROUP BY locomotive_id",
        window,
    ):
        entry = slot(int(row["locomotive_id"]))
        entry["steamings"] += int(row["n"])
        entry["steaming_distance_m"] += int(row["dist"])
        entry["coal_kg"] += int(row["coal"])
    for row in store.all(
        "SELECT f.locomotive_id AS locomotive_id, COUNT(*) AS n,"
        " SUM(ABS(t.milepost_m - s.milepost_m)) AS dist"
        " FROM services sv"
        " JOIN formations f ON f.id = sv.formation_id"
        " JOIN stations s ON s.id = sv.from_station_id"
        " JOIN stations t ON t.id = sv.to_station_id"
        " WHERE sv.status = 'completed'"
        " AND sv.service_date BETWEEN ? AND ? GROUP BY f.locomotive_id",
        window,
    ):
        entry = slot(int(row["locomotive_id"]))
        entry["services"] += int(row["n"])
        entry["service_distance_m"] += int(row["dist"] or 0)
    for row in store.all(
        "SELECT locomotive_id,"
        " SUM(reported_on BETWEEN ? AND ?) AS reported,"
        " SUM(resolved_on BETWEEN ? AND ?) AS resolved"
        " FROM defects WHERE locomotive_id IS NOT NULL"
        " GROUP BY locomotive_id",
        (*window, *window),
    ):
        entry = slot(int(row["locomotive_id"]))
        entry["defects_reported"] += int(row["reported"] or 0)
        entry["defects_resolved"] += int(row["resolved"] or 0)
    return rows


def _cost_view(loco: dict[str, Any], entry: dict[str, Any] | None) -> dict[str, Any]:
    data = entry or {
        "fuel_cents": 0,
        "fuel_by_commodity": {},
        "workshop_cents": 0,
        "workshop_jobs": 0,
        "overhaul_cents": 0,
        "steamings": 0,
        "steaming_distance_m": 0,
        "coal_kg": 0,
        "services": 0,
        "service_distance_m": 0,
        "defects_reported": 0,
        "defects_resolved": 0,
    }
    total = (
        int(data["fuel_cents"])
        + int(data["workshop_cents"])
        + int(data["overhaul_cents"])
    )
    distance_m = int(data["service_distance_m"])
    return {
        "locomotive": loco["number"],
        "name": loco["name"],
        "kind": loco["kind"],
        "status": loco["status"],
        "fuel_cents": data["fuel_cents"],
        "fuel_by_commodity": data["fuel_by_commodity"],
        "workshop_cents": data["workshop_cents"],
        "workshop_jobs": data["workshop_jobs"],
        "overhaul_cents": data["overhaul_cents"],
        "total_cents": total,
        "total": format_money(total),
        "steamings": data["steamings"],
        "steaming_distance_m": data["steaming_distance_m"],
        "coal_kg": data["coal_kg"],
        "services": data["services"],
        "service_distance_m": distance_m,
        "cost_per_km_cents": (
            round(total * 1000 / distance_m, 1) if distance_m else None
        ),
        "cost_per_steaming_cents": (
            round(total / int(data["steamings"]), 1) if int(data["steamings"]) else None
        ),
        "defects_reported": data["defects_reported"],
        "defects_resolved": data["defects_resolved"],
    }


def locomotive_cost(
    store: Store,
    locomotive_ref: str | int,
    *,
    from_date: date,
    to_date: date,
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("period end is before its start")
    loco = get_locomotive(store, locomotive_ref)
    entry = _period_rows(store, from_date, to_date).get(int(loco["id"]))
    view = _cost_view(loco, entry)
    view["from"] = from_date.isoformat()
    view["to"] = to_date.isoformat()
    funds = [
        _fund_view(store, row, on=to_date)
        for row in child_rows(
            store, "lifecycle_funds", "locomotive_id", int(loco["id"]), "id"
        )
    ]
    view["funds"] = funds
    return view


def lifecycle_report(
    store: Store,
    *,
    from_date: date,
    to_date: date,
    on: date | None = None,
) -> dict[str, Any]:
    """Fleet cost league table plus funds that are behind pace."""
    if to_date < from_date:
        raise ValidationError("period end is before its start")
    on = on or to_date
    aggregates = _period_rows(store, from_date, to_date)
    locos = store.all("SELECT * FROM locomotives ORDER BY number")
    rows = [_cost_view(loco, aggregates.get(int(loco["id"]))) for loco in locos]
    rows.sort(key=lambda r: (-int(r["total_cents"]), str(r["locomotive"])))
    funds = list_funds(store, status="active", on=on)
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "locomotives": rows,
        "total_cents": sum(int(r["total_cents"]) for r in rows),
        "fuel_cents": sum(int(r["fuel_cents"]) for r in rows),
        "workshop_cents": sum(int(r["workshop_cents"]) for r in rows),
        "overhaul_cents": sum(int(r["overhaul_cents"]) for r in rows),
        "services": sum(int(r["services"]) for r in rows),
        "service_distance_m": sum(int(r["service_distance_m"]) for r in rows),
        "active_funds": funds,
        "funds_behind": [f for f in funds if f["pace"] == "behind"],
        "fund_balance_cents": sum(int(f["balance_cents"]) for f in funds),
    }
