"""Rule book amendments: who has actually read the new rule.

A heritage railway runs on its rule book, and the rule book
changes: a new token procedure, a revised shunting limit, a
different way of protecting a failed train.  Issuing the
amendment is the easy half; the safety case rests on every
driver, guard and signalman having read and understood it
before the day it takes effect.  This book records that second
half.

An amendment is drafted against the safety-critical roles it
binds, issued with an effective date, and acknowledged person by
person.  Only people holding a live competency in a bound role
can acknowledge -- a signature from someone the amendment does
not bind, or whose competency has lapsed, proves nothing -- and
the outstanding list is derived from the competency register at
the moment of asking, so a newly qualified driver appears on it
without anyone remembering to add them.  An issued amendment
with acknowledgements cannot be quietly withdrawn; it is
superseded by its replacement, and the chain stays readable.
The report names amendments already in force with people still
outstanding, which is the list that should keep a manager awake.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person, require_active_person
from .errors import ConflictError, ValidationError
from .lookups import child_rows, person_code
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso
from .values import require_choice, require_int_range, require_text

ROLES = (
    "driver",
    "fireman",
    "guard",
    "signalman",
    "shunter",
    "ticket_inspector",
    "station_master",
)
ACK_METHODS = ("signed", "briefed", "assessed")
AMENDMENT_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("issued", "withdrawn"),
    "issued": ("superseded", "withdrawn"),
    "superseded": (),
    "withdrawn": (),
}
DEFAULT_SOON_DAYS = 30


def get_amendment(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "rule_amendments", ref, "rule amendment")


def _roles(store: Store, amendment_id: int) -> list[str]:
    rows = child_rows(store, "rule_amendment_roles", "amendment_id", amendment_id, "id")
    return [str(r["role"]) for r in rows]


def _bound_people(store: Store, roles: list[str], on: date) -> list[dict[str, Any]]:
    """Active people holding a live competency in any bound role."""
    if not roles:
        return []
    # Only "?" placeholders are interpolated; roles stay bound.
    placeholders = ", ".join("?" for _ in roles)
    return store.all(
        "SELECT DISTINCT p.* FROM people p"  # noqa: S608
        " JOIN competencies c ON c.person_id = p.id"
        f" WHERE p.status = 'active' AND c.role IN ({placeholders})"
        " AND c.expires_on >= ? ORDER BY p.code",
        (*roles, on.isoformat()),
    )


def _amendment_view(store: Store, row: dict[str, Any], *, on: date) -> dict[str, Any]:
    roles = _roles(store, int(row["id"]))
    acks = child_rows(
        store, "rule_acknowledgements", "amendment_id", int(row["id"]), "id"
    )
    bound = _bound_people(store, roles, on)
    acked_ids = {int(a["person_id"]) for a in acks}
    outstanding = [str(p["code"]) for p in bound if int(p["id"]) not in acked_ids]
    supersedes = (
        get_amendment(store, int(row["supersedes_id"]))["code"]
        if row["supersedes_id"] is not None
        else None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "section": row["section"],
        "summary": row["summary"],
        "status": row["status"],
        "roles": roles,
        "issued_on": row["issued_on"],
        "effective_on": row["effective_on"],
        "supersedes": supersedes,
        "acknowledgements": [
            {
                "person": person_code(store, a["person_id"]),
                "on": a["ack_on"],
                "method": a["method"],
                "late": bool(
                    row["effective_on"] is not None
                    and str(a["ack_on"]) > str(row["effective_on"])
                ),
            }
            for a in acks
        ],
        "bound_people": len(bound),
        "acknowledged": len([p for p in bound if int(p["id"]) in acked_ids]),
        "outstanding": outstanding,
        "in_force": bool(
            row["status"] == "issued"
            and row["effective_on"] is not None
            and str(row["effective_on"]) <= on.isoformat()
        ),
    }


def create_amendment(
    store: Store,
    actor: str | None,
    *,
    title: str,
    section: str,
    summary: str,
    roles: list[str],
    supersedes_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    title = require_text(title, what="amendment title", max_len=200)
    section = require_text(section, what="rule book section", max_len=60)
    summary = require_text(summary, what="amendment summary", max_len=1000)
    if not roles:
        raise ValidationError("an amendment binds at least one safety-critical role")
    unique_roles = list(dict.fromkeys(roles))
    for role in unique_roles:
        require_choice(role, ROLES, "bound role")
    with store.write():
        supersedes = None
        if supersedes_ref is not None:
            supersedes = get_amendment(store, supersedes_ref)
            if supersedes["status"] != "issued":
                raise ConflictError(
                    f"amendment {supersedes['code']} is"
                    f" {supersedes['status']}; only an issued amendment"
                    " is superseded"
                )
        code = next_code(store, "rule_amendments", "RULE")
        amendment_id = store.execute(
            "INSERT INTO rule_amendments (code, title, section, summary,"
            " supersedes_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                title,
                section,
                summary,
                supersedes["id"] if supersedes else None,
                now_iso(),
            ),
        )
        for role in unique_roles:
            store.execute(
                "INSERT INTO rule_amendment_roles (amendment_id, role)"
                " VALUES (?, ?)",
                (amendment_id, role),
            )
        store.audit(
            actor,
            "rulebook.amendment_create",
            "rule_amendment",
            amendment_id,
            {"code": code, "section": section, "roles": unique_roles},
        )
        return _amendment_view(store, get_amendment(store, amendment_id), on=on)


def issue_amendment(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    effective_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    """Issue a draft; its predecessor is superseded in the same act."""
    actor = require_actor(actor)
    on = on or date.today()
    if effective_on < on:
        raise ValidationError(
            "an amendment cannot take effect before it is issued;"
            " people need the chance to read it first"
        )
    with store.write():
        amendment = get_amendment(store, ref)
        check_transition(
            "rule amendment",
            str(amendment["status"]),
            "issued",
            AMENDMENT_STATUSES,
        )
        store.execute(
            "UPDATE rule_amendments SET status = 'issued', issued_on = ?,"
            " effective_on = ? WHERE id = ?",
            (on.isoformat(), effective_on.isoformat(), amendment["id"]),
        )
        if amendment["supersedes_id"] is not None:
            store.execute(
                "UPDATE rule_amendments SET status = 'superseded'"
                " WHERE id = ? AND status = 'issued'",
                (amendment["supersedes_id"],),
            )
        store.audit(
            actor,
            "rulebook.amendment_issue",
            "rule_amendment",
            int(amendment["id"]),
            {"code": amendment["code"], "effective_on": effective_on.isoformat()},
        )
        return _amendment_view(store, get_amendment(store, int(amendment["id"])), on=on)


def withdraw_amendment(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        amendment = get_amendment(store, ref)
        check_transition(
            "rule amendment",
            str(amendment["status"]),
            "withdrawn",
            AMENDMENT_STATUSES,
        )
        acks = child_rows(
            store, "rule_acknowledgements", "amendment_id", int(amendment["id"]), "id"
        )
        if acks:
            raise ConflictError(
                f"amendment {amendment['code']} has {len(acks)}"
                " acknowledgement(s); an acknowledged rule is"
                " superseded, never quietly withdrawn"
            )
        store.execute(
            "UPDATE rule_amendments SET status = 'withdrawn' WHERE id = ?",
            (amendment["id"],),
        )
        store.audit(
            actor,
            "rulebook.amendment_withdraw",
            "rule_amendment",
            int(amendment["id"]),
            {"code": amendment["code"]},
        )
        return _amendment_view(store, get_amendment(store, int(amendment["id"])), on=on)


def acknowledge(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    person_ref: str | int,
    method: str = "signed",
    on: date | None = None,
) -> dict[str, Any]:
    """Record that a bound, currently competent person has read it."""
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(method, ACK_METHODS, "acknowledgement method")
    with store.write():
        amendment = get_amendment(store, ref)
        if amendment["status"] != "issued":
            raise ConflictError(
                f"amendment {amendment['code']} is {amendment['status']};"
                " only an issued amendment is acknowledged"
            )
        if on.isoformat() < str(amendment["issued_on"]):
            raise ValidationError("acknowledgement predates the amendment's issue date")
        person = get_person(store, person_ref)
        require_active_person(person, "acknowledging a rule amendment")
        roles = _roles(store, int(amendment["id"]))
        bound = {int(p["id"]) for p in _bound_people(store, roles, on)}
        if int(person["id"]) not in bound:
            raise ConflictError(
                f"{person['code']} holds no live {'/'.join(roles)}"
                " competency; the amendment does not bind them and"
                " their signature would prove nothing"
            )
        existing = store.one(
            "SELECT id FROM rule_acknowledgements"
            " WHERE amendment_id = ? AND person_id = ?",
            (amendment["id"], person["id"]),
        )
        if existing is not None:
            raise ConflictError(
                f"{person['code']} has already acknowledged" f" {amendment['code']}"
            )
        store.execute(
            "INSERT INTO rule_acknowledgements (amendment_id, person_id,"
            " ack_on, method, created_at) VALUES (?, ?, ?, ?, ?)",
            (amendment["id"], person["id"], on.isoformat(), method, now_iso()),
        )
        store.audit(
            actor,
            "rulebook.acknowledge",
            "rule_amendment",
            int(amendment["id"]),
            {"code": amendment["code"], "person": person["code"], "method": method},
        )
        return _amendment_view(store, get_amendment(store, int(amendment["id"])), on=on)


def list_amendments(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None and status not in AMENDMENT_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(AMENDMENT_STATUSES)}")
    sql = "SELECT * FROM rule_amendments"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY id"
    return [_amendment_view(store, row, on=on) for row in store.all(sql, params)]


def show_amendment(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _amendment_view(store, get_amendment(store, ref), on=on or date.today())


def rulebook_report(
    store: Store,
    *,
    on: date | None = None,
    soon_days: int = DEFAULT_SOON_DAYS,
) -> dict[str, Any]:
    """In-force gaps, imminent effective dates and draft backlog."""
    on = on or date.today()
    require_int_range(soon_days, what="soon days", low=1, high=180)
    amendments = list_amendments(store, on=on)
    issued = [a for a in amendments if a["status"] == "issued"]
    in_force_gaps = [
        {
            "code": a["code"],
            "title": a["title"],
            "effective_on": a["effective_on"],
            "outstanding": a["outstanding"],
        }
        for a in issued
        if a["in_force"] and a["outstanding"]
    ]
    soon_before = (on + timedelta(days=soon_days)).isoformat()
    effective_soon = [
        {
            "code": a["code"],
            "title": a["title"],
            "effective_on": a["effective_on"],
            "outstanding": a["outstanding"],
        }
        for a in issued
        if not a["in_force"] and str(a["effective_on"]) <= soon_before
    ]
    return {
        "on": on.isoformat(),
        "amendments": len(amendments),
        "drafts": [a["code"] for a in amendments if a["status"] == "draft"],
        "issued": len(issued),
        "superseded": sum(1 for a in amendments if a["status"] == "superseded"),
        "in_force_with_outstanding": in_force_gaps,
        "effective_soon": effective_soon,
        "fully_acknowledged": [
            a["code"] for a in issued if not a["outstanding"] and a["bound_people"]
        ],
    }
