"""Safeguarding: disclosure checks, cleared roles and concerns.

A heritage railway runs on trust: Santa in the grotto coach, the
education volunteer with a school party, the host who helps a
vulnerable visitor board.  Each of those roles needs the right
level of criminal-record disclosure check, the right barred-list
check, and current safeguarding training -- and "we think Dave
had a check once" is not a system.

This module is that system.  A check is recorded against a person
with its level (basic, standard, enhanced, enhanced with barred
lists), which barred lists were searched, its certificate number
and its expiry; recording a newer check supersedes the old one,
so a person has exactly one live check and no ambiguity about
which certificate covers them.  Roles declare what they require:
the minimum check level, the barred list that must have been
searched, and the training level.  Assigning a person to a role
is refused -- with every reason listed -- unless their live check
and training satisfy the role on the day the assignment starts.
A check can be revoked (the update service flags new information);
revocation does not rewrite history, but the due list then names
every live assignment it leaves uncovered.

Concerns are the other half.  Anyone can raise one, against a
person or about a situation; high and critical concerns cannot
simply be closed in-house -- they must be referred to the
statutory body first, and closure always records the outcome.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ConflictError, ValidationError
from .mutations import check_transition, require_actor
from .store import Store, next_code, now_iso
from .store import get_record as _get
from .values import require_choice, require_int_range, require_text

Ref = str | int

CHECK_KINDS = ("basic", "standard", "enhanced", "enhanced_barred")
CHECK_RANK = {kind: rank + 1 for rank, kind in enumerate(CHECK_KINDS)}
BARRED_LISTS = ("none", "children", "adults", "both")
CHECK_STATUSES = ("active", "superseded", "revoked")
DEFAULT_CHECK_YEARS = 3
TRAINING_YEARS = 3

# role -> (minimum check kind, barred list required, training level)
ROLE_REQUIREMENTS: dict[str, tuple[str, str, int]] = {
    "santa": ("enhanced_barred", "children", 1),
    "education_lead": ("enhanced_barred", "children", 2),
    "youth_supervisor": ("enhanced_barred", "children", 2),
    "vulnerable_adults_host": ("enhanced_barred", "adults", 2),
    "designated_lead": ("enhanced_barred", "both", 3),
    "station_host": ("standard", "none", 1),
    "trustee": ("standard", "none", 1),
    "shop_assistant": ("basic", "none", 1),
}
ASSIGNMENT_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("ended",),
    "ended": (),
}
CONCERN_CATEGORIES = ("conduct", "disclosure", "boundary", "neglect", "other")
CONCERN_SEVERITIES = ("low", "medium", "high", "critical")
CONCERN_STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("referred", "closed"),
    "referred": ("closed",),
    "closed": (),
}
REFERRAL_BODIES = ("local_authority", "police", "charity_commission", "other")


def get_check(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "safeguarding_checks", ref, "safeguarding check")


def get_assignment(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "safeguarding_assignments", ref, "role assignment")


def get_concern(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "safeguarding_concerns", ref, "safeguarding concern")


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)


def _live_check(store: Store, person_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM safeguarding_checks WHERE person_id = ?"
        " AND status = 'active' ORDER BY issued_on DESC, id DESC LIMIT 1",
        (person_id,),
    )


def _latest_training(store: Store, person_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM safeguarding_training WHERE person_id = ?"
        " ORDER BY level DESC, completed_on DESC, id DESC LIMIT 1",
        (person_id,),
    )


def _barred_covers(checked: str, required: str) -> bool:
    if required == "none":
        return True
    return checked == "both" or checked == required


def clearance_reasons(store: Store, person_id: int, role: str, on: date) -> list[str]:
    """Every reason ``person`` is not cleared for ``role`` on ``on``."""
    if role not in ROLE_REQUIREMENTS:
        raise ValidationError(
            f"role must be one of {', '.join(sorted(ROLE_REQUIREMENTS))}"
        )
    min_kind, barred, training_level = ROLE_REQUIREMENTS[role]
    reasons: list[str] = []
    check = _live_check(store, person_id)
    if check is None:
        reasons.append("no live disclosure check on record")
    else:
        if CHECK_RANK[str(check["kind"])] < CHECK_RANK[min_kind]:
            reasons.append(
                f"check is {check['kind']}; {role} needs {min_kind} or above"
            )
        if not _barred_covers(str(check["barred_lists"]), barred):
            reasons.append(
                f"{barred} barred list was not searched"
                f" (checked: {check['barred_lists']})"
            )
        if str(check["expires_on"]) < on.isoformat():
            reasons.append(f"check expired on {check['expires_on']}")
        if str(check["issued_on"]) > on.isoformat():
            reasons.append(f"check is not issued until {check['issued_on']}")
    training = _latest_training(store, person_id)
    if training is None:
        reasons.append(f"no safeguarding training; {role} needs level {training_level}")
    else:
        if int(training["level"]) < training_level:
            reasons.append(
                f"training is level {training['level']};"
                f" {role} needs level {training_level}"
            )
        if str(training["expires_on"]) < on.isoformat():
            reasons.append(f"training expired on {training['expires_on']}")
    return reasons


def _check_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    person = get_person(store, int(row["person_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "person": person["code"],
        "person_name": person["name"],
        "kind": row["kind"],
        "barred_lists": row["barred_lists"],
        "certificate_no": row["certificate_no"],
        "issued_on": row["issued_on"],
        "expires_on": row["expires_on"],
        "status": row["status"],
        "update_service": bool(row["update_service"]),
        "revoked_reason": row["revoked_reason"] or None,
        "notes": row["notes"] or None,
    }


def record_check(
    store: Store,
    actor: str | None,
    person_ref: Ref,
    *,
    kind: str,
    certificate_no: str,
    issued_on: date,
    barred_lists: str = "none",
    expires_on: date | None = None,
    update_service: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, CHECK_KINDS, "check kind")
    require_choice(barred_lists, BARRED_LISTS, "barred lists")
    certificate_no = require_text(certificate_no, what="certificate number", max_len=40)
    if kind == "enhanced_barred" and barred_lists == "none":
        raise ValidationError(
            "an enhanced_barred check searched a barred list; say which"
        )
    if kind in ("basic", "standard") and barred_lists != "none":
        raise ValidationError(f"a {kind} check does not search barred lists")
    expires = expires_on or _add_years(issued_on, DEFAULT_CHECK_YEARS)
    if expires <= issued_on:
        raise ValidationError("the check expires before it is issued")
    with store.write():
        person = get_person(store, person_ref)
        clash = store.one(
            "SELECT code FROM safeguarding_checks WHERE certificate_no = ?",
            (certificate_no,),
        )
        if clash is not None:
            raise ConflictError(
                f"certificate {certificate_no} is already recorded"
                f" as {clash['code']}"
            )
        previous = _live_check(store, int(person["id"]))
        if previous is not None and issued_on.isoformat() < str(previous["issued_on"]):
            raise ConflictError(
                f"{person['code']} already has a newer check"
                f" ({previous['code']}, issued {previous['issued_on']})"
            )
        if previous is not None:
            store.execute(
                "UPDATE safeguarding_checks SET status = 'superseded'" " WHERE id = ?",
                (previous["id"],),
            )
        code = next_code(store, "safeguarding_checks", "SGC")
        check_id = store.execute(
            "INSERT INTO safeguarding_checks (code, person_id, kind,"
            " barred_lists, certificate_no, issued_on, expires_on,"
            " update_service, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                person["id"],
                kind,
                barred_lists,
                certificate_no,
                issued_on.isoformat(),
                expires.isoformat(),
                1 if update_service else 0,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "safeguarding.check_record",
            "safeguarding_check",
            check_id,
            {"code": code, "person": person["code"], "kind": kind},
        )
        view = _check_view(store, get_check(store, check_id))
        view["superseded"] = previous["code"] if previous else None
        return view


def revoke_check(
    store: Store, actor: str | None, ref: Ref, *, reason: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="revocation reason")
    with store.write():
        row = get_check(store, ref)
        if row["status"] != "active":
            raise ConflictError(
                f"check {row['code']} is {row['status']}; only the live"
                " check is revoked"
            )
        store.execute(
            "UPDATE safeguarding_checks SET status = 'revoked',"
            " revoked_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "safeguarding.check_revoke",
            "safeguarding_check",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        view = _check_view(store, get_check(store, int(row["id"])))
        view["uncovered_assignments"] = [
            a["code"]
            for a in store.all(
                "SELECT code FROM safeguarding_assignments"
                " WHERE person_id = ? AND status = 'active' ORDER BY id",
                (row["person_id"],),
            )
        ]
        return view


def list_checks(
    store: Store,
    *,
    person_ref: Ref | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, CHECK_STATUSES, "status")
    rows = store.all("SELECT * FROM safeguarding_checks ORDER BY issued_on, id")
    if person_ref is not None:
        person = get_person(store, person_ref)
        rows = [r for r in rows if r["person_id"] == person["id"]]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_check_view(store, r) for r in rows]


def record_training(
    store: Store,
    actor: str | None,
    person_ref: Ref,
    *,
    level: int,
    completed_on: date,
    provider: str = "",
    expires_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(level, what="training level", low=1, high=3)
    expires = expires_on or _add_years(completed_on, TRAINING_YEARS)
    if expires <= completed_on:
        raise ValidationError("the training expires before it was completed")
    with store.write():
        person = get_person(store, person_ref)
        training_id = store.execute(
            "INSERT INTO safeguarding_training (person_id, level,"
            " completed_on, expires_on, provider, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                person["id"],
                level,
                completed_on.isoformat(),
                expires.isoformat(),
                provider.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "safeguarding.training_record",
            "safeguarding_training",
            training_id,
            {"person": person["code"], "level": level},
        )
        return {
            "id": training_id,
            "person": person["code"],
            "level": level,
            "completed_on": completed_on.isoformat(),
            "expires_on": expires.isoformat(),
            "provider": provider.strip() or None,
        }


def check_clearance(
    store: Store, person_ref: Ref, role: str, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    person = get_person(store, person_ref)
    reasons = clearance_reasons(store, int(person["id"]), role, on)
    min_kind, barred, training_level = ROLE_REQUIREMENTS[role]
    return {
        "person": person["code"],
        "person_name": person["name"],
        "role": role,
        "on": on.isoformat(),
        "required": {
            "check_kind": min_kind,
            "barred_list": barred,
            "training_level": training_level,
        },
        "cleared": not reasons,
        "reasons": reasons,
    }


def _assignment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    person = get_person(store, int(row["person_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "person": person["code"],
        "person_name": person["name"],
        "role": row["role"],
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "status": row["status"],
        "end_reason": row["end_reason"] or None,
        "notes": row["notes"] or None,
    }


def assign_role(
    store: Store,
    actor: str | None,
    person_ref: Ref,
    *,
    role: str,
    starts_on: date,
    ends_on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if role not in ROLE_REQUIREMENTS:
        raise ValidationError(
            f"role must be one of {', '.join(sorted(ROLE_REQUIREMENTS))}"
        )
    if ends_on is not None and ends_on < starts_on:
        raise ValidationError("the assignment ends before it starts")
    with store.write():
        person = get_person(store, person_ref)
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']};"
                " safeguarded roles go to active people"
            )
        reasons = clearance_reasons(store, int(person["id"]), role, starts_on)
        if reasons:
            raise ConflictError(
                f"{person['code']} is not cleared for {role}:" " " + "; ".join(reasons)
            )
        clash = store.one(
            "SELECT code FROM safeguarding_assignments"
            " WHERE person_id = ? AND role = ? AND status = 'active'"
            " AND starts_on <= ?"
            " AND (ends_on IS NULL OR ends_on >= ?)",
            (
                person["id"],
                role,
                (ends_on or date(9999, 12, 31)).isoformat(),
                starts_on.isoformat(),
            ),
        )
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already holds {role} under {clash['code']}"
            )
        code = next_code(store, "safeguarding_assignments", "SGA")
        assignment_id = store.execute(
            "INSERT INTO safeguarding_assignments (code, person_id, role,"
            " starts_on, ends_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                person["id"],
                role,
                starts_on.isoformat(),
                ends_on.isoformat() if ends_on else None,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "safeguarding.assign",
            "safeguarding_assignment",
            assignment_id,
            {"code": code, "person": person["code"], "role": role},
        )
        return _assignment_view(store, get_assignment(store, assignment_id))


def end_assignment(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="end reason")
    on = on or date.today()
    with store.write():
        row = get_assignment(store, ref)
        check_transition(
            "role assignment", str(row["status"]), "ended", ASSIGNMENT_STATUSES
        )
        if on.isoformat() < str(row["starts_on"]):
            raise ConflictError(
                f"assignment {row['code']} starts on {row['starts_on']};"
                " it cannot end before then"
            )
        store.execute(
            "UPDATE safeguarding_assignments SET status = 'ended',"
            " ends_on = ?, end_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "safeguarding.assignment_end",
            "safeguarding_assignment",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _assignment_view(store, get_assignment(store, int(row["id"])))


def list_assignments(
    store: Store,
    *,
    role: str | None = None,
    person_ref: Ref | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if role is not None and role not in ROLE_REQUIREMENTS:
        raise ValidationError(
            f"role must be one of {', '.join(sorted(ROLE_REQUIREMENTS))}"
        )
    if status is not None:
        require_choice(status, tuple(ASSIGNMENT_STATUSES), "status")
    rows = store.all("SELECT * FROM safeguarding_assignments ORDER BY starts_on, id")
    if person_ref is not None:
        person = get_person(store, person_ref)
        rows = [r for r in rows if r["person_id"] == person["id"]]
    if role is not None:
        rows = [r for r in rows if r["role"] == role]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_assignment_view(store, r) for r in rows]


def _concern_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    subject = (
        get_person(store, int(row["subject_person_id"]))
        if row["subject_person_id"] is not None
        else None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "subject": subject["code"] if subject else None,
        "subject_name": subject["name"] if subject else None,
        "category": row["category"],
        "severity": row["severity"],
        "status": row["status"],
        "reported_on": row["reported_on"],
        "reporter": row["reporter"],
        "summary": row["summary"],
        "referred_to": row["referred_to"] or None,
        "referred_on": row["referred_on"],
        "closed_on": row["closed_on"],
        "outcome": row["outcome"] or None,
    }


def raise_concern(
    store: Store,
    actor: str | None,
    *,
    reporter: str,
    category: str,
    severity: str,
    summary: str,
    subject_ref: Ref | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reporter = require_text(reporter, what="reporter", max_len=80)
    require_choice(category, CONCERN_CATEGORIES, "category")
    require_choice(severity, CONCERN_SEVERITIES, "severity")
    summary = require_text(summary, what="concern summary", max_len=500)
    on = on or date.today()
    with store.write():
        subject = get_person(store, subject_ref) if subject_ref else None
        code = next_code(store, "safeguarding_concerns", "SGN")
        concern_id = store.execute(
            "INSERT INTO safeguarding_concerns (code, subject_person_id,"
            " category, severity, reported_on, reporter, summary,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                subject["id"] if subject else None,
                category,
                severity,
                on.isoformat(),
                reporter,
                summary,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "safeguarding.concern_raise",
            "safeguarding_concern",
            concern_id,
            {"code": code, "severity": severity, "category": category},
        )
        return _concern_view(store, get_concern(store, concern_id))


def refer_concern(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    referred_to: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(referred_to, REFERRAL_BODIES, "referred to")
    on = on or date.today()
    with store.write():
        row = get_concern(store, ref)
        check_transition(
            "safeguarding concern", str(row["status"]), "referred", CONCERN_STATUSES
        )
        if on.isoformat() < str(row["reported_on"]):
            raise ConflictError(
                f"concern {row['code']} was reported on {row['reported_on']}"
            )
        store.execute(
            "UPDATE safeguarding_concerns SET status = 'referred',"
            " referred_to = ?, referred_on = ? WHERE id = ?",
            (referred_to, on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "safeguarding.concern_refer",
            "safeguarding_concern",
            int(row["id"]),
            {"code": row["code"], "referred_to": referred_to},
        )
        return _concern_view(store, get_concern(store, int(row["id"])))


def close_concern(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    outcome: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    outcome = require_text(outcome, what="concern outcome", max_len=500)
    on = on or date.today()
    with store.write():
        row = get_concern(store, ref)
        check_transition(
            "safeguarding concern", str(row["status"]), "closed", CONCERN_STATUSES
        )
        if row["severity"] in ("high", "critical") and row["status"] == "open":
            raise ConflictError(
                f"a {row['severity']} concern is referred to the statutory"
                " body before it is closed; it is never closed in-house"
            )
        if on.isoformat() < str(row["reported_on"]):
            raise ConflictError(
                f"concern {row['code']} was reported on {row['reported_on']}"
            )
        store.execute(
            "UPDATE safeguarding_concerns SET status = 'closed',"
            " closed_on = ?, outcome = ? WHERE id = ?",
            (on.isoformat(), outcome, row["id"]),
        )
        store.audit(
            actor,
            "safeguarding.concern_close",
            "safeguarding_concern",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _concern_view(store, get_concern(store, int(row["id"])))


def list_concerns(
    store: Store,
    *,
    status: str | None = None,
    severity: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(CONCERN_STATUSES), "status")
    if severity is not None:
        require_choice(severity, CONCERN_SEVERITIES, "severity")
    rows = store.all("SELECT * FROM safeguarding_concerns ORDER BY reported_on, id")
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    if severity is not None:
        rows = [r for r in rows if r["severity"] == severity]
    return [_concern_view(store, r) for r in rows]


def safeguarding_due(
    store: Store, *, on: date | None = None, within_days: int = 90
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=730)
    horizon = (on + timedelta(days=within_days)).isoformat()
    expiring = [
        _check_view(store, r)
        for r in store.all(
            "SELECT * FROM safeguarding_checks WHERE status = 'active'"
            " AND expires_on BETWEEN ? AND ? ORDER BY expires_on, id",
            (on.isoformat(), horizon),
        )
    ]
    expired = [
        _check_view(store, r)
        for r in store.all(
            "SELECT * FROM safeguarding_checks WHERE status = 'active'"
            " AND expires_on < ? ORDER BY expires_on, id",
            (on.isoformat(),),
        )
    ]
    uncovered = []
    for row in store.all(
        "SELECT * FROM safeguarding_assignments WHERE status = 'active'"
        " AND starts_on <= ? AND (ends_on IS NULL OR ends_on >= ?)"
        " ORDER BY id",
        (on.isoformat(), on.isoformat()),
    ):
        reasons = clearance_reasons(store, int(row["person_id"]), str(row["role"]), on)
        if reasons:
            view = _assignment_view(store, row)
            view["reasons"] = reasons
            uncovered.append(view)
    open_concerns = []
    for row in store.all(
        "SELECT * FROM safeguarding_concerns WHERE status != 'closed'"
        " ORDER BY reported_on, id"
    ):
        view = _concern_view(store, row)
        view["age_days"] = (on - date.fromisoformat(str(row["reported_on"]))).days
        open_concerns.append(view)
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "checks_expiring": expiring,
        "checks_expired": expired,
        "uncovered_assignments": uncovered,
        "open_concerns": open_concerns,
    }


def safeguarding_report(
    store: Store, *, from_date: date, to_date: date
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    checks = list_checks(store, status="active")
    by_kind: dict[str, int] = {}
    for check in checks:
        by_kind[str(check["kind"])] = by_kind.get(str(check["kind"]), 0) + 1
    assignments = list_assignments(store, status="active")
    by_role: dict[str, int] = {}
    for assignment in assignments:
        by_role[str(assignment["role"])] = by_role.get(str(assignment["role"]), 0) + 1
    concerns = [
        _concern_view(store, r)
        for r in store.all(
            "SELECT * FROM safeguarding_concerns"
            " WHERE reported_on BETWEEN ? AND ? ORDER BY reported_on, id",
            (from_date.isoformat(), to_date.isoformat()),
        )
    ]
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "live_checks": len(checks),
        "checks_by_kind": by_kind,
        "active_assignments": len(assignments),
        "assignments_by_role": by_role,
        "concerns_raised": len(concerns),
        "concerns_referred": sum(1 for c in concerns if c["referred_to"] is not None),
        "concerns_open": sum(1 for c in concerns if c["status"] != "closed"),
        "concern_list": concerns,
    }
