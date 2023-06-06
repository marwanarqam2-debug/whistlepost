"""Controlled documents: the rule book and who has read it.

A heritage railway runs on written instructions -- the rule book,
operating instructions, the emergency plan -- and on being able to
prove that the people who work to them have read the current issue.
A document here is controlled: it has an owner, a review interval
and an audience named by crew role.  New text is drafted as a
version, approved by somebody other than its author, and only then
becomes current, superseding the issue before it.  There is never
more than one draft and never more than one current version.

Acknowledgement is personal and version-specific: when a new issue
takes effect, yesterday's signature does not carry over.  Only an
active person holding a live competency in one of the audience
roles may acknowledge, and only on or after the effective date.
The outstanding list is derived from the competency book, so a
volunteer who qualifies tomorrow appears on it tomorrow, and the
review-due list derives each document's next review from its
current version's effective date plus the review interval.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import ROLES, get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import require_int_range, require_text

KINDS = (
    "rule_book",
    "operating_instruction",
    "safety_policy",
    "maintenance_manual",
    "emergency_plan",
)
STATUSES = ("active", "withdrawn")
VERSION_STATUSES = ("draft", "current", "superseded")


def get_document(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "controlled_documents",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such controlled document: {ref!r}")
    return row


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year = day.year + month // 12
    month = month % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def _person_code(store: Store, person_id: int | None) -> str | None:
    if person_id is None:
        return None
    row = store.one("SELECT code FROM people WHERE id = ?", (person_id,))
    return str(row["code"]) if row else None


def _current_version(store: Store, document_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM document_versions"
        " WHERE document_id = ? AND status = 'current'",
        (document_id,),
    )


def _audience(store: Store, document_id: int) -> list[str]:
    return [
        str(row["role"])
        for row in store.all(
            "SELECT role FROM document_audiences"
            " WHERE document_id = ? ORDER BY role",
            (document_id,),
        )
    ]


def _required_people(store: Store, document_id: int, on: date) -> list[dict[str, Any]]:
    """Active people holding a live audience competency on ``on``."""
    return store.all(
        "SELECT DISTINCT p.id, p.code, p.name FROM people p"
        " JOIN competencies c ON c.person_id = p.id"
        " JOIN document_audiences a ON a.role = c.role"
        " WHERE a.document_id = ? AND p.status = 'active'"
        " AND c.expires_on >= ? ORDER BY p.code",
        (document_id, on.isoformat()),
    )


def _version_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    acks = store.one(
        "SELECT COUNT(*) AS n FROM document_acknowledgements" " WHERE version_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "version_no": row["version_no"],
        "status": row["status"],
        "summary": row["summary"],
        "author": _person_code(store, row["author_person_id"]),
        "approver": _person_code(store, row["approver_person_id"]),
        "approved_on": row["approved_on"],
        "effective_on": row["effective_on"],
        "acknowledgements": int(acks["n"]) if acks else 0,
    }


def _view(store: Store, row: dict[str, Any], on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    versions = [
        _version_view(store, version)
        for version in store.all(
            "SELECT * FROM document_versions WHERE document_id = ?"
            " ORDER BY version_no",
            (row["id"],),
        )
    ]
    current = _current_version(store, int(row["id"]))
    required = _required_people(store, int(row["id"]), on)
    acknowledged: set[int] = set()
    if current is not None:
        acknowledged = {
            int(ack["person_id"])
            for ack in store.all(
                "SELECT person_id FROM document_acknowledgements"
                " WHERE version_id = ?",
                (current["id"],),
            )
        }
    outstanding = [p for p in required if int(p["id"]) not in acknowledged]
    review_due = None
    if current is not None and current["effective_on"]:
        review_due = _add_months(
            date.fromisoformat(str(current["effective_on"])),
            int(row["review_months"]),
        )
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "kind": row["kind"],
        "status": row["status"],
        "owner": _person_code(store, row["owner_person_id"]),
        "review_months": row["review_months"],
        "audience_roles": _audience(store, int(row["id"])),
        "versions": versions,
        "current_version": (
            int(current["version_no"]) if current is not None else None
        ),
        "review_due_on": review_due.isoformat() if review_due else None,
        "review_overdue": bool(
            review_due is not None and row["status"] == "active" and on > review_due
        ),
        "required_acknowledgements": len(required) if current else 0,
        "acknowledged": (
            sum(1 for p in required if int(p["id"]) in acknowledged) if current else 0
        ),
        "outstanding": [str(p["code"]) for p in outstanding] if current else [],
    }


def _active_person(store: Store, ref: str | int, what: str) -> dict[str, Any]:
    person = get_person(store, ref)
    if person["status"] != "active":
        raise ConflictError(
            f"{what} {person['code']} is {person['status']}, not active"
        )
    return person


def create_document(
    store: Store,
    actor: str,
    *,
    title: str,
    kind: str,
    owner_ref: str | int,
    audience_roles: list[str],
    review_months: int = 12,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="document title", max_len=200)
    if kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    require_int_range(review_months, what="review months", low=1, high=60)
    roles = sorted({role.strip() for role in audience_roles if role.strip()})
    if not roles:
        raise ValidationError("a controlled document needs an audience role")
    unknown = [role for role in roles if role not in ROLES]
    if unknown:
        raise ValidationError(
            f"unknown audience role(s): {', '.join(unknown)}"
            f" (choose from {', '.join(ROLES)})"
        )
    with store.write():
        owner = _active_person(store, owner_ref, "owner")
        clash = store.one(
            "SELECT code FROM controlled_documents"
            " WHERE LOWER(title) = LOWER(?) AND status = 'active'",
            (title,),
        )
        if clash is not None:
            raise ConflictError(
                f"an active document already carries that title: {clash['code']}"
            )
        code = next_code(store, "controlled_documents", "DOC")
        document_id = store.execute(
            "INSERT INTO controlled_documents (code, title, kind,"
            " owner_person_id, status, review_months, created_at)"
            " VALUES (?, ?, ?, ?, 'active', ?, ?)",
            (code, title, kind, owner["id"], review_months, now_iso()),
        )
        for role in roles:
            store.execute(
                "INSERT INTO document_audiences (document_id, role)" " VALUES (?, ?)",
                (document_id, role),
            )
        store.audit(
            actor,
            "document.create",
            "controlled_document",
            document_id,
            {"code": code, "kind": kind, "audience_roles": roles},
        )
        return _view(store, get_document(store, document_id))


def draft_version(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    summary: str,
    author_ref: str | int,
) -> dict[str, Any]:
    actor = require_actor(actor)
    summary = require_text(summary, what="version summary", max_len=500)
    with store.write():
        document = get_document(store, ref)
        if document["status"] != "active":
            raise ConflictError(
                f"document {document['code']} is withdrawn;" " it takes no new versions"
            )
        draft = store.one(
            "SELECT version_no FROM document_versions"
            " WHERE document_id = ? AND status = 'draft'",
            (document["id"],),
        )
        if draft is not None:
            raise ConflictError(
                f"version {draft['version_no']} is already in draft;"
                " approve it before drafting another"
            )
        author = _active_person(store, author_ref, "author")
        highest = store.one(
            "SELECT MAX(version_no) AS n FROM document_versions"
            " WHERE document_id = ?",
            (document["id"],),
        )
        version_no = int(highest["n"] or 0) + 1 if highest else 1
        version_id = store.execute(
            "INSERT INTO document_versions (document_id, version_no,"
            " summary, author_person_id, status, created_at)"
            " VALUES (?, ?, ?, ?, 'draft', ?)",
            (document["id"], version_no, summary, author["id"], now_iso()),
        )
        store.audit(
            actor,
            "document.draft",
            "controlled_document",
            int(document["id"]),
            {"code": document["code"], "version_no": version_no},
        )
        view = _view(store, get_document(store, int(document["id"])))
        view["draft_version_id"] = version_id
        return view


def approve_version(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    approver_ref: str | int,
    effective_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        document = get_document(store, ref)
        if document["status"] != "active":
            raise ConflictError(f"document {document['code']} is withdrawn")
        draft = store.one(
            "SELECT * FROM document_versions"
            " WHERE document_id = ? AND status = 'draft'",
            (document["id"],),
        )
        if draft is None:
            raise ConflictError(f"document {document['code']} has no draft to approve")
        approver = _active_person(store, approver_ref, "approver")
        if int(approver["id"]) == int(draft["author_person_id"]):
            raise ConflictError(
                "a version cannot be approved by its own author;"
                " somebody else must be satisfied"
            )
        current = _current_version(store, int(document["id"]))
        if (
            current is not None
            and current["effective_on"]
            and effective_on < date.fromisoformat(str(current["effective_on"]))
        ):
            raise ValidationError(
                "the new issue cannot take effect before the issue" " it replaces"
            )
        if effective_on < on - timedelta(days=30):
            raise ValidationError(
                "the effective date is more than 30 days before approval"
            )
        if current is not None:
            store.execute(
                "UPDATE document_versions SET status = 'superseded'" " WHERE id = ?",
                (current["id"],),
            )
        store.execute(
            "UPDATE document_versions SET status = 'current',"
            " approver_person_id = ?, approved_on = ?, effective_on = ?"
            " WHERE id = ?",
            (
                approver["id"],
                on.isoformat(),
                effective_on.isoformat(),
                draft["id"],
            ),
        )
        store.audit(
            actor,
            "document.approve",
            "controlled_document",
            int(document["id"]),
            {
                "code": document["code"],
                "version_no": draft["version_no"],
                "effective_on": effective_on.isoformat(),
            },
        )
        return _view(store, get_document(store, int(document["id"])), on)


def acknowledge(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    person_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        document = get_document(store, ref)
        if document["status"] != "active":
            raise ConflictError(f"document {document['code']} is withdrawn")
        current = _current_version(store, int(document["id"]))
        if current is None:
            raise ConflictError(
                f"document {document['code']} has no current version" " to acknowledge"
            )
        if current["effective_on"] and on < date.fromisoformat(
            str(current["effective_on"])
        ):
            raise ValidationError(
                "the current version is not in effect yet"
                f" (effective {current['effective_on']})"
            )
        person = _active_person(store, person_ref, "person")
        required_ids = {
            int(p["id"]) for p in _required_people(store, int(document["id"]), on)
        }
        if int(person["id"]) not in required_ids:
            raise ConflictError(
                f"{person['code']} holds no live competency in the"
                " audience roles for this document"
            )
        existing = store.one(
            "SELECT id FROM document_acknowledgements"
            " WHERE version_id = ? AND person_id = ?",
            (current["id"], person["id"]),
        )
        if existing is not None:
            raise ConflictError(
                f"{person['code']} has already acknowledged"
                f" version {current['version_no']}"
            )
        store.execute(
            "INSERT INTO document_acknowledgements (version_id,"
            " person_id, acknowledged_on, created_at) VALUES (?, ?, ?, ?)",
            (current["id"], person["id"], on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "document.acknowledge",
            "controlled_document",
            int(document["id"]),
            {"code": document["code"], "person": person["code"]},
        )
        return _view(store, get_document(store, int(document["id"])), on)


def withdraw_document(
    store: Store, actor: str, ref: str | int, *, note: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="withdrawal reason", max_len=300)
    with store.write():
        document = get_document(store, ref)
        if document["status"] == "withdrawn":
            raise ConflictError(f"document {document['code']} is already withdrawn")
        store.execute(
            "UPDATE controlled_documents SET status = 'withdrawn'" " WHERE id = ?",
            (document["id"],),
        )
        store.audit(
            actor,
            "document.withdraw",
            "controlled_document",
            int(document["id"]),
            {"code": document["code"], "note": note},
        )
        return _view(store, get_document(store, int(document["id"])))


def show(store: Store, ref: str | int, *, on: date | None = None) -> dict[str, Any]:
    return _view(store, get_document(store, ref), on)


def list_documents(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    if kind is not None and kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    sql = "SELECT * FROM controlled_documents WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY code"
    return [_view(store, row, on) for row in store.all(sql, tuple(params))]


def outstanding(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    entries: list[dict[str, Any]] = []
    for document in list_documents(store, status="active", on=on):
        if document["current_version"] is None:
            continue
        for code in document["outstanding"]:
            entries.append(
                {
                    "document": document["code"],
                    "title": document["title"],
                    "version_no": document["current_version"],
                    "person": code,
                }
            )
    people = sorted({str(entry["person"]) for entry in entries})
    return {
        "on": on.isoformat(),
        "outstanding": entries,
        "count": len(entries),
        "people": people,
        "people_count": len(people),
    }


def review_due(
    store: Store, *, on: date | None = None, within_days: int = 90
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=730)
    due: list[dict[str, Any]] = []
    unpublished: list[dict[str, Any]] = []
    for document in list_documents(store, status="active", on=on):
        if document["current_version"] is None:
            unpublished.append(
                {"document": document["code"], "title": document["title"]}
            )
            continue
        due_on = date.fromisoformat(str(document["review_due_on"]))
        if due_on <= on + timedelta(days=within_days):
            due.append(
                {
                    "document": document["code"],
                    "title": document["title"],
                    "owner": document["owner"],
                    "review_due_on": due_on.isoformat(),
                    "days_overdue": max(0, (on - due_on).days),
                }
            )
    due.sort(key=lambda entry: str(entry["review_due_on"]))
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "due": due,
        "due_count": len(due),
        "overdue_count": sum(1 for entry in due if entry["days_overdue"]),
        "unpublished": unpublished,
    }


def compliance_report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    documents = list_documents(store, status="active", on=on)
    required = sum(int(d["required_acknowledgements"]) for d in documents)
    acknowledged = sum(int(d["acknowledged"]) for d in documents)
    due = review_due(store, on=on)
    return {
        "on": on.isoformat(),
        "documents": len(documents),
        "published": sum(1 for d in documents if d["current_version"] is not None),
        "unpublished": [d["code"] for d in documents if d["current_version"] is None],
        "required_acknowledgements": required,
        "acknowledged": acknowledged,
        "outstanding": required - acknowledged,
        "compliance_percent": (
            round(100.0 * acknowledged / required, 1) if required else 100.0
        ),
        "reviews_overdue": due["overdue_count"],
        "by_kind": {
            kind: sum(1 for d in documents if d["kind"] == kind)
            for kind in KINDS
            if any(d["kind"] == kind for d in documents)
        },
        "documents_detail": [
            {
                "document": d["code"],
                "title": d["title"],
                "current_version": d["current_version"],
                "required": d["required_acknowledgements"],
                "acknowledged": d["acknowledged"],
                "outstanding": d["outstanding"],
                "review_due_on": d["review_due_on"],
                "review_overdue": d["review_overdue"],
            }
            for d in documents
        ],
    }
