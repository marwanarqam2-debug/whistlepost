"""Actor registry: who may write, and in what role.

Every mutation already names its actor and writes that name into
the audit log, but until now the name was free text: anyone who
could run the binary could sign any name.  This book closes that
gap as far as a single-file CLI honestly can.  Once the registry
holds anyone, ``Store.audit`` refuses a mutation whose actor is
not a registered, active operator or admin, inside the same
transaction, so a refused change leaves no trace but the refusal.
An empty registry keeps the old behaviour, so existing databases
and the quick start keep working until the railway chooses to
register its people.

Roles are deliberately coarse: ``admin`` manages the registry
itself, ``operator`` writes the operating books, ``viewer`` may
be named for read-only duties and can write nothing.  The first
actor registered must be an admin -- a registry nobody can manage
is worse than none -- and the last active admin can neither be
suspended nor demoted, for the same reason.  Registering,
suspending, reinstating and re-roling are admin acts once the
registry exists; the bootstrap registration is the one exception,
and it is audited like everything else.

This is authorisation, not authentication: there is still no
credential, so it stops honest mistakes and casual misuse, not a
determined person with the database file.  SECURITY.md says so.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .crew import get_person
from .errors import AuthorizationError, ConflictError
from .lookups import child_rows
from .mutations import require_actor
from .store import Store, get_record, next_code, now_iso
from .values import require_choice, require_text

ROLES = ("admin", "operator", "viewer")
WRITE_ROLES = ("admin", "operator")
STATUSES = ("active", "suspended")
DEFAULT_DORMANT_DAYS = 90


def get_actor(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "actors", ref, "actor")


def registry_open(store: Store) -> bool:
    """True while nobody is registered and writes stay unenforced."""
    row = store.one("SELECT COUNT(*) AS n FROM actors")
    return not row or int(row["n"]) == 0


def _active_admins(store: Store) -> int:
    row = store.one(
        "SELECT COUNT(*) AS n FROM actors" " WHERE role = 'admin' AND status = 'active'"
    )
    return int(row["n"]) if row else 0


def _require_admin(store: Store, actor: str) -> dict[str, Any]:
    row = store.one("SELECT * FROM actors WHERE name = ?", (actor,))
    if row is None or row["role"] != "admin" or row["status"] != "active":
        raise AuthorizationError(
            f"{actor} is not an active admin; the actor registry"
            " is managed by admins"
        )
    return row


def _event(
    store: Store,
    actor_id: int,
    kind: str,
    by_actor: str,
    on: date,
    *,
    from_role: str | None = None,
    to_role: str | None = None,
    reason: str = "",
) -> None:
    store.execute(
        "INSERT INTO actor_events (actor_id, kind, from_role, to_role,"
        " by_actor, reason, on_date, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            actor_id,
            kind,
            from_role,
            to_role,
            by_actor,
            reason,
            on.isoformat(),
            now_iso(),
        ),
    )


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    events = child_rows(store, "actor_events", "actor_id", int(row["id"]), "id")
    activity = store.one(
        "SELECT COUNT(*) AS n, MAX(created_at) AS last_at"
        " FROM audit_log WHERE actor = ?",
        (row["name"],),
    )
    person = None
    if row["person_id"] is not None:
        found = store.one(
            "SELECT code FROM people WHERE id = ?", (int(row["person_id"]),)
        )
        person = found["code"] if found else None
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "role": row["role"],
        "status": row["status"],
        "person": person,
        "created_on": row["created_on"],
        "suspended_on": row["suspended_on"],
        "audit_entries": int(activity["n"]) if activity else 0,
        "last_audit_at": activity["last_at"] if activity else None,
        "events": [
            {
                "kind": event["kind"],
                "from_role": event["from_role"],
                "to_role": event["to_role"],
                "by": event["by_actor"],
                "reason": event["reason"],
                "on": event["on_date"],
            }
            for event in events
        ],
    }


def register_actor(
    store: Store,
    actor: str | None,
    *,
    name: str,
    role: str,
    person_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    name = require_text(name, what="actor name", max_len=80)
    role = require_choice(role, ROLES, "actor role")
    with store.write():
        bootstrap = registry_open(store)
        if bootstrap and role != "admin":
            raise ConflictError(
                "the first registered actor must be an admin;"
                " a registry nobody can manage is worse than none"
            )
        if not bootstrap:
            _require_admin(store, actor)
        clash = store.one("SELECT code FROM actors WHERE name = ?", (name,))
        if clash is not None:
            raise ConflictError(f"{name} is already registered as {clash['code']}")
        person_id = None
        if person_ref is not None:
            person_id = int(get_person(store, person_ref)["id"])
        code = next_code(store, "actors", "ACT")
        actor_id = store.execute(
            "INSERT INTO actors (code, name, role, status, person_id,"
            " created_on, created_at) VALUES (?, ?, ?, 'active', ?, ?, ?)",
            (code, name, role, person_id, on.isoformat(), now_iso()),
        )
        _event(store, actor_id, "registered", actor, on, to_role=role)
        store.audit(
            actor,
            "actor.registered",
            "actors",
            actor_id,
            {"code": code, "name": name, "role": role, "bootstrap": bootstrap},
        )
        return _view(store, get_actor(store, actor_id))


def set_role(
    store: Store,
    actor: str | None,
    ref: str | int,
    role: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    role = require_choice(role, ROLES, "actor role")
    reason = reason.strip()
    with store.write():
        _require_admin(store, actor)
        row = get_actor(store, ref)
        if row["role"] == role:
            raise ConflictError(f"{row['code']} is already {role}")
        if (
            row["role"] == "admin"
            and row["status"] == "active"
            and _active_admins(store) <= 1
        ):
            raise ConflictError(
                f"{row['code']} is the last active admin and cannot"
                " be demoted; promote another admin first"
            )
        store.execute("UPDATE actors SET role = ? WHERE id = ?", (role, int(row["id"])))
        _event(
            store,
            int(row["id"]),
            "role_changed",
            actor,
            on,
            from_role=str(row["role"]),
            to_role=role,
            reason=reason,
        )
        store.audit(
            actor,
            "actor.role_changed",
            "actors",
            int(row["id"]),
            {"code": row["code"], "from": row["role"], "to": role},
        )
        return _view(store, get_actor(store, int(row["id"])))


def set_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    status = require_choice(status, STATUSES, "actor status")
    reason = reason.strip()
    with store.write():
        _require_admin(store, actor)
        row = get_actor(store, ref)
        if row["status"] == status:
            raise ConflictError(f"{row['code']} is already {status}")
        if status == "suspended" and not reason:
            raise ConflictError("suspending an actor needs a reason for the record")
        if (
            status == "suspended"
            and row["role"] == "admin"
            and _active_admins(store) <= 1
        ):
            raise ConflictError(
                f"{row['code']} is the last active admin and cannot"
                " be suspended; promote another admin first"
            )
        store.execute(
            "UPDATE actors SET status = ?, suspended_on = ? WHERE id = ?",
            (
                status,
                on.isoformat() if status == "suspended" else None,
                int(row["id"]),
            ),
        )
        _event(
            store,
            int(row["id"]),
            "suspended" if status == "suspended" else "reinstated",
            actor,
            on,
            reason=reason,
        )
        store.audit(
            actor,
            f"actor.{'suspended' if status == 'suspended' else 'reinstated'}",
            "actors",
            int(row["id"]),
            {"code": row["code"], "name": row["name"], "reason": reason},
        )
        return _view(store, get_actor(store, int(row["id"])))


def show_actor(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_actor(store, ref))


def list_actors(
    store: Store,
    *,
    role: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if role is not None:
        role = require_choice(role, ROLES, "actor role")
    if status is not None:
        status = require_choice(status, STATUSES, "actor status")
    rows = store.all("SELECT * FROM actors ORDER BY code")
    return [
        _view(store, row)
        for row in rows
        if (role is None or row["role"] == role)
        and (status is None or row["status"] == status)
    ]


def actor_policy(store: Store) -> dict[str, Any]:
    """Whether an empty registry refuses writes, and who set that."""
    row = store.one("SELECT * FROM actor_policy WHERE id = 1")
    registered = store.one("SELECT COUNT(*) AS n FROM actors")
    return {
        "require_registry": bool(row and row["require_registry"]),
        "registered_actors": int(registered["n"]) if registered else 0,
        "updated_by": row["updated_by"] if row else "",
        "updated_on": row["updated_on"] if row else None,
    }


def set_actor_policy(
    store: Store,
    actor: str | None,
    *,
    require_registry: bool,
    on: date | None = None,
) -> dict[str, Any]:
    """Require (or stop requiring) a registry for every write.

    With a registry in place only an admin may change the policy.
    Enabling it on an empty registry is allowed -- that is the
    point: from then on the only write accepted is registering
    the first admin, so a fresh database can be locked before it
    is handed over instead of after someone remembers.
    """
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        if not registry_open(store):
            _require_admin(store, actor)
        current = actor_policy(store)
        if current["require_registry"] == require_registry:
            raise ConflictError(
                "actor policy already"
                + (" requires" if require_registry else " does not require")
                + " a registry"
            )
        store.execute(
            "UPDATE actor_policy SET require_registry = ?,"
            " updated_by = ?, updated_on = ? WHERE id = 1",
            (1 if require_registry else 0, actor, on.isoformat()),
        )
        store.audit(
            actor,
            "actor.policy_require" if require_registry else "actor.policy_relax",
            "actor_policy",
            1,
            {"require_registry": require_registry},
        )
        return actor_policy(store)


def actor_report(
    store: Store,
    *,
    on: date | None = None,
    dormant_days: int = DEFAULT_DORMANT_DAYS,
) -> dict[str, Any]:
    """Registry health: coverage, dormancy and unregistered history."""
    on = on or date.today()
    rows = store.all("SELECT * FROM actors ORDER BY code")
    views = [_view(store, row) for row in rows]
    dormant = []
    for view in views:
        last = view["last_audit_at"]
        if view["status"] != "active":
            continue
        if last is None:
            dormant.append(
                {"code": view["code"], "name": view["name"], "last_audit_at": None}
            )
        elif (on - date.fromisoformat(str(last)[:10])).days > dormant_days:
            dormant.append(
                {
                    "code": view["code"],
                    "name": view["name"],
                    "last_audit_at": last,
                }
            )
    unregistered = store.all(
        "SELECT actor, COUNT(*) AS n FROM audit_log"
        " WHERE actor NOT IN (SELECT name FROM actors)"
        " GROUP BY actor ORDER BY n DESC, actor"
    )
    return {
        "enforced": bool(rows),
        "actors": len(rows),
        "active_admins": _active_admins(store),
        "by_role": {
            role: sum(1 for row in rows if row["role"] == role) for role in ROLES
        },
        "suspended": [v["code"] for v in views if v["status"] == "suspended"],
        "dormant": dormant,
        "dormant_days": dormant_days,
        "unregistered_history": [
            {"actor": row["actor"], "entries": int(row["n"])} for row in unregistered
        ],
        "on": on.isoformat(),
    }
