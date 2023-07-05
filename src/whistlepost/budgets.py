"""Annual budgets: cost centres, commitments and variance.

A heritage railway that only counts money after it has gone will
always be surprised.  A budget here is a period with lines by cost
centre -- operations, rolling stock, infrastructure, commercial,
museum, administration -- split between income and expenditure.
It is approved by a named person, and approval refuses a plan that
spends more than its income plus the reserve the board is willing
to draw on.

Once approved, expenditure lines take commitments before the money
moves: a purchase order encumbers the line, settling it records
what it actually cost, and cancelling frees the room.  Commitments
plus actuals can never pass the planned figure, so an overspend
has to be argued as a revision first -- and every revision keeps
the old figure, the new figure and the reason.  Income lines take
receipts only.  Variance, forecast (actuals plus open commitments)
and a straight-line expectation for the date are all derived, and
closing a budget needs no commitment still open.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import require_int_range, require_text

COST_CENTRES = (
    "operations",
    "rolling_stock",
    "infrastructure",
    "commercial",
    "museum",
    "administration",
)
LINE_KINDS = ("income", "expenditure")
STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("approved",),
    "approved": ("closed",),
    "closed": (),
}
ENTRY_KINDS = ("commitment", "actual")


def get_budget(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "budgets",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such budget: {ref!r}")
    return row


def _line_totals(store: Store, line_id: int) -> dict[str, int]:
    row = store.one(
        "SELECT"
        " COALESCE(SUM(CASE WHEN kind = 'commitment'"
        " AND status = 'open' THEN amount_cents ELSE 0 END), 0)"
        " AS committed,"
        " COALESCE(SUM(CASE WHEN kind = 'actual'"
        " THEN amount_cents ELSE 0 END), 0) AS actual"
        " FROM budget_entries WHERE line_id = ?",
        (line_id,),
    )
    return {
        "committed_cents": int(row["committed"]) if row else 0,
        "actual_cents": int(row["actual"]) if row else 0,
    }


def _line_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    totals = _line_totals(store, int(row["id"]))
    planned = int(row["planned_cents"])
    forecast = totals["actual_cents"] + totals["committed_cents"]
    revisions = store.one(
        "SELECT COUNT(*) AS n FROM budget_revisions WHERE line_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "cost_centre": row["cost_centre"],
        "kind": row["kind"],
        "name": row["name"],
        "planned_cents": planned,
        "committed_cents": totals["committed_cents"],
        "actual_cents": totals["actual_cents"],
        "forecast_cents": forecast,
        "remaining_cents": planned - forecast,
        "used_percent": (round(100.0 * forecast / planned, 1) if planned else 0.0),
        "revisions": int(revisions["n"]) if revisions else 0,
    }


def _view(store: Store, row: dict[str, Any], on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    lines = [
        _line_view(store, line)
        for line in store.all(
            "SELECT * FROM budget_lines WHERE budget_id = ?"
            " ORDER BY kind DESC, cost_centre, name",
            (row["id"],),
        )
    ]
    income = [line for line in lines if line["kind"] == "income"]
    expenditure = [line for line in lines if line["kind"] == "expenditure"]
    planned_income = sum(int(line["planned_cents"]) for line in income)
    planned_expenditure = sum(int(line["planned_cents"]) for line in expenditure)
    actual_income = sum(int(line["actual_cents"]) for line in income)
    forecast_expenditure = sum(int(line["forecast_cents"]) for line in expenditure)
    starts = date.fromisoformat(str(row["period_from"]))
    ends = date.fromisoformat(str(row["period_to"]))
    total_days = (ends - starts).days + 1
    elapsed = min(max((on - starts).days + 1, 0), total_days)
    expected = planned_expenditure * elapsed // total_days
    approver = None
    if row["approved_by_person_id"] is not None:
        person = store.one(
            "SELECT code FROM people WHERE id = ?",
            (row["approved_by_person_id"],),
        )
        approver = str(person["code"]) if person else None
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "period_from": row["period_from"],
        "period_to": row["period_to"],
        "status": row["status"],
        "reserve_cents": row["reserve_cents"],
        "approved_by": approver,
        "approved_on": row["approved_on"],
        "note": row["note"],
        "lines": lines,
        "planned_income_cents": planned_income,
        "planned_expenditure_cents": planned_expenditure,
        "planned_balance_cents": planned_income - planned_expenditure,
        "actual_income_cents": actual_income,
        "forecast_expenditure_cents": forecast_expenditure,
        "forecast_balance_cents": actual_income - forecast_expenditure,
        "elapsed_percent": round(100.0 * elapsed / total_days, 1),
        "expected_expenditure_cents": expected,
        "spend_vs_expected_cents": forecast_expenditure - expected,
        "open_commitments": sum(
            1
            for entry in store.all(
                "SELECT e.id FROM budget_entries e"
                " JOIN budget_lines l ON l.id = e.line_id"
                " WHERE l.budget_id = ? AND e.kind = 'commitment'"
                " AND e.status = 'open'",
                (row["id"],),
            )
        ),
    }


def create_budget(
    store: Store,
    actor: str,
    *,
    title: str,
    period_from: date,
    period_to: date,
    reserve_cents: int = 0,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="budget title", max_len=200)
    if period_to <= period_from:
        raise ValidationError("the budget period ends before it starts")
    if (period_to - period_from).days > 731:
        raise ValidationError("a budget period is at most two years")
    require_int_range(reserve_cents, what="reserve", low=0, high=10**12)
    with store.write():
        overlap = store.one(
            "SELECT code FROM budgets WHERE status <> 'closed'"
            " AND period_from <= ? AND period_to >= ?",
            (period_to.isoformat(), period_from.isoformat()),
        )
        if overlap is not None:
            raise ConflictError(f"budget {overlap['code']} already covers that period")
        code = next_code(store, "budgets", "BUD")
        budget_id = store.execute(
            "INSERT INTO budgets (code, title, period_from, period_to,"
            " reserve_cents, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'draft', ?)",
            (
                code,
                title,
                period_from.isoformat(),
                period_to.isoformat(),
                reserve_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "budget.create",
            "budget",
            budget_id,
            {"code": code, "title": title},
        )
        return _view(store, get_budget(store, budget_id))


def add_line(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    cost_centre: str,
    kind: str,
    name: str,
    planned_cents: int,
) -> dict[str, Any]:
    actor = require_actor(actor)
    name = require_text(name, what="line name", max_len=120)
    if cost_centre not in COST_CENTRES:
        raise ValidationError(f"cost centre must be one of {', '.join(COST_CENTRES)}")
    if kind not in LINE_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(LINE_KINDS)}")
    require_int_range(planned_cents, what="planned amount", low=0, high=10**12)
    with store.write():
        budget = get_budget(store, ref)
        if budget["status"] != "draft":
            raise ConflictError(
                f"budget {budget['code']} is {budget['status']};"
                " lines are added while it is a draft"
            )
        clash = store.one(
            "SELECT id FROM budget_lines WHERE budget_id = ?"
            " AND cost_centre = ? AND kind = ? AND LOWER(name) = LOWER(?)",
            (budget["id"], cost_centre, kind, name),
        )
        if clash is not None:
            raise ConflictError("that budget line already exists")
        line_id = store.execute(
            "INSERT INTO budget_lines (budget_id, cost_centre, kind,"
            " name, planned_cents, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                budget["id"],
                cost_centre,
                kind,
                name,
                planned_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "budget.line",
            "budget",
            int(budget["id"]),
            {"code": budget["code"], "line_id": line_id, "name": name},
        )
        view = _view(store, get_budget(store, int(budget["id"])))
        view["line_id"] = line_id
        return view


def approve_budget(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    approver_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        budget = get_budget(store, ref)
        check_transition("budget", budget["status"], "approved", STATUSES)
        approver = get_person(store, approver_ref)
        if approver["status"] != "active":
            raise ConflictError(
                f"approver {approver['code']} is {approver['status']}," " not active"
            )
        view = _view(store, budget, on)
        if not view["lines"]:
            raise ConflictError("a budget with no lines cannot be approved")
        if view["planned_income_cents"] == 0:
            raise ConflictError("a budget with no income cannot be approved")
        headroom = view["planned_income_cents"] + int(budget["reserve_cents"])
        if view["planned_expenditure_cents"] > headroom:
            raise ConflictError(
                "planned expenditure exceeds planned income plus"
                " the reserve the board will draw on"
            )
        store.execute(
            "UPDATE budgets SET status = 'approved',"
            " approved_by_person_id = ?, approved_on = ? WHERE id = ?",
            (approver["id"], on.isoformat(), budget["id"]),
        )
        store.audit(
            actor,
            "budget.approve",
            "budget",
            int(budget["id"]),
            {"code": budget["code"], "approver": approver["code"]},
        )
        return _view(store, get_budget(store, int(budget["id"])), on)


def _get_line(store: Store, budget: dict[str, Any], line_id: int) -> dict[str, Any]:
    row = store.one(
        "SELECT * FROM budget_lines WHERE id = ? AND budget_id = ?",
        (line_id, budget["id"]),
    )
    if row is None:
        raise NotFoundError(f"no line {line_id} on budget {budget['code']}")
    return row


def _approved_budget(store: Store, ref: str | int) -> dict[str, Any]:
    budget = get_budget(store, ref)
    if budget["status"] != "approved":
        raise ConflictError(
            f"budget {budget['code']} is {budget['status']};"
            " money moves against an approved budget"
        )
    return budget


def _check_entry_date(budget: dict[str, Any], entry_on: date) -> None:
    if not (
        date.fromisoformat(str(budget["period_from"]))
        <= entry_on
        <= date.fromisoformat(str(budget["period_to"]))
    ):
        raise ValidationError("the entry falls outside the budget period")


def add_entry(
    store: Store,
    actor: str,
    ref: str | int,
    line_id: int,
    *,
    kind: str,
    entry_on: date,
    description: str,
    amount_cents: int,
    reference: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    description = require_text(description, what="description", max_len=200)
    if kind not in ENTRY_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(ENTRY_KINDS)}")
    require_int_range(amount_cents, what="amount", low=1, high=10**12)
    with store.write():
        budget = _approved_budget(store, ref)
        line = _get_line(store, budget, line_id)
        _check_entry_date(budget, entry_on)
        if line["kind"] == "income" and kind == "commitment":
            raise ValidationError("income lines take receipts, not commitments")
        if line["kind"] == "expenditure":
            totals = _line_totals(store, line_id)
            forecast = totals["actual_cents"] + totals["committed_cents"]
            if forecast + amount_cents > int(line["planned_cents"]):
                raise ConflictError(
                    "that would pass the planned figure for the line;"
                    " revise the line first, with a reason"
                )
        entry_id = store.execute(
            "INSERT INTO budget_entries (line_id, kind, entry_on,"
            " description, amount_cents, reference, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                line_id,
                kind,
                entry_on.isoformat(),
                description,
                amount_cents,
                reference.strip()[:80],
                "open" if kind == "commitment" else "settled",
                now_iso(),
            ),
        )
        store.audit(
            actor,
            f"budget.{kind}",
            "budget",
            int(budget["id"]),
            {"code": budget["code"], "entry_id": entry_id},
        )
        view = _view(store, get_budget(store, int(budget["id"])), entry_on)
        view["entry_id"] = entry_id
        return view


def _get_entry(store: Store, budget: dict[str, Any], entry_id: int) -> dict[str, Any]:
    row = store.one(
        "SELECT e.* FROM budget_entries e"
        " JOIN budget_lines l ON l.id = e.line_id"
        " WHERE e.id = ? AND l.budget_id = ?",
        (entry_id, budget["id"]),
    )
    if row is None:
        raise NotFoundError(f"no entry {entry_id} on budget {budget['code']}")
    return row


def settle_commitment(
    store: Store,
    actor: str,
    ref: str | int,
    entry_id: int,
    *,
    actual_cents: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(actual_cents, what="actual amount", low=0, high=10**12)
    with store.write():
        budget = _approved_budget(store, ref)
        entry = _get_entry(store, budget, entry_id)
        if entry["kind"] != "commitment" or entry["status"] != "open":
            raise ConflictError("only an open commitment can be settled")
        _check_entry_date(budget, on)
        line = _get_line(store, budget, int(entry["line_id"]))
        totals = _line_totals(store, int(line["id"]))
        others = (
            totals["actual_cents"]
            + totals["committed_cents"]
            - int(entry["amount_cents"])
        )
        if others + actual_cents > int(line["planned_cents"]):
            raise ConflictError(
                "settling at that figure would pass the planned"
                " figure for the line; revise the line first"
            )
        store.execute(
            "UPDATE budget_entries SET status = 'settled' WHERE id = ?",
            (entry_id,),
        )
        if actual_cents:
            store.execute(
                "INSERT INTO budget_entries (line_id, kind, entry_on,"
                " description, amount_cents, reference, status,"
                " created_at) VALUES (?, 'actual', ?, ?, ?, ?,"
                " 'settled', ?)",
                (
                    line["id"],
                    on.isoformat(),
                    entry["description"],
                    actual_cents,
                    entry["reference"],
                    now_iso(),
                ),
            )
        store.audit(
            actor,
            "budget.settle",
            "budget",
            int(budget["id"]),
            {"code": budget["code"], "entry_id": entry_id},
        )
        return _view(store, get_budget(store, int(budget["id"])), on)


def cancel_commitment(
    store: Store, actor: str, ref: str | int, entry_id: int, *, note: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="cancellation reason", max_len=300)
    with store.write():
        budget = _approved_budget(store, ref)
        entry = _get_entry(store, budget, entry_id)
        if entry["kind"] != "commitment" or entry["status"] != "open":
            raise ConflictError("only an open commitment can be cancelled")
        store.execute(
            "UPDATE budget_entries SET status = 'cancelled' WHERE id = ?",
            (entry_id,),
        )
        store.audit(
            actor,
            "budget.cancel_commitment",
            "budget",
            int(budget["id"]),
            {"code": budget["code"], "entry_id": entry_id, "note": note},
        )
        return _view(store, get_budget(store, int(budget["id"])))


def revise_line(
    store: Store,
    actor: str,
    ref: str | int,
    line_id: int,
    *,
    planned_cents: int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="revision reason", max_len=300)
    on = on or date.today()
    require_int_range(planned_cents, what="planned amount", low=0, high=10**12)
    with store.write():
        budget = _approved_budget(store, ref)
        line = _get_line(store, budget, line_id)
        if planned_cents == int(line["planned_cents"]):
            raise ValidationError("the planned figure is unchanged")
        totals = _line_totals(store, line_id)
        forecast = totals["actual_cents"] + totals["committed_cents"]
        if line["kind"] == "expenditure" and planned_cents < forecast:
            raise ConflictError(
                "the line cannot be cut below what is already" " committed and spent"
            )
        store.execute(
            "INSERT INTO budget_revisions (line_id, old_planned_cents,"
            " new_planned_cents, reason, revised_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                line_id,
                line["planned_cents"],
                planned_cents,
                reason,
                on.isoformat(),
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE budget_lines SET planned_cents = ? WHERE id = ?",
            (planned_cents, line_id),
        )
        store.audit(
            actor,
            "budget.revise",
            "budget",
            int(budget["id"]),
            {"code": budget["code"], "line_id": line_id, "reason": reason},
        )
        return _view(store, get_budget(store, int(budget["id"])), on)


def close_budget(
    store: Store, actor: str, ref: str | int, *, note: str = ""
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        budget = get_budget(store, ref)
        check_transition("budget", budget["status"], "closed", STATUSES)
        view = _view(store, budget)
        if view["open_commitments"]:
            raise ConflictError(
                "commitments are still open; settle or cancel them" " before closing"
            )
        store.execute(
            "UPDATE budgets SET status = 'closed', note = ? WHERE id = ?",
            (note.strip()[:300] or budget["note"], budget["id"]),
        )
        store.audit(
            actor,
            "budget.close",
            "budget",
            int(budget["id"]),
            {"code": budget["code"]},
        )
        return _view(store, get_budget(store, int(budget["id"])))


def show(store: Store, ref: str | int, *, on: date | None = None) -> dict[str, Any]:
    return _view(store, get_budget(store, ref), on)


def list_budgets(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(sorted(STATUSES))}")
    sql = "SELECT * FROM budgets WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY period_from, code"
    return [_view(store, row, on) for row in store.all(sql, tuple(params))]


def variance_report(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    view = show(store, ref, on=on)
    by_centre: dict[str, dict[str, int]] = {}
    for line in view["lines"]:
        if line["kind"] != "expenditure":
            continue
        bucket = by_centre.setdefault(
            line["cost_centre"],
            {
                "planned_cents": 0,
                "forecast_cents": 0,
                "remaining_cents": 0,
            },
        )
        bucket["planned_cents"] += int(line["planned_cents"])
        bucket["forecast_cents"] += int(line["forecast_cents"])
        bucket["remaining_cents"] += int(line["remaining_cents"])
    tight = [
        {
            "line_id": line["id"],
            "name": line["name"],
            "cost_centre": line["cost_centre"],
            "used_percent": line["used_percent"],
            "remaining_cents": line["remaining_cents"],
        }
        for line in view["lines"]
        if line["kind"] == "expenditure" and line["used_percent"] >= 90.0
    ]
    return {
        "budget": view["code"],
        "title": view["title"],
        "status": view["status"],
        "on": on.isoformat(),
        "elapsed_percent": view["elapsed_percent"],
        "planned_income_cents": view["planned_income_cents"],
        "actual_income_cents": view["actual_income_cents"],
        "planned_expenditure_cents": view["planned_expenditure_cents"],
        "forecast_expenditure_cents": view["forecast_expenditure_cents"],
        "expected_expenditure_cents": view["expected_expenditure_cents"],
        "spend_vs_expected_cents": view["spend_vs_expected_cents"],
        "forecast_balance_cents": view["forecast_balance_cents"],
        "by_cost_centre": by_centre,
        "lines_nearly_spent": tight,
        "open_commitments": view["open_commitments"],
    }
