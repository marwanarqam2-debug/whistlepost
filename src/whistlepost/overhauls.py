"""Overhaul projects: the long jobs that empty the shed road.

A workshop job is days; an overhaul is a season.  A project takes
one locomotive or vehicle, a budget, a target date and optionally
the fundraising appeal paying for it, and breaks the work into
weighted milestones -- boiler out, frames stripped, tubes fitted,
steam test -- whose done weight is the progress figure the board
asks for.  Costs are entered as they land, by category, so spent
against budget and funding raised against spent are arithmetic, not
opinion.

Starting a project moves the asset to maintenance and only one
project per asset may be active at a time; a project may be put on
hold (the money ran out, the contractor vanished) and resumed.
Completing requires every milestone done or waived with a reason,
and returns the asset to ``stored`` -- back in the fleet, but not
in traffic until its papers and a fitness exam say so.  Cancelling
keeps the costs on the book: money spent is spent.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .appeals import get_appeal
from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, require_int_range, require_text

KINDS = ("boiler", "general", "intermediate", "cosmetic")
COST_CATEGORIES = ("materials", "contractors", "transport", "inspection", "other")
STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("active", "cancelled"),
    "active": ("on_hold", "completed", "cancelled"),
    "on_hold": ("active", "cancelled"),
    "completed": (),
    "cancelled": (),
}


def get_project(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "overhaul_projects", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such overhaul project: {ref!r}")
    return row


def _asset_of(store: Store, row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if row["locomotive_id"] is not None:
        return "locomotive", get_locomotive(store, int(row["locomotive_id"]))
    return "vehicle", get_vehicle(store, int(row["vehicle_id"]))


def _spent_cents(store: Store, project_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM overhaul_costs WHERE project_id = ?",
        (project_id,),
    )
    return int(row["total"]) if row else 0


def _funded_cents(store: Store, appeal_id: int | None) -> int | None:
    if appeal_id is None:
        return None
    row = store.one(
        "SELECT COALESCE(SUM(amount_cents + matched_cents), 0) AS total"
        " FROM appeal_pledges WHERE appeal_id = ? AND status = 'paid'",
        (appeal_id,),
    )
    return int(row["total"]) if row else 0


def _progress(store: Store, project_id: int) -> dict[str, Any]:
    rows = store.all(
        "SELECT * FROM overhaul_milestones WHERE project_id = ? ORDER BY id",
        (project_id,),
    )
    total_weight = sum(int(r["weight_percent"]) for r in rows)
    done_weight = sum(
        int(r["weight_percent"]) for r in rows if r["status"] in ("done", "waived")
    )
    return {
        "milestones": len(rows),
        "milestones_done": sum(1 for r in rows if r["status"] == "done"),
        "milestones_waived": sum(1 for r in rows if r["status"] == "waived"),
        "milestones_pending": sum(1 for r in rows if r["status"] == "pending"),
        "progress_percent": (
            round(100 * done_weight / total_weight, 1) if total_weight else None
        ),
    }


def _view(store: Store, row: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
    kind, asset = _asset_of(store, row)
    spent = _spent_cents(store, int(row["id"]))
    budget = int(row["budget_cents"])
    funded = _funded_cents(
        store, int(row["appeal_id"]) if row["appeal_id"] is not None else None
    )
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "asset_kind": kind,
        "asset": asset["number"],
        "title": row["title"],
        "kind": row["kind"],
        "status": row["status"],
        "budget": format_money(budget),
        "budget_cents": budget,
        "spent": format_money(spent),
        "spent_cents": spent,
        "remaining_cents": budget - spent,
        "spent_percent": round(100 * spent / budget, 1),
        "over_budget": spent > budget,
        "appeal": (
            get_appeal(store, int(row["appeal_id"]))["code"]
            if row["appeal_id"] is not None
            else None
        ),
        "funded_cents": funded,
        "funding_gap_cents": (spent - funded) if funded is not None else None,
        "target_date": row["target_date"],
        "started_on": row["started_on"],
        "completed_on": row["completed_on"],
        "cancel_reason": row["cancel_reason"] or None,
        **_progress(store, int(row["id"])),
    }
    if detail:
        view["milestone_list"] = [
            {
                "id": m["id"],
                "title": m["title"],
                "due_on": m["due_on"],
                "weight_percent": m["weight_percent"],
                "status": m["status"],
                "done_on": m["done_on"],
                "notes": m["notes"] or None,
            }
            for m in store.all(
                "SELECT * FROM overhaul_milestones WHERE project_id = ?"
                " ORDER BY id",
                (row["id"],),
            )
        ]
        view["cost_list"] = [
            {
                "id": c["id"],
                "spent_on": c["spent_on"],
                "category": c["category"],
                "description": c["description"],
                "amount": format_money(int(c["amount_cents"])),
                "amount_cents": c["amount_cents"],
            }
            for c in store.all(
                "SELECT * FROM overhaul_costs WHERE project_id = ?"
                " ORDER BY spent_on, id",
                (row["id"],),
            )
        ]
    return view


def create_project(
    store: Store,
    actor: str | None,
    *,
    title: str,
    kind: str,
    budget_cents: int,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    appeal_ref: str | int | None = None,
    target_date: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="project title", max_len=200)
    if kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    require_int_range(budget_cents, what="budget cents", low=1, high=1_000_000_000)
    if (locomotive_ref is None) == (vehicle_ref is None):
        raise ValidationError("name exactly one of a locomotive or a vehicle")
    with store.write():
        if locomotive_ref is not None:
            asset_kind = "locomotive"
            asset = get_locomotive(store, locomotive_ref)
        else:
            asset_kind = "vehicle"
            asset = get_vehicle(store, vehicle_ref)  # type: ignore[arg-type]
        if asset["status"] == "withdrawn":
            raise ConflictError(
                f"{asset_kind} {asset['number']} is withdrawn; an"
                " overhaul is how it comes back, so un-withdraw it first"
            )
        if kind == "boiler" and asset.get("kind") != "steam":
            raise ValidationError(
                "a boiler overhaul needs a steam locomotive;"
                f" {asset['number']} has no boiler"
            )
        appeal = get_appeal(store, appeal_ref) if appeal_ref is not None else None
        code = next_code(store, "overhaul_projects", "OVP")
        project_id = store.execute(
            "INSERT INTO overhaul_projects (code, locomotive_id,"
            " vehicle_id, appeal_id, title, kind, budget_cents,"
            " target_date, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                int(asset["id"]) if asset_kind == "locomotive" else None,
                int(asset["id"]) if asset_kind == "vehicle" else None,
                int(appeal["id"]) if appeal is not None else None,
                title,
                kind,
                budget_cents,
                target_date.isoformat() if target_date else None,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "overhaul.create",
            "overhaul_project",
            project_id,
            {"code": code, "asset": asset["number"], "budget_cents": budget_cents},
        )
        return _view(store, get_project(store, project_id), detail=True)


def _set_asset_status(
    store: Store, actor: str, kind: str, asset: dict[str, Any], status: str
) -> None:
    table = "locomotives" if kind == "locomotive" else "vehicles"
    store.execute(
        f"UPDATE {table} SET status = ? WHERE id = ?",  # noqa: S608
        (status, asset["id"]),
    )
    store.audit(
        actor,
        f"{kind}.status",
        kind,
        int(asset["id"]),
        {"from": asset["status"], "to": status, "overhaul": True},
    )


def set_project_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None = None,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_project(store, ref)
        check_transition("overhaul project", row["status"], status, STATUSES)
        kind, asset = _asset_of(store, row)
        if status == "active":
            if asset["status"] == "withdrawn":
                raise ConflictError(f"{kind} {asset['number']} is withdrawn")
            try:
                store.execute(
                    "UPDATE overhaul_projects SET status = 'active',"
                    " started_on = COALESCE(started_on, ?) WHERE id = ?",
                    (on.isoformat(), row["id"]),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError(
                    f"{asset['number']} already has an active overhaul;"
                    " one shed road at a time"
                ) from exc
            if asset["status"] != "maintenance":
                _set_asset_status(store, actor, kind, asset, "maintenance")
        elif status == "completed":
            pending = store.all(
                "SELECT title FROM overhaul_milestones"
                " WHERE project_id = ? AND status = 'pending'",
                (row["id"],),
            )
            if pending:
                raise ConflictError(
                    "milestones still pending: "
                    + ", ".join(str(p["title"]) for p in pending)
                    + "; finish or waive them before completing"
                )
            if row["started_on"] and on.isoformat() < str(row["started_on"]):
                raise ValidationError("completion is not before the start")
            store.execute(
                "UPDATE overhaul_projects SET status = 'completed',"
                " completed_on = ? WHERE id = ?",
                (on.isoformat(), row["id"]),
            )
            if asset["status"] == "maintenance":
                _set_asset_status(store, actor, kind, asset, "stored")
        elif status == "cancelled":
            reason = require_text(reason, what="cancellation reason")
            store.execute(
                "UPDATE overhaul_projects SET status = 'cancelled',"
                " cancel_reason = ? WHERE id = ?",
                (reason, row["id"]),
            )
        else:  # on_hold
            store.execute(
                "UPDATE overhaul_projects SET status = 'on_hold' WHERE id = ?",
                (row["id"],),
            )
        store.audit(
            actor,
            "overhaul.status",
            "overhaul_project",
            int(row["id"]),
            {"code": row["code"], "from": row["status"], "to": status},
        )
        return _view(store, get_project(store, int(row["id"])), detail=True)


def add_milestone(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    title: str,
    weight_percent: int = 0,
    due_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="milestone title", max_len=200)
    require_int_range(weight_percent, what="weight percent", low=0, high=100)
    with store.write():
        row = get_project(store, ref)
        if row["status"] in ("completed", "cancelled"):
            raise ConflictError(
                f"project {row['code']} is {row['status']}; its"
                " milestone list is closed"
            )
        total = store.one(
            "SELECT COALESCE(SUM(weight_percent), 0) AS total"
            " FROM overhaul_milestones WHERE project_id = ?",
            (row["id"],),
        )
        existing = int(total["total"]) if total else 0
        if existing + weight_percent > 100:
            raise ValidationError(
                f"milestone weights already total {existing}%;"
                f" {weight_percent}% more passes 100%"
            )
        milestone_id = store.execute(
            "INSERT INTO overhaul_milestones (project_id, title, due_on,"
            " weight_percent, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                row["id"],
                title,
                due_on.isoformat() if due_on else None,
                weight_percent,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "overhaul.milestone_add",
            "overhaul_project",
            int(row["id"]),
            {"milestone_id": milestone_id, "title": title},
        )
        return _view(store, get_project(store, int(row["id"])), detail=True)


def set_milestone_status(
    store: Store,
    actor: str | None,
    milestone_id: int,
    status: str,
    *,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if status not in ("done", "waived", "pending"):
        raise ValidationError("milestone status must be done, waived or pending")
    on = on or date.today()
    with store.write():
        milestone = store.one(
            "SELECT * FROM overhaul_milestones WHERE id = ?", (milestone_id,)
        )
        if milestone is None:
            raise NotFoundError(f"no such milestone: {milestone_id!r}")
        project = get_project(store, int(milestone["project_id"]))
        if project["status"] in ("completed", "cancelled"):
            raise ConflictError(
                f"project {project['code']} is {project['status']};"
                " its milestones are settled"
            )
        if status == "waived":
            notes = require_text(notes, what="waiver reason")
        store.execute(
            "UPDATE overhaul_milestones SET status = ?, done_on = ?,"
            " notes = ? WHERE id = ?",
            (
                status,
                on.isoformat() if status == "done" else None,
                notes.strip(),
                milestone_id,
            ),
        )
        store.audit(
            actor,
            "overhaul.milestone_status",
            "overhaul_project",
            int(project["id"]),
            {"milestone_id": milestone_id, "to": status},
        )
        return _view(store, get_project(store, int(project["id"])), detail=True)


def add_cost(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    category: str,
    description: str,
    amount_cents: int,
    spent_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if category not in COST_CATEGORIES:
        raise ValidationError(f"category must be one of {', '.join(COST_CATEGORIES)}")
    description = require_text(description, what="cost description", max_len=200)
    require_int_range(amount_cents, what="amount cents", low=1, high=1_000_000_000)
    spent_on = spent_on or date.today()
    with store.write():
        row = get_project(store, ref)
        if row["status"] not in ("active", "on_hold"):
            raise ConflictError(
                f"project {row['code']} is {row['status']}; costs land"
                " while work is live, not before or after"
            )
        cost_id = store.execute(
            "INSERT INTO overhaul_costs (project_id, spent_on, category,"
            " description, amount_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                spent_on.isoformat(),
                category,
                description,
                amount_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "overhaul.cost",
            "overhaul_project",
            int(row["id"]),
            {"cost_id": cost_id, "amount_cents": amount_cents},
        )
        return _view(store, get_project(store, int(row["id"])), detail=True)


def list_projects(
    store: Store, *, status: str | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    rows = store.all("SELECT * FROM overhaul_projects ORDER BY id")
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_view(store, r) for r in rows]


def show_project(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_project(store, ref), detail=True)


def overhauls_report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    rows = store.all("SELECT * FROM overhaul_projects ORDER BY id")
    views = [_view(store, r) for r in rows]
    live = [v for v in views if v["status"] in ("active", "on_hold")]
    overdue = [
        v["code"]
        for v in live
        if v["target_date"] and str(v["target_date"]) < on.isoformat()
    ]
    return {
        "on": on.isoformat(),
        "projects": len(views),
        "live": len(live),
        "completed": sum(1 for v in views if v["status"] == "completed"),
        "live_budget_cents": sum(int(v["budget_cents"]) for v in live),
        "live_spent_cents": sum(int(v["spent_cents"]) for v in live),
        "over_budget": [v["code"] for v in views if v["over_budget"]],
        "past_target": overdue,
        "project_list": views,
    }
