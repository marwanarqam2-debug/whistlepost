"""Crew medicals: the eyesight, hearing and fitness behind the roster.

Competency says a driver knows the road; a medical says they can
see the signals on it.  Safety-critical roles -- driver, fireman,
guard, signalman, shunter -- need a medical in date, and the
latest examination is the one that counts: a failed periodic
grounds a volunteer however many passes sit behind it, until a
return-to-work examination clears them again.

An examination ends fit, fit with named restrictions (glasses to
be worn, no lone working, no night turns), or unfit with the
reason on the record.  Restrictions travel with the status check,
so the roster check for a service names not only who is out of
date but who is working under a restriction the turn must honour.
Validity is counted in months from the examination; expiry is
derived, never stored.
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
from .trains import get_service
from .values import require_int_range, require_text

EXAM_KINDS = ("initial", "periodic", "return_to_work")
RESULTS = ("fit", "fit_with_restrictions", "unfit")
RESTRICTIONS = (
    "glasses",
    "hearing_aid",
    "no_lone_working",
    "no_night_work",
    "no_footplate",
    "light_duties",
)
# Roles that may not be worked without a medical in date.
MEDICAL_ROLES = ("driver", "fireman", "guard", "signalman", "shunter")
DEFAULT_VALID_MONTHS = {"initial": 36, "periodic": 36, "return_to_work": 12}


def get_exam(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "medical_exams", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such medical exam: {ref!r}")
    return row


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year = day.year + month // 12
    month = month % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def valid_until(row: dict[str, Any]) -> date:
    examined = date.fromisoformat(str(row["examined_on"]))
    return _add_months(examined, int(row["valid_months"])) - timedelta(days=1)


def _restrictions(store: Store, exam_id: int) -> list[str]:
    rows = store.all(
        "SELECT restriction FROM medical_restrictions WHERE exam_id = ?"
        " ORDER BY restriction",
        (exam_id,),
    )
    return [str(r["restriction"]) for r in rows]


def _exam_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    person = get_person(store, int(row["person_id"]))
    until = valid_until(row)
    return {
        "id": row["id"],
        "code": row["code"],
        "person": person["code"],
        "person_name": person["name"],
        "kind": row["kind"],
        "examiner": row["examiner"],
        "examined_on": row["examined_on"],
        "valid_months": row["valid_months"],
        "valid_until": until.isoformat(),
        "result": row["result"],
        "restrictions": _restrictions(store, int(row["id"])),
        "reason": row["reason"] or None,
        "in_date": row["result"] != "unfit"
        and str(row["examined_on"]) <= on.isoformat() <= until.isoformat(),
        "days_left": (until - on).days,
    }


def latest_exam(
    store: Store, person_id: int, on: date | None = None
) -> dict[str, Any] | None:
    """The most recent examination on or before ``on`` (default: all)."""
    if on is None:
        return store.one(
            "SELECT * FROM medical_exams WHERE person_id = ?"
            " ORDER BY examined_on DESC, id DESC LIMIT 1",
            (person_id,),
        )
    return store.one(
        "SELECT * FROM medical_exams WHERE person_id = ?"
        " AND examined_on <= ? ORDER BY examined_on DESC, id DESC LIMIT 1",
        (person_id, on.isoformat()),
    )


def record_exam(
    store: Store,
    actor: str | None,
    *,
    person_ref: str | int,
    kind: str,
    examiner: str,
    examined_on: date,
    result: str,
    valid_months: int | None = None,
    restrictions: list[str] | None = None,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in EXAM_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(EXAM_KINDS)}")
    if result not in RESULTS:
        raise ValidationError(f"result must be one of {', '.join(RESULTS)}")
    examiner = require_text(examiner, what="examiner", max_len=120)
    restrictions = sorted(set(restrictions or []))
    for restriction in restrictions:
        if restriction not in RESTRICTIONS:
            raise ValidationError(
                f"restriction must be one of {', '.join(RESTRICTIONS)}:"
                f" {restriction!r}"
            )
    if result == "fit_with_restrictions" and not restrictions:
        raise ValidationError(
            "fit with restrictions names the restrictions, or it is just fit"
        )
    if result == "fit" and restrictions:
        raise ValidationError("a plain fit carries no restrictions")
    if result == "unfit":
        reason = require_text(reason, what="unfit reason")
        if restrictions:
            raise ValidationError("an unfit result carries a reason, not restrictions")
    months = valid_months if valid_months is not None else DEFAULT_VALID_MONTHS[kind]
    require_int_range(months, what="valid months", low=1, high=120)
    with store.write():
        person = get_person(store, person_ref)
        if person["status"] == "left":
            raise ConflictError(
                f"{person['code']} has left; their medical book is closed"
            )
        previous = latest_exam(store, int(person["id"]))
        if kind == "return_to_work" and (
            previous is None or previous["result"] != "unfit"
        ):
            raise ConflictError(
                "a return-to-work exam follows an unfit result;"
                f" {person['code']} has none on the book"
            )
        if kind == "initial" and previous is not None:
            raise ConflictError(
                f"{person['code']} already has medical {previous['code']};"
                " this is a periodic, not an initial"
            )
        code = next_code(store, "medical_exams", "MED")
        exam_id = store.execute(
            "INSERT INTO medical_exams (code, person_id, kind,"
            " examiner, examined_on, valid_months, result, reason,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                person["id"],
                kind,
                examiner,
                examined_on.isoformat(),
                months,
                result,
                reason.strip(),
                now_iso(),
            ),
        )
        for restriction in restrictions:
            store.execute(
                "INSERT INTO medical_restrictions (exam_id, restriction)"
                " VALUES (?, ?)",
                (exam_id, restriction),
            )
        store.audit(
            actor,
            "medical.record",
            "medical_exam",
            exam_id,
            {"code": code, "person": person["code"], "result": result},
        )
        return _exam_view(store, get_exam(store, exam_id), examined_on)


def medical_status(
    store: Store,
    person_ref: str | int,
    *,
    on: date | None = None,
    role: str | None = None,
) -> dict[str, Any]:
    """May this person work (in this role) on this date, and why not?"""
    on = on or date.today()
    if role is not None and role not in ROLES:
        raise ValidationError(f"role must be one of {', '.join(ROLES)}")
    person = get_person(store, person_ref)
    exam = latest_exam(store, int(person["id"]), on)
    reasons: list[str] = []
    restrictions: list[str] = []
    if role is not None and role not in MEDICAL_ROLES:
        return {
            "person": person["code"],
            "role": role,
            "on": on.isoformat(),
            "medical_required": False,
            "fit": True,
            "restrictions": [],
            "exam": exam["code"] if exam is not None else None,
            "valid_until": (
                valid_until(exam).isoformat() if exam is not None else None
            ),
            "reasons": [],
        }
    if person["status"] != "active":
        reasons.append(f"{person['code']} is {person['status']}, not active")
    if exam is None:
        reasons.append(f"{person['code']} has no medical on the book")
    elif exam["result"] == "unfit":
        reasons.append(
            f"{person['code']} was found unfit on {exam['examined_on']}"
            f" ({exam['reason']}); a return-to-work exam must clear them"
        )
    elif valid_until(exam) < on:
        reasons.append(f"{person['code']}'s medical expired {valid_until(exam)}")
    else:
        restrictions = _restrictions(store, int(exam["id"]))
        if role == "driver" and "no_footplate" in restrictions:
            reasons.append(f"{person['code']} is restricted from the footplate")
    return {
        "person": person["code"],
        "role": role,
        "on": on.isoformat(),
        "medical_required": True,
        "fit": not reasons,
        "restrictions": restrictions,
        "exam": exam["code"] if exam is not None else None,
        "valid_until": valid_until(exam).isoformat() if exam is not None else None,
        "reasons": reasons,
    }


def service_medical_check(
    store: Store, service_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Every rostered turn on a service, checked against the medical book."""
    service = get_service(store, service_ref, on=on)
    service_date = date.fromisoformat(str(service["service_date"]))
    rows = store.all(
        "SELECT * FROM roster_assignments WHERE service_id = ?"
        " AND status IN ('assigned', 'confirmed') ORDER BY role, person_id",
        (service["id"],),
    )
    checks: list[dict[str, Any]] = []
    problems: list[str] = []
    for row in rows:
        status = medical_status(
            store, int(row["person_id"]), on=service_date, role=str(row["role"])
        )
        checks.append(status)
        problems.extend(status["reasons"])
        for restriction in status["restrictions"]:
            problems.append(
                f"{status['person']} ({row['role']}) works under"
                f" restriction: {restriction.replace('_', ' ')}"
            )
    return {
        "service": service["code"],
        "service_date": service["service_date"],
        "crew_checked": len(checks),
        "fit": all(c["fit"] for c in checks),
        "checks": checks,
        "problems": problems,
    }


def list_exams(
    store: Store,
    *,
    person_ref: str | int | None = None,
    result: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if result is not None and result not in RESULTS:
        raise ValidationError(f"result must be one of {', '.join(RESULTS)}")
    on = on or date.today()
    rows = store.all("SELECT * FROM medical_exams ORDER BY examined_on DESC, id DESC")
    if person_ref is not None:
        person = get_person(store, person_ref)
        rows = [r for r in rows if int(r["person_id"]) == int(person["id"])]
    if result is not None:
        rows = [r for r in rows if r["result"] == result]
    return [_exam_view(store, r, on) for r in rows]


def medicals_due(
    store: Store, *, on: date | None = None, within_days: int = 90
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=730)
    horizon = on + timedelta(days=within_days)
    expiring: list[dict[str, Any]] = []
    unfit: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    people = store.all("SELECT * FROM people WHERE status = 'active' ORDER BY code")
    for person in people:
        roles = [
            str(r["role"])
            for r in store.all(
                "SELECT role FROM competencies WHERE person_id = ?"
                " AND expires_on >= ?",
                (person["id"], on.isoformat()),
            )
            if str(r["role"]) in MEDICAL_ROLES
        ]
        exam = latest_exam(store, int(person["id"]), on)
        if exam is not None and exam["result"] == "unfit":
            unfit.append(_exam_view(store, exam, on))
            continue
        if not roles:
            continue
        if exam is None:
            missing.append(
                {"person": person["code"], "name": person["name"], "roles": roles}
            )
        elif valid_until(exam) <= horizon:
            view = _exam_view(store, exam, on)
            view["roles"] = roles
            expiring.append(view)
    expiring.sort(key=lambda v: str(v["valid_until"]))
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "expiring": expiring,
        "unfit": unfit,
        "missing_medical": missing,
    }


def medicals_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM medical_exams WHERE examined_on BETWEEN ? AND ?" " ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_result = {result: 0 for result in RESULTS}
    by_restriction: dict[str, int] = {}
    for row in rows:
        by_result[str(row["result"])] += 1
        for restriction in _restrictions(store, int(row["id"])):
            by_restriction[restriction] = by_restriction.get(restriction, 0) + 1
    due = medicals_due(store, on=to_date, within_days=0)
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "exams": len(rows),
        "fit": by_result["fit"],
        "fit_with_restrictions": by_result["fit_with_restrictions"],
        "unfit": by_result["unfit"],
        "restrictions": [
            {"restriction": name, "exams": count}
            for name, count in sorted(by_restriction.items())
        ],
        "currently_unfit": len(due["unfit"]),
        "missing_medical": len(due["missing_medical"]),
    }
