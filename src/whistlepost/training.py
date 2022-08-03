"""Training and competency assessment: how the roster earns its papers.

A course either grants a role competency (initial training or a
refresher, valid a set number of months from the assessment) or is an
induction that grants nothing but a record.  Sessions are taught by
someone who holds the competency in date on the day -- a lapsed
instructor cannot sign off the next generation -- and enrolment
checks the person against the rest of the railway: active, holding
any prerequisite competency in date, not unavailable, not rostered
on a train or signed up for a duty shift across the session hours,
and not already competent so far ahead that the course gains them
nothing.  A full session waitlists in order; a withdrawal promotes
the longest-waiting person who is still eligible.

Assessment is scored, a pass is seventy, and passing writes the real
competency through the crew rules in the same transaction, so the
roster sees the new papers at once.  The due list names everyone
whose competency expires soon with no refresher booked -- the chase
list that keeps next season's roster legal.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import ROLES, get_person, grant_competency
from .errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_station
from .membership import add_months
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import (
    format_time,
    normalize_code,
    require_int_range,
    require_text,
)

COURSE_KINDS = ("competency", "refresher", "induction")
SESSION_STATUSES = ("scheduled", "completed", "cancelled")
ENROLMENT_STATUSES = (
    "enrolled",
    "waitlisted",
    "withdrawn",
    "passed",
    "failed",
    "no_show",
)
RESULTS = ("passed", "failed", "no_show")
PASS_SCORE = 70
DUE_WINDOW_DAYS = 90


def get_course(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "training_courses", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such training course: {ref!r}")
    return row


def get_session(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "training_sessions", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such training session: {ref!r}")
    return row


def _course_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "kind": row["kind"],
        "role": row["role"] or None,
        "prerequisite_role": row["prerequisite_role"] or None,
        "validity_months": row["validity_months"],
        "duration_minutes": row["duration_minutes"],
        "capacity": row["capacity"],
        "status": row["status"],
    }


def _competency_expiry(store: Store, person_id: int, role: str) -> str | None:
    row = store.one(
        "SELECT expires_on FROM competencies WHERE person_id = ? AND role = ?",
        (person_id, role),
    )
    return str(row["expires_on"]) if row else None


def add_course(
    store: Store,
    actor: str | None,
    *,
    code: str,
    title: str,
    kind: str,
    role: str = "",
    prerequisite_role: str = "",
    validity_months: int = 24,
    duration_minutes: int = 240,
    capacity: int = 12,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="course code")
    title = require_text(title, what="course title", max_len=160)
    if kind not in COURSE_KINDS:
        raise ValidationError(f"unknown course kind: {kind!r}")
    if kind == "induction" and role:
        raise ValidationError("an induction grants no role competency")
    if kind != "induction" and role not in ROLES:
        raise ValidationError(f"a {kind} course needs a role from {ROLES}")
    if prerequisite_role and prerequisite_role not in ROLES:
        raise ValidationError(f"unknown prerequisite role: {prerequisite_role!r}")
    if prerequisite_role and prerequisite_role == role:
        raise ValidationError("a course cannot require its own competency")
    require_int_range(validity_months, what="validity months", low=1, high=120)
    require_int_range(duration_minutes, what="duration minutes", low=30, high=960)
    require_int_range(capacity, what="capacity", low=1, high=100)
    with store.write():
        try:
            course_id = store.execute(
                "INSERT INTO training_courses (code, title, kind, role,"
                " prerequisite_role, validity_months, duration_minutes,"
                " capacity, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    title,
                    kind,
                    role,
                    prerequisite_role,
                    validity_months,
                    duration_minutes,
                    capacity,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(exc, f"course {code} already exists") from exc
        store.audit(
            actor, "training.course_add", "training_course", course_id, {"code": code}
        )
        return _course_view(get_course(store, course_id))


def retire_course(store: Store, actor: str | None, ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        course = get_course(store, ref)
        if course["status"] == "retired":
            raise ConflictError(f"course {course['code']} is already retired")
        upcoming = store.one(
            "SELECT COUNT(*) AS n FROM training_sessions WHERE course_id = ?"
            " AND status = 'scheduled'",
            (course["id"],),
        )
        if upcoming and int(upcoming["n"]):
            raise ConflictError(
                f"course {course['code']} has scheduled sessions; cancel them first"
            )
        store.execute(
            "UPDATE training_courses SET status = 'retired' WHERE id = ?",
            (course["id"],),
        )
        store.audit(
            actor, "training.course_retire", "training_course", int(course["id"]), {}
        )
        return _course_view(get_course(store, int(course["id"])))


def list_courses(store: Store) -> list[dict[str, Any]]:
    rows = store.all("SELECT * FROM training_courses ORDER BY code")
    return [_course_view(row) for row in rows]


def _enrolments(store: Store, session_id: int) -> list[dict[str, Any]]:
    rows = store.all(
        "SELECT e.*, p.code AS person_code, p.name AS person_name"
        " FROM training_enrolments e JOIN people p ON p.id = e.person_id"
        " WHERE e.session_id = ? ORDER BY e.id",
        (session_id,),
    )
    return [
        {
            "person": row["person_code"],
            "name": row["person_name"],
            "status": row["status"],
            "score": row["score"],
            "competency_expires_on": row["competency_expires_on"],
        }
        for row in rows
    ]


def _session_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    course = get_course(store, int(row["course_id"]))
    enrolments = _enrolments(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "course": course["code"],
        "course_title": course["title"],
        "kind": course["kind"],
        "role": course["role"] or None,
        "session_date": row["session_date"],
        "start": format_time(int(row["start_min"])),
        "end": format_time(int(row["end_min"])),
        "station": get_station(store, int(row["station_id"]))["code"],
        "instructor": get_person(store, int(row["instructor_person_id"]))["code"],
        "capacity": row["capacity"],
        "enrolled": sum(1 for e in enrolments if e["status"] == "enrolled"),
        "waitlisted": sum(1 for e in enrolments if e["status"] == "waitlisted"),
        "status": row["status"],
        "cancel_reason": row["cancel_reason"] or None,
        "enrolments": enrolments,
    }


def _overlap_problems(
    store: Store,
    person_id: int,
    on: date,
    start_min: int,
    end_min: int,
    *,
    ignore_session_id: int | None = None,
) -> list[str]:
    problems: list[str] = []
    away = store.one(
        "SELECT reason FROM unavailability WHERE person_id = ?"
        " AND from_date <= ? AND to_date >= ?",
        (person_id, on.isoformat(), on.isoformat()),
    )
    if away is not None:
        problems.append(f"unavailable on {on.isoformat()} ({away['reason'] or 'away'})")
    trains = store.all(
        "SELECT s.code, s.depart_min, s.arrive_min FROM roster_assignments r"
        " JOIN services s ON s.id = r.service_id"
        " WHERE r.person_id = ? AND r.status IN ('assigned', 'confirmed')"
        " AND s.service_date = ? AND s.status IN ('planned', 'confirmed')",
        (person_id, on.isoformat()),
    )
    for train in trains:
        if int(train["depart_min"]) < end_min and start_min < int(train["arrive_min"]):
            problems.append(f"rostered on train {train['code']} across the session")
    shifts = store.all(
        "SELECT d.code, d.start_min, d.end_min FROM shift_signups u"
        " JOIN duty_shifts d ON d.id = u.shift_id"
        " WHERE u.person_id = ? AND u.status = 'signed_up'"
        " AND d.shift_date = ? AND d.status = 'open'",
        (person_id, on.isoformat()),
    )
    for shift in shifts:
        if int(shift["start_min"]) < end_min and start_min < int(shift["end_min"]):
            problems.append(
                f"signed up for duty shift {shift['code']} across the session"
            )
    sessions = store.all(
        "SELECT s.id, s.code, s.start_min, s.end_min FROM training_enrolments e"
        " JOIN training_sessions s ON s.id = e.session_id"
        " WHERE e.person_id = ? AND e.status IN ('enrolled', 'waitlisted')"
        " AND s.session_date = ? AND s.status = 'scheduled'",
        (person_id, on.isoformat()),
    )
    for other in sessions:
        if ignore_session_id is not None and int(other["id"]) == ignore_session_id:
            continue
        if int(other["start_min"]) < end_min and start_min < int(other["end_min"]):
            problems.append(f"already in training session {other['code']} then")
    return problems


def schedule_session(
    store: Store,
    actor: str | None,
    *,
    course_ref: str | int,
    session_date: date,
    start_min: int,
    station_ref: str | int,
    instructor_ref: str | int,
    capacity: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(start_min, what="start minute", low=0, high=1439)
    if capacity is not None:
        require_int_range(capacity, what="capacity", low=1, high=100)
    with store.write():
        course = get_course(store, course_ref)
        if course["status"] != "active":
            raise ConflictError(f"course {course['code']} is retired")
        station = get_station(store, station_ref)
        instructor = get_person(store, instructor_ref)
        if instructor["status"] != "active":
            raise ConflictError(
                f"instructor {instructor['code']} is {instructor['status']}"
            )
        end_min = start_min + int(course["duration_minutes"])
        if end_min > 1440:
            raise ValidationError("the session would run past midnight")
        if course["role"]:
            expiry = _competency_expiry(store, int(instructor["id"]), course["role"])
            if expiry is None or expiry < session_date.isoformat():
                raise ConflictError(
                    f"instructor {instructor['code']} does not hold"
                    f" {course['role']} in date on {session_date.isoformat()}"
                )
        clashes = store.all(
            "SELECT code, start_min, end_min, station_id, instructor_person_id"
            " FROM training_sessions WHERE session_date = ?"
            " AND status = 'scheduled'",
            (session_date.isoformat(),),
        )
        for other in clashes:
            if int(other["start_min"]) < end_min and start_min < int(other["end_min"]):
                if int(other["instructor_person_id"]) == int(instructor["id"]):
                    raise ConflictError(
                        f"instructor {instructor['code']} already teaches"
                        f" {other['code']} then"
                    )
                if int(other["station_id"]) == int(station["id"]):
                    raise ConflictError(
                        f"{station['code']} already hosts {other['code']} then"
                    )
        code = next_code(store, "training_sessions", "TRN")
        session_id = store.execute(
            "INSERT INTO training_sessions (code, course_id, session_date,"
            " start_min, end_min, station_id, instructor_person_id,"
            " capacity, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                course["id"],
                session_date.isoformat(),
                start_min,
                end_min,
                station["id"],
                instructor["id"],
                capacity if capacity is not None else course["capacity"],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "training.session_schedule",
            "training_session",
            session_id,
            {"code": code},
        )
        return _session_view(store, get_session(store, session_id))


def _eligibility(
    store: Store,
    course: dict[str, Any],
    session: dict[str, Any],
    person: dict[str, Any],
) -> list[str]:
    problems: list[str] = []
    if person["status"] != "active":
        problems.append(f"{person['code']} is {person['status']}")
    if int(person["id"]) == int(session["instructor_person_id"]):
        problems.append("the instructor cannot enrol on their own session")
    session_date = date.fromisoformat(session["session_date"])
    if course["prerequisite_role"]:
        expiry = _competency_expiry(
            store, int(person["id"]), course["prerequisite_role"]
        )
        if expiry is None or expiry < session["session_date"]:
            problems.append(
                f"needs {course['prerequisite_role']} in date on"
                f" {session['session_date']}"
            )
    if course["role"]:
        expiry = _competency_expiry(store, int(person["id"]), course["role"])
        gains_until = add_months(session_date, int(course["validity_months"]))
        if course["kind"] == "refresher" and (
            expiry is None or expiry < session["session_date"]
        ):
            problems.append(
                f"a refresher needs {course['role']} still in date;"
                " book the full competency course"
            )
        elif expiry is not None and expiry >= gains_until.isoformat():
            problems.append(
                f"already holds {course['role']} until {expiry};"
                " this course gains nothing"
            )
    problems.extend(
        _overlap_problems(
            store,
            int(person["id"]),
            session_date,
            int(session["start_min"]),
            int(session["end_min"]),
            ignore_session_id=int(session["id"]),
        )
    )
    return problems


def enrol(
    store: Store,
    actor: str | None,
    session_ref: str | int,
    *,
    person_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        session = get_session(store, session_ref)
        if session["status"] != "scheduled":
            raise ConflictError(f"session {session['code']} is {session['status']}")
        if on > date.fromisoformat(session["session_date"]):
            raise ValidationError("enrolment closes on the session date")
        course = get_course(store, int(session["course_id"]))
        person = get_person(store, person_ref)
        existing = store.one(
            "SELECT status FROM training_enrolments"
            " WHERE session_id = ? AND person_id = ?",
            (session["id"], person["id"]),
        )
        if existing is not None and existing["status"] in ("enrolled", "waitlisted"):
            raise ConflictError(
                f"{person['code']} is already {existing['status']} on {session['code']}"
            )
        problems = _eligibility(store, course, session, person)
        if problems:
            raise ConflictError("; ".join(problems))
        taken = store.one(
            "SELECT COUNT(*) AS n FROM training_enrolments"
            " WHERE session_id = ? AND status = 'enrolled'",
            (session["id"],),
        )
        status = (
            "enrolled"
            if taken is not None and int(taken["n"]) < int(session["capacity"])
            else "waitlisted"
        )
        if existing is not None:
            store.execute(
                "UPDATE training_enrolments SET status = ?, enrolled_on = ?,"
                " score = NULL, competency_expires_on = NULL"
                " WHERE session_id = ? AND person_id = ?",
                (status, on.isoformat(), session["id"], person["id"]),
            )
        else:
            store.execute(
                "INSERT INTO training_enrolments (session_id, person_id,"
                " status, enrolled_on) VALUES (?, ?, ?, ?)",
                (session["id"], person["id"], status, on.isoformat()),
            )
        store.audit(
            actor,
            "training.enrol",
            "training_session",
            int(session["id"]),
            {"person": person["code"], "status": status},
        )
        return _session_view(store, get_session(store, int(session["id"])))


def withdraw(
    store: Store, actor: str | None, session_ref: str | int, *, person_ref: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        session = get_session(store, session_ref)
        person = get_person(store, person_ref)
        row = store.one(
            "SELECT status FROM training_enrolments"
            " WHERE session_id = ? AND person_id = ?",
            (session["id"], person["id"]),
        )
        if row is None or row["status"] not in ("enrolled", "waitlisted"):
            raise ConflictError(
                f"{person['code']} is not enrolled on {session['code']}"
            )
        was_enrolled = row["status"] == "enrolled"
        store.execute(
            "UPDATE training_enrolments SET status = 'withdrawn'"
            " WHERE session_id = ? AND person_id = ?",
            (session["id"], person["id"]),
        )
        promoted: str | None = None
        if was_enrolled and session["status"] == "scheduled":
            course = get_course(store, int(session["course_id"]))
            waiting = store.all(
                "SELECT e.person_id FROM training_enrolments e"
                " WHERE e.session_id = ? AND e.status = 'waitlisted'"
                " ORDER BY e.id",
                (session["id"],),
            )
            for candidate in waiting:
                hopeful = get_person(store, int(candidate["person_id"]))
                if not _eligibility(store, course, session, hopeful):
                    store.execute(
                        "UPDATE training_enrolments SET status = 'enrolled'"
                        " WHERE session_id = ? AND person_id = ?",
                        (session["id"], hopeful["id"]),
                    )
                    promoted = str(hopeful["code"])
                    break
        store.audit(
            actor,
            "training.withdraw",
            "training_session",
            int(session["id"]),
            {"person": person["code"], "promoted": promoted},
        )
        view = _session_view(store, get_session(store, int(session["id"])))
        view["promoted"] = promoted
        return view


def assess(
    store: Store,
    actor: str | None,
    session_ref: str | int,
    *,
    person_ref: str | int,
    result: str,
    score: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if result not in RESULTS:
        raise ValidationError(f"unknown result: {result!r}")
    if score is not None:
        require_int_range(score, what="score", low=0, high=100)
    with store.write():
        session = get_session(store, session_ref)
        if session["status"] != "scheduled":
            raise ConflictError(f"session {session['code']} is {session['status']}")
        if on < date.fromisoformat(session["session_date"]):
            raise ValidationError("assessment happens on or after the session date")
        course = get_course(store, int(session["course_id"]))
        person = get_person(store, person_ref)
        row = store.one(
            "SELECT status FROM training_enrolments"
            " WHERE session_id = ? AND person_id = ?",
            (session["id"], person["id"]),
        )
        if row is None or row["status"] != "enrolled":
            raise ConflictError(
                f"{person['code']} is not enrolled on {session['code']}"
            )
        if course["role"]:
            if result == "no_show" and score is not None:
                raise ValidationError("a no-show has no score")
            if result != "no_show" and score is None:
                raise ValidationError("a scored assessment needs a score")
            if result == "passed" and score is not None and score < PASS_SCORE:
                raise ValidationError(
                    f"a pass is {PASS_SCORE} or more; {score} is a fail"
                )
            if result == "failed" and score is not None and score >= PASS_SCORE:
                raise ValidationError(f"{score} reaches the {PASS_SCORE} pass mark")
        expires: str | None = None
        if result == "passed" and course["role"]:
            session_date = date.fromisoformat(session["session_date"])
            expires_date = add_months(session_date, int(course["validity_months"]))
            grant_competency(
                store,
                actor,
                int(person["id"]),
                role=course["role"],
                assessed_on=session_date,
                expires_on=expires_date,
            )
            expires = expires_date.isoformat()
        store.execute(
            "UPDATE training_enrolments SET status = ?, score = ?,"
            " competency_expires_on = ? WHERE session_id = ? AND person_id = ?",
            (result, score, expires, session["id"], person["id"]),
        )
        store.audit(
            actor,
            "training.assess",
            "training_session",
            int(session["id"]),
            {"person": person["code"], "result": result, "score": score},
        )
        return _session_view(store, get_session(store, int(session["id"])))


def complete_session(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        session = get_session(store, ref)
        if session["status"] != "scheduled":
            raise ConflictError(f"session {session['code']} is {session['status']}")
        if on < date.fromisoformat(session["session_date"]):
            raise ValidationError("a session completes on or after its date")
        pending = store.one(
            "SELECT COUNT(*) AS n FROM training_enrolments"
            " WHERE session_id = ? AND status = 'enrolled'",
            (session["id"],),
        )
        if pending is not None and int(pending["n"]):
            raise ConflictError(
                f"{pending['n']} enrolment(s) on {session['code']} are"
                " still unassessed"
            )
        store.execute(
            "UPDATE training_enrolments SET status = 'withdrawn'"
            " WHERE session_id = ? AND status = 'waitlisted'",
            (session["id"],),
        )
        store.execute(
            "UPDATE training_sessions SET status = 'completed' WHERE id = ?",
            (session["id"],),
        )
        store.audit(
            actor,
            "training.session_complete",
            "training_session",
            int(session["id"]),
            {},
        )
        return _session_view(store, get_session(store, int(session["id"])))


def cancel_session(
    store: Store, actor: str | None, ref: str | int, *, reason: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    with store.write():
        session = get_session(store, ref)
        if session["status"] != "scheduled":
            raise ConflictError(f"session {session['code']} is {session['status']}")
        assessed = store.one(
            "SELECT COUNT(*) AS n FROM training_enrolments WHERE session_id = ?"
            " AND status IN ('passed', 'failed', 'no_show')",
            (session["id"],),
        )
        if assessed is not None and int(assessed["n"]):
            raise ConflictError("assessed enrolments stand; complete the session")
        store.execute(
            "UPDATE training_enrolments SET status = 'withdrawn'"
            " WHERE session_id = ? AND status IN ('enrolled', 'waitlisted')",
            (session["id"],),
        )
        store.execute(
            "UPDATE training_sessions SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, session["id"]),
        )
        store.audit(
            actor,
            "training.session_cancel",
            "training_session",
            int(session["id"]),
            {"reason": reason},
        )
        return _session_view(store, get_session(store, int(session["id"])))


def list_sessions(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in SESSION_STATUSES:
        raise ValidationError(f"unknown session status: {status!r}")
    if status:
        rows = store.all(
            "SELECT * FROM training_sessions WHERE status = ?"
            " ORDER BY session_date, start_min, id",
            (status,),
        )
    else:
        rows = store.all(
            "SELECT * FROM training_sessions" " ORDER BY session_date, start_min, id"
        )
    return [_session_view(store, row) for row in rows]


def show_session(store: Store, ref: str | int) -> dict[str, Any]:
    return _session_view(store, get_session(store, ref))


def training_due(
    store: Store, *, on: date, within_days: int = DUE_WINDOW_DAYS
) -> dict[str, Any]:
    require_int_range(within_days, what="within days", low=1, high=730)
    horizon = on + timedelta(days=within_days)
    rows = store.all(
        "SELECT c.role, c.expires_on, p.code, p.name FROM competencies c"
        " JOIN people p ON p.id = c.person_id"
        " WHERE p.status = 'active' AND c.expires_on <= ?"
        " ORDER BY c.expires_on, p.code",
        (horizon.isoformat(),),
    )
    due: list[dict[str, Any]] = []
    for row in rows:
        booked = store.one(
            "SELECT s.code FROM training_enrolments e"
            " JOIN training_sessions s ON s.id = e.session_id"
            " JOIN training_courses t ON t.id = s.course_id"
            " JOIN people p ON p.id = e.person_id"
            " WHERE p.code = ? AND t.role = ?"
            " AND e.status IN ('enrolled', 'waitlisted')"
            " AND s.status = 'scheduled' AND s.session_date >= ?"
            " ORDER BY s.session_date LIMIT 1",
            (row["code"], row["role"], on.isoformat()),
        )
        due.append(
            {
                "person": row["code"],
                "name": row["name"],
                "role": row["role"],
                "expires_on": row["expires_on"],
                "expired": row["expires_on"] < on.isoformat(),
                "booked_session": booked["code"] if booked else None,
            }
        )
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "due": due,
        "unbooked": sum(1 for entry in due if entry["booked_session"] is None),
    }


def training_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    sessions = store.all(
        "SELECT * FROM training_sessions WHERE session_date BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    enrolments = store.all(
        "SELECT e.* FROM training_enrolments e"
        " JOIN training_sessions s ON s.id = e.session_id"
        " WHERE s.session_date BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )

    def count(rows: list[dict[str, Any]], status: str) -> int:
        return sum(1 for row in rows if row["status"] == status)

    passed = count(enrolments, "passed")
    failed = count(enrolments, "failed")
    scores = [int(row["score"]) for row in enrolments if row["score"] is not None]
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "sessions": len(sessions),
        "completed_sessions": count(sessions, "completed"),
        "cancelled_sessions": count(sessions, "cancelled"),
        "enrolments": len(enrolments),
        "passed": passed,
        "failed": failed,
        "no_shows": count(enrolments, "no_show"),
        "waitlisted": count(enrolments, "waitlisted"),
        "pass_rate": (
            round(passed / (passed + failed), 3) if passed + failed else None
        ),
        "average_score": round(sum(scores) / len(scores), 1) if scores else None,
        "competencies_granted": sum(
            1 for row in enrolments if row["competency_expires_on"] is not None
        ),
    }
