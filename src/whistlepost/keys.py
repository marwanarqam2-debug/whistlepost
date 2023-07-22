"""Key and padlock register: who can get in, and who holds what.

Every signal box, shed, office and lineside cabinet on a heritage
railway is locked, and the keys walk about in people's pockets.
The register models a lock (a place, optionally at a station, with
the cost of rekeying it and a cap on how many copies may exist)
and its physical keys, each stamped with a serial and belonging to
a generation.  Cutting a copy needs a named authoriser and counts
against the cap, so duplicates are controlled rather than
discovered.  A key is in the safe, issued to one active person
with a due date, lost, destroyed under witness, or superseded.

Losing a key does not end with a shrug: the lock is flagged as
needing a rekey until it is done.  Rekeying bumps the generation,
supersedes every surviving old key, recalls open issues of the old
generation and records what it cost and why; only then can new
copies be cut.  Long-term holders verify their key periodically,
and the report names overdue returns, locks awaiting rekey,
unverified keys and the rekey bill -- the audit a insurer or a
safety inspector actually asks for.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import (
    format_money,
    normalize_code,
    require_int_range,
    require_text,
)

LOCK_KINDS = (
    "signal_box",
    "shed",
    "office",
    "station_building",
    "cabinet",
    "gate",
    "other",
)
KEY_STATUSES: dict[str, tuple[str, ...]] = {
    "in_safe": ("issued", "destroyed", "superseded"),
    "issued": ("in_safe", "lost", "superseded"),
    "lost": ("superseded",),
    "destroyed": (),
    "superseded": (),
}
ISSUE_STATUSES = ("open", "returned", "lost", "recalled")
VERIFY_DAYS = 180
MAX_LOAN_DAYS = 365


def get_lock(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "locks", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such lock: {ref!r}")
    return row


def get_key(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "keys", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such key: {ref!r}")
    return row


def _needs_rekey(store: Store, lock: dict[str, Any]) -> bool:
    row = store.one(
        "SELECT COUNT(*) AS n FROM keys WHERE lock_id = ?"
        " AND generation = ? AND status = 'lost'",
        (lock["id"], lock["generation"]),
    )
    return bool(row and int(row["n"]))


def _lock_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    station = None
    if row["station_id"] is not None:
        found = store.one(
            "SELECT code FROM stations WHERE id = ?", (row["station_id"],)
        )
        station = str(found["code"]) if found else None
    counts = store.all(
        "SELECT status, COUNT(*) AS n FROM keys"
        " WHERE lock_id = ? AND generation = ? GROUP BY status",
        (row["id"], row["generation"]),
    )
    by_status = {str(r["status"]): int(r["n"]) for r in counts}
    holders = store.all(
        "SELECT p.code AS person, k.code AS key_code, i.due_on AS due_on"
        " FROM key_issues i JOIN keys k ON k.id = i.key_id"
        " JOIN people p ON p.id = i.person_id"
        " WHERE k.lock_id = ? AND i.status = 'open' ORDER BY p.code",
        (row["id"],),
    )
    rekeys = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cents"
        " FROM rekey_events WHERE lock_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "station": station,
        "status": row["status"],
        "generation": row["generation"],
        "max_copies": row["max_copies"],
        "rekey_cost_cents": row["rekey_cost_cents"],
        "rekey_cost": format_money(int(row["rekey_cost_cents"])),
        "needs_rekey": _needs_rekey(store, row),
        "keys_by_status": by_status,
        "live_copies": sum(by_status.get(s, 0) for s in ("in_safe", "issued", "lost")),
        "holders": [dict(h) for h in holders],
        "rekeys": int(rekeys["n"]) if rekeys else 0,
        "rekey_spent_cents": int(rekeys["cents"]) if rekeys else 0,
    }


def add_lock(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    kind: str,
    station_ref: str | int | None = None,
    max_copies: int = 6,
    rekey_cost_cents: int = 0,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="lock code")
    name = require_text(name, what="lock name", max_len=120)
    if kind not in LOCK_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(LOCK_KINDS)}")
    require_int_range(max_copies, what="max copies", low=1, high=50)
    require_int_range(rekey_cost_cents, what="rekey cost", low=0, high=10**9)
    with store.write():
        if store.one("SELECT id FROM locks WHERE code = ?", (code,)):
            raise ConflictError(f"lock {code} already exists")
        station_id = None
        if station_ref is not None:
            station_id = int(get_station(store, station_ref)["id"])
        lock_id = store.execute(
            "INSERT INTO locks (code, name, kind, station_id,"
            " max_copies, rekey_cost_cents, generation, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, 1, 'active', ?)",
            (code, name, kind, station_id, max_copies, rekey_cost_cents, now_iso()),
        )
        store.audit(
            actor, "key.lock_add", "lock", lock_id, {"code": code, "kind": kind}
        )
        return _lock_view(store, get_lock(store, lock_id))


def cut_key(
    store: Store,
    actor: str | None,
    lock_ref: str | int,
    *,
    serial: str,
    authoriser_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    serial = require_text(serial, what="key serial", max_len=40).upper()
    on = on or date.today()
    with store.write():
        lock = get_lock(store, lock_ref)
        if lock["status"] != "active":
            raise ConflictError(f"lock {lock['code']} is retired")
        if _needs_rekey(store, lock):
            raise ConflictError(
                f"lock {lock['code']} has a lost key outstanding;"
                " rekey it before cutting more copies"
            )
        authoriser = get_person(store, authoriser_ref)
        if authoriser["status"] != "active":
            raise ConflictError(f"authoriser {authoriser['code']} is not active")
        live = store.one(
            "SELECT COUNT(*) AS n FROM keys WHERE lock_id = ?"
            " AND generation = ? AND status IN ('in_safe', 'issued', 'lost')",
            (lock["id"], lock["generation"]),
        )
        if live is not None and int(live["n"]) >= int(lock["max_copies"]):
            raise ConflictError(
                f"lock {lock['code']} already has {lock['max_copies']}"
                " live copies, its cap"
            )
        clash = store.one(
            "SELECT code FROM keys WHERE lock_id = ? AND generation = ?"
            " AND serial = ?",
            (lock["id"], lock["generation"], serial),
        )
        if clash is not None:
            raise ConflictError(
                f"serial {serial} is already stamped on {clash['code']}"
            )
        code = next_code(store, "keys", "KEY")
        key_id = store.execute(
            "INSERT INTO keys (code, lock_id, generation, serial,"
            " status, cut_on, authorised_by_id, created_at)"
            " VALUES (?, ?, ?, ?, 'in_safe', ?, ?, ?)",
            (
                code,
                lock["id"],
                lock["generation"],
                serial,
                on.isoformat(),
                authoriser["id"],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "key.cut",
            "key",
            key_id,
            {
                "code": code,
                "lock": lock["code"],
                "serial": serial,
                "authoriser": authoriser["code"],
            },
        )
        return _key_view(store, get_key(store, key_id), on)


def _open_issue(store: Store, key_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM key_issues WHERE key_id = ? AND status = 'open'",
        (key_id,),
    )


def _key_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    lock = get_lock(store, int(row["lock_id"]))
    issue = _open_issue(store, int(row["id"]))
    holder = None
    holder_status = None
    due_on = None
    overdue = False
    last_verified = None
    if issue is not None:
        person = store.one(
            "SELECT code, status FROM people WHERE id = ?",
            (issue["person_id"],),
        )
        holder = str(person["code"]) if person else None
        holder_status = str(person["status"]) if person else None
        due_on = str(issue["due_on"])
        overdue = date.fromisoformat(due_on) < on
        verified = store.one(
            "SELECT MAX(on_date) AS on_date FROM key_verifications"
            " WHERE issue_id = ?",
            (issue["id"],),
        )
        if verified is not None and verified["on_date"]:
            last_verified = str(verified["on_date"])
    return {
        "id": row["id"],
        "code": row["code"],
        "lock": lock["code"],
        "lock_name": lock["name"],
        "generation": row["generation"],
        "serial": row["serial"],
        "status": row["status"],
        "cut_on": row["cut_on"],
        "holder": holder,
        "holder_status": holder_status,
        "issue_id": int(issue["id"]) if issue else None,
        "issued_on": str(issue["issued_on"]) if issue else None,
        "due_on": due_on,
        "overdue": overdue,
        "last_verified_on": last_verified,
        "verification_due": bool(
            issue is not None
            and (
                date.fromisoformat(last_verified or str(issue["issued_on"]))
                + timedelta(days=VERIFY_DAYS)
                < on
            )
        ),
    }


def issue_key(
    store: Store,
    actor: str | None,
    key_ref: str | int,
    *,
    person_ref: str | int,
    due_on: date,
    on: date | None = None,
    purpose: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if due_on < on:
        raise ValidationError("a key cannot be due back before it goes out")
    if (due_on - on).days > MAX_LOAN_DAYS:
        raise ValidationError("a key issue runs at most a year")
    with store.write():
        key = get_key(store, key_ref)
        check_transition("key", str(key["status"]), "issued", KEY_STATUSES)
        lock = get_lock(store, int(key["lock_id"]))
        if lock["status"] != "active" or int(key["generation"]) != int(
            lock["generation"]
        ):
            raise ConflictError(f"key {key['code']} no longer fits {lock['code']}")
        person = get_person(store, person_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is {person['status']}, not active")
        held = store.one(
            "SELECT k.code AS code FROM key_issues i"
            " JOIN keys k ON k.id = i.key_id"
            " WHERE k.lock_id = ? AND i.person_id = ? AND i.status = 'open'",
            (lock["id"], person["id"]),
        )
        if held is not None:
            raise ConflictError(
                f"{person['code']} already holds {held['code']}" f" for {lock['code']}"
            )
        issue_id = store.execute(
            "INSERT INTO key_issues (key_id, person_id, issued_on,"
            " due_on, status, purpose, created_at)"
            " VALUES (?, ?, ?, ?, 'open', ?, ?)",
            (
                key["id"],
                person["id"],
                on.isoformat(),
                due_on.isoformat(),
                purpose.strip()[:200],
                now_iso(),
            ),
        )
        store.execute("UPDATE keys SET status = 'issued' WHERE id = ?", (key["id"],))
        store.audit(
            actor,
            "key.issue",
            "key",
            int(key["id"]),
            {
                "code": key["code"],
                "person": person["code"],
                "due_on": due_on.isoformat(),
            },
        )
        view = _key_view(store, get_key(store, int(key["id"])), on)
        view["issue_id"] = issue_id
        return view


def _close_open_issue(
    store: Store, key: dict[str, Any], status: str, on: date
) -> dict[str, Any]:
    issue = _open_issue(store, int(key["id"]))
    if issue is None:
        raise ConflictError(f"key {key['code']} is not issued to anyone")
    if on < date.fromisoformat(str(issue["issued_on"])):
        raise ValidationError("a key cannot come back before it went out")
    store.execute(
        "UPDATE key_issues SET status = ?, returned_on = ? WHERE id = ?",
        (status, on.isoformat(), issue["id"]),
    )
    return issue


def return_key(
    store: Store,
    actor: str | None,
    key_ref: str | int,
    *,
    damaged: bool = False,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        key = get_key(store, key_ref)
        _close_open_issue(store, key, "returned", on)
        # A damaged key is destroyed, not put back in the safe.
        target = "destroyed" if damaged else "in_safe"
        store.execute("UPDATE keys SET status = ? WHERE id = ?", (target, key["id"]))
        store.audit(
            actor,
            "key.return",
            "key",
            int(key["id"]),
            {"code": key["code"], "damaged": damaged},
        )
        return _key_view(store, get_key(store, int(key["id"])), on)


def report_lost(
    store: Store,
    actor: str | None,
    key_ref: str | int,
    *,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        key = get_key(store, key_ref)
        check_transition("key", str(key["status"]), "lost", KEY_STATUSES)
        _close_open_issue(store, key, "lost", on)
        store.execute("UPDATE keys SET status = 'lost' WHERE id = ?", (key["id"],))
        lock = get_lock(store, int(key["lock_id"]))
        store.audit(
            actor,
            "key.lost",
            "key",
            int(key["id"]),
            {"code": key["code"], "lock": lock["code"], "note": note.strip()[:300]},
        )
        view = _key_view(store, get_key(store, int(key["id"])), on)
        view["lock_needs_rekey"] = _needs_rekey(store, lock)
        view["rekey_cost_cents"] = lock["rekey_cost_cents"]
        return view


def verify_key(
    store: Store,
    actor: str | None,
    key_ref: str | int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """The holder presents the key; the sighting is recorded."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        key = get_key(store, key_ref)
        issue = _open_issue(store, int(key["id"]))
        if issue is None:
            raise ConflictError(f"key {key['code']} is not issued; nothing to verify")
        if on < date.fromisoformat(str(issue["issued_on"])):
            raise ValidationError("a verification cannot predate the issue")
        store.execute(
            "INSERT INTO key_verifications (issue_id, on_date, created_at)"
            " VALUES (?, ?, ?)",
            (issue["id"], on.isoformat(), now_iso()),
        )
        store.audit(actor, "key.verify", "key", int(key["id"]), {"code": key["code"]})
        return _key_view(store, get_key(store, int(key["id"])), on)


def destroy_key(
    store: Store,
    actor: str | None,
    key_ref: str | int,
    *,
    witness_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        key = get_key(store, key_ref)
        check_transition("key", str(key["status"]), "destroyed", KEY_STATUSES)
        witness = get_person(store, witness_ref)
        if witness["status"] != "active":
            raise ConflictError(f"witness {witness['code']} is not active")
        store.execute("UPDATE keys SET status = 'destroyed' WHERE id = ?", (key["id"],))
        store.audit(
            actor,
            "key.destroy",
            "key",
            int(key["id"]),
            {"code": key["code"], "witness": witness["code"], "on": on.isoformat()},
        )
        return _key_view(store, get_key(store, int(key["id"])), on)


def rekey_lock(
    store: Store,
    actor: str | None,
    lock_ref: str | int,
    *,
    reason: str,
    cost_cents: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="rekey reason", max_len=300)
    on = on or date.today()
    if cost_cents is not None:
        require_int_range(cost_cents, what="rekey cost", low=0, high=10**9)
    with store.write():
        lock = get_lock(store, lock_ref)
        if lock["status"] != "active":
            raise ConflictError(f"lock {lock['code']} is retired")
        cost = int(lock["rekey_cost_cents"]) if cost_cents is None else cost_cents
        old_generation = int(lock["generation"])
        # Open issues of the old generation are recalled: those keys
        # no longer open anything.
        recalled = store.all(
            "SELECT i.id AS id FROM key_issues i"
            " JOIN keys k ON k.id = i.key_id"
            " WHERE k.lock_id = ? AND k.generation = ? AND i.status = 'open'",
            (lock["id"], old_generation),
        )
        for row in recalled:
            store.execute(
                "UPDATE key_issues SET status = 'recalled',"
                " returned_on = ? WHERE id = ?",
                (on.isoformat(), row["id"]),
            )
        store.execute(
            "UPDATE keys SET status = 'superseded' WHERE lock_id = ?"
            " AND generation = ? AND status IN ('in_safe', 'issued', 'lost')",
            (lock["id"], old_generation),
        )
        store.execute(
            "UPDATE locks SET generation = generation + 1 WHERE id = ?",
            (lock["id"],),
        )
        store.execute(
            "INSERT INTO rekey_events (lock_id, from_generation,"
            " on_date, reason, cost_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (lock["id"], old_generation, on.isoformat(), reason, cost, now_iso()),
        )
        store.audit(
            actor,
            "key.rekey",
            "lock",
            int(lock["id"]),
            {
                "code": lock["code"],
                "from_generation": old_generation,
                "cost_cents": cost,
                "reason": reason,
            },
        )
        view = _lock_view(store, get_lock(store, int(lock["id"])))
        view["recalled_issues"] = len(recalled)
        return view


def retire_lock(store: Store, actor: str | None, lock_ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        lock = get_lock(store, lock_ref)
        if lock["status"] == "retired":
            raise ConflictError(f"lock {lock['code']} is already retired")
        live = store.one(
            "SELECT COUNT(*) AS n FROM keys WHERE lock_id = ?"
            " AND status IN ('in_safe', 'issued')",
            (lock["id"],),
        )
        if live is not None and int(live["n"]):
            raise ConflictError(
                f"{live['n']} keys for {lock['code']} are still live;"
                " destroy or take them back first"
            )
        store.execute("UPDATE locks SET status = 'retired' WHERE id = ?", (lock["id"],))
        store.audit(
            actor,
            "key.lock_retire",
            "lock",
            int(lock["id"]),
            {"code": lock["code"]},
        )
        return _lock_view(store, get_lock(store, int(lock["id"])))


def list_locks(store: Store, *, kind: str | None = None) -> list[dict[str, Any]]:
    if kind is not None and kind not in LOCK_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(LOCK_KINDS)}")
    sql = "SELECT * FROM locks WHERE 1 = 1"
    params: list[Any] = []
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY kind, code"
    return [_lock_view(store, r) for r in store.all(sql, tuple(params))]


def show_lock(store: Store, ref: str | int) -> dict[str, Any]:
    return _lock_view(store, get_lock(store, ref))


def list_keys(
    store: Store,
    *,
    lock_ref: str | int | None = None,
    person_ref: str | int | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in KEY_STATUSES:
        raise ValidationError(
            f"status must be one of {', '.join(sorted(KEY_STATUSES))}"
        )
    sql = "SELECT k.* FROM keys k WHERE 1 = 1"
    params: list[Any] = []
    if lock_ref is not None:
        sql += " AND k.lock_id = ?"
        params.append(get_lock(store, lock_ref)["id"])
    if person_ref is not None:
        sql += (
            " AND k.id IN (SELECT key_id FROM key_issues"
            " WHERE person_id = ? AND status = 'open')"
        )
        params.append(get_person(store, person_ref)["id"])
    if status is not None:
        sql += " AND k.status = ?"
        params.append(status)
    sql += " ORDER BY k.code"
    return [_key_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_key(store: Store, ref: str | int, *, on: date | None = None) -> dict[str, Any]:
    return _key_view(store, get_key(store, ref), on)


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    issued = list_keys(store, status="issued", on=on)
    locks = list_locks(store)
    return {
        "on": on.isoformat(),
        "overdue": [k for k in issued if k["overdue"]],
        "verification_due": [k for k in issued if k["verification_due"]],
        "locks_needing_rekey": [lock for lock in locks if lock["needs_rekey"]],
        "held_by_inactive": [k for k in issued if k["holder_status"] != "active"],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    locks = list_locks(store)
    keys = list_keys(store, on=on)
    by_status: dict[str, int] = {}
    for key in keys:
        by_status[str(key["status"])] = by_status.get(str(key["status"]), 0) + 1
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "locks": len(locks),
        "active_locks": sum(1 for lock in locks if lock["status"] == "active"),
        "keys_by_status": by_status,
        "issued_out": by_status.get("issued", 0),
        "overdue": len(due["overdue"]),
        "verification_due": len(due["verification_due"]),
        "locks_needing_rekey": [lock["code"] for lock in due["locks_needing_rekey"]],
        "rekey_exposure_cents": sum(
            int(lock["rekey_cost_cents"]) for lock in due["locks_needing_rekey"]
        ),
        "rekeys_done": sum(int(lock["rekeys"]) for lock in locks),
        "rekey_spent_cents": sum(int(lock["rekey_spent_cents"]) for lock in locks),
    }
