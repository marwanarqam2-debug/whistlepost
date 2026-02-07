"""Succession: what happens when the only signalman retires.

Competency depth is derived from the crew book, never asserted:
for every role, the active holders whose competency is in date,
those expiring soon, and a depth verdict against a minimum the
railway sets.  A role with one holder is a single point of
failure, and a person who is the sole holder of several roles is
the name the board should know before they hand in their keys.

Plans are the recorded half.  A succession plan names a role, a
candidate who does not hold it yet, and a mentor who does; it
moves planned -> in training -> ready, and ready is only granted
once the candidate's competency is actually on the book and in
date, so a plan cannot be marked complete on optimism.  The
report flags roles below minimum depth with no live plan -- the
gap nobody is even working on.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import ROLES, get_person
from .errors import ConflictError, ValidationError
from .lookups import person_code
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso
from .values import require_choice, require_int_range, require_text

STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("in_training", "abandoned"),
    "in_training": ("ready", "abandoned"),
    "ready": (),
    "abandoned": (),
}
DEFAULT_MIN_DEPTH = 3
DEFAULT_EXPIRY_DAYS = 90


def get_plan(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "succession_plans", ref, "succession plan")


def _holders(store: Store, on: date) -> dict[str, list[dict[str, Any]]]:
    """In-date active competency holders per role, one query."""
    rows = store.all(
        "SELECT c.role AS role, c.expires_on AS expires_on,"
        " p.id AS person_id, p.code AS code, p.name AS name,"
        " p.joined_on AS joined_on"
        " FROM competencies c JOIN people p ON p.id = c.person_id"
        " WHERE p.status = 'active' AND c.expires_on >= ?"
        " ORDER BY c.role, c.expires_on, p.code",
        (on.isoformat(),),
    )
    grouped: dict[str, list[dict[str, Any]]] = {role: [] for role in ROLES}
    for row in rows:
        if str(row["role"]) in grouped:
            grouped[str(row["role"])].append(row)
    return grouped


def _expired_count(store: Store, on: date) -> dict[str, int]:
    rows = store.all(
        "SELECT c.role AS role, COUNT(*) AS n FROM competencies c"
        " JOIN people p ON p.id = c.person_id"
        " WHERE p.status = 'active' AND c.expires_on < ? GROUP BY c.role",
        (on.isoformat(),),
    )
    return {str(row["role"]): int(row["n"]) for row in rows}


def _role_view(
    role: str,
    holders: list[dict[str, Any]],
    *,
    on: date,
    min_depth: int,
    expiry_days: int,
    expired: int,
    live_plans: int,
) -> dict[str, Any]:
    depth = len(holders)
    if depth <= 1:
        verdict = "critical"
    elif depth < min_depth:
        verdict = "thin"
    else:
        verdict = "healthy"
    horizon = (on + timedelta(days=expiry_days)).isoformat()
    return {
        "role": role,
        "depth": depth,
        "min_depth": min_depth,
        "verdict": verdict,
        "holders": [str(h["code"]) for h in holders],
        "sole_holder": str(holders[0]["code"]) if depth == 1 else None,
        "expiring_soon": [
            {"person": h["code"], "expires_on": h["expires_on"]}
            for h in holders
            if str(h["expires_on"]) <= horizon
        ],
        "expired_holders": expired,
        "live_plans": live_plans,
        "uncovered": bool(depth < min_depth and live_plans == 0),
    }


def _live_plan_counts(store: Store) -> dict[str, int]:
    rows = store.all(
        "SELECT role, COUNT(*) AS n FROM succession_plans"
        " WHERE status IN ('planned', 'in_training') GROUP BY role"
    )
    return {str(row["role"]): int(row["n"]) for row in rows}


def depth_report(
    store: Store,
    *,
    on: date | None = None,
    min_depth: int = DEFAULT_MIN_DEPTH,
    expiry_days: int = DEFAULT_EXPIRY_DAYS,
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(min_depth, what="minimum depth", low=1, high=20)
    require_int_range(expiry_days, what="expiry days", low=0, high=730)
    holders = _holders(store, on)
    expired = _expired_count(store, on)
    plans = _live_plan_counts(store)
    roles = [
        _role_view(
            role,
            holders[role],
            on=on,
            min_depth=min_depth,
            expiry_days=expiry_days,
            expired=expired.get(role, 0),
            live_plans=plans.get(role, 0),
        )
        for role in ROLES
    ]
    sole: dict[str, list[str]] = {}
    for view in roles:
        if view["sole_holder"] is not None:
            sole.setdefault(str(view["sole_holder"]), []).append(str(view["role"]))
    key_people = [
        {"person": person, "sole_holder_of": sorted(roles_held)}
        for person, roles_held in sorted(sole.items())
    ]
    return {
        "on": on.isoformat(),
        "min_depth": min_depth,
        "roles": roles,
        "critical": [r["role"] for r in roles if r["verdict"] == "critical"],
        "thin": [r["role"] for r in roles if r["verdict"] == "thin"],
        "uncovered": [r["role"] for r in roles if r["uncovered"]],
        "key_people": key_people,
    }


def _holds(store: Store, person_id: int, role: str, on: date) -> bool:
    row = store.one(
        "SELECT expires_on FROM competencies" " WHERE person_id = ? AND role = ?",
        (person_id, role),
    )
    return row is not None and str(row["expires_on"]) >= on.isoformat()


def _plan_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "role": row["role"],
        "candidate": person_code(store, row["candidate_id"]),
        "mentor": person_code(store, row["mentor_id"]),
        "target_on": row["target_on"],
        "status": row["status"],
        "notes": row["notes"],
        "closed_on": row["closed_on"],
    }


def create_plan(
    store: Store,
    actor: str | None,
    *,
    role: str,
    candidate_ref: str | int,
    mentor_ref: str | int,
    target_on: date,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(role, ROLES, "role")
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    if target_on <= on:
        raise ValidationError("a succession target must be in the future")
    with store.write():
        candidate = get_person(store, candidate_ref)
        mentor = get_person(store, mentor_ref)
        if int(candidate["id"]) == int(mentor["id"]):
            raise ValidationError("a candidate cannot mentor themselves")
        for person, label in ((candidate, "candidate"), (mentor, "mentor")):
            if person["status"] != "active":
                raise ConflictError(
                    f"{label} {person['code']} is {person['status']};"
                    " succession needs active people"
                )
        if _holds(store, int(candidate["id"]), role, on):
            raise ConflictError(
                f"{candidate['code']} already holds {role} in date;"
                " there is nothing to succeed into"
            )
        if not _holds(store, int(mentor["id"]), role, on):
            raise ConflictError(
                f"mentor {mentor['code']} does not hold {role} in date;"
                " a mentor teaches what they hold"
            )
        live = store.one(
            "SELECT code FROM succession_plans WHERE candidate_id = ?"
            " AND role = ? AND status IN ('planned', 'in_training')",
            (candidate["id"], role),
        )
        if live is not None:
            raise ConflictError(
                f"{candidate['code']} already has live plan {live['code']}"
                f" for {role}"
            )
        code = next_code(store, "succession_plans", "SUC")
        plan_id = store.execute(
            "INSERT INTO succession_plans (code, role, candidate_id,"
            " mentor_id, target_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                role,
                candidate["id"],
                mentor["id"],
                target_on.isoformat(),
                notes,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "succession.plan_create",
            "succession_plan",
            plan_id,
            {"code": code, "role": role, "candidate": candidate["code"]},
        )
        return _plan_view(store, get_plan(store, plan_id))


def set_plan_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        plan = get_plan(store, ref)
        check_transition("succession plan", str(plan["status"]), status, STATUSES)
        if status == "ready" and not _holds(
            store, int(plan["candidate_id"]), str(plan["role"]), on
        ):
            candidate = person_code(store, plan["candidate_id"])
            raise ConflictError(
                f"{candidate} does not hold {plan['role']} in date yet;"
                " a plan is ready when the competency is on the book"
            )
        closed_on = on.isoformat() if status in ("ready", "abandoned") else None
        store.execute(
            "UPDATE succession_plans SET status = ?, closed_on = ?" " WHERE id = ?",
            (status, closed_on, plan["id"]),
        )
        store.audit(
            actor,
            f"succession.{status}",
            "succession_plan",
            int(plan["id"]),
            {"code": plan["code"], "from": plan["status"]},
        )
        return _plan_view(store, get_plan(store, int(plan["id"])))


def list_plans(
    store: Store,
    *,
    status: str | None = None,
    role: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    if role is not None:
        require_choice(role, ROLES, "role")
    sql = "SELECT * FROM succession_plans WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if role is not None:
        sql += " AND role = ?"
        params.append(role)
    sql += " ORDER BY target_on, id"
    return [_plan_view(store, row) for row in store.all(sql, tuple(params))]


def succession_report(
    store: Store,
    *,
    on: date | None = None,
    min_depth: int = DEFAULT_MIN_DEPTH,
) -> dict[str, Any]:
    on = on or date.today()
    report = depth_report(store, on=on, min_depth=min_depth)
    plans = list_plans(store)
    overdue = [
        plan
        for plan in plans
        if plan["status"] in ("planned", "in_training")
        and str(plan["target_on"]) < on.isoformat()
    ]
    report["plans"] = plans
    report["overdue_plans"] = overdue
    return report
