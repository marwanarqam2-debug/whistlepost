"""Volunteer retention: who is drifting away, and who has stayed.

Recruitment fills the crew book; this module watches what happens
afterwards.  Activity is derived, never declared: a completed duty
shift and a rostered turn on a completed service are the two kinds
of turn the railway already records, so last-activity, quiet
periods and lifetime minutes come from those books in one batched
pass over every person (no per-person query loop).  A volunteer
with no turn inside the quiet threshold -- or none ever, long after
joining -- is the coordinator's chase list, and cohort retention
answers the board's question honestly: of the people who joined in
a given year, how many are still on the book?

Two things are recorded here rather than derived.  Long-service
awards are presented once per milestone and only once the
anniversary has actually passed, so the due list is anniversaries
reached minus awards already on the book.  Check-ins are the
intervention record -- a conversation, a return plan, a mentor
pairing, an exit interview -- each with an outcome and an optional
follow-up date, so an at-risk volunteer who was spoken to and a
follow-up that slipped are both visible instead of folklore.
"""

from __future__ import annotations

from datetime import date, timedelta
from statistics import median
from typing import Any

from .crew import get_person
from .errors import ConflictError, ValidationError
from .lookups import child_rows, person_code, rows_by_id
from .mutations import require_actor
from .store import Store, get_record, next_code, now_iso
from .values import add_months, require_choice, require_int_range, require_text

MILESTONES = (1, 5, 10, 15, 20, 25, 30, 40, 50)
CHECKIN_KINDS = ("check_in", "return_plan", "mentor", "exit_interview")
OUTCOMES = (
    "continuing",
    "reduced_hours",
    "returning",
    "undecided",
    "leaving",
    "left",
)
DEFAULT_QUIET_DAYS = 90
# A new joiner gets a settling-in grace before "never active" counts
# against them; the funnel's trial turn should land inside it.
NEW_JOINER_GRACE_DAYS = 60


def get_award(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "retention_awards", ref, "retention award")


def get_checkin(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "retention_checkins", ref, "retention check-in")


def _anniversary(joined: date, years: int) -> date:
    """The date ``years`` of service completes (29 Feb clamps)."""
    return add_months(joined, years * 12)


def _completed_years(joined: date, on: date) -> int:
    years = on.year - joined.year
    if years > 0 and _anniversary(joined, years) > on:
        years -= 1
    return max(0, years)


def _activity(store: Store, on: date) -> dict[int, dict[str, Any]]:
    """Turns per person from the shift and roster books, batched.

    Two aggregate queries cover everybody: completed duty shifts,
    and roster assignments (not withdrawn) on completed services.
    Future commitments are counted the same way, so a quiet
    volunteer who is booked in next week is not chased today.
    """
    activity: dict[int, dict[str, Any]] = {}

    def slot(person_id: int) -> dict[str, Any]:
        return activity.setdefault(
            person_id,
            {
                "duty_turns": 0,
                "duty_minutes": 0,
                "train_turns": 0,
                "train_minutes": 0,
                "no_shows": 0,
                "last_on": None,
                "recent_minutes": 0,
                "upcoming": 0,
            },
        )

    recent_from = (on - timedelta(days=365)).isoformat()
    for row in store.all(
        "SELECT su.person_id AS person_id, su.status AS status,"
        " ds.shift_date AS on_date,"
        " ds.end_min - ds.start_min AS minutes"
        " FROM shift_signups su"
        " JOIN duty_shifts ds ON ds.id = su.shift_id"
        " WHERE su.status IN ('completed', 'no_show', 'signed_up')"
    ):
        entry = slot(int(row["person_id"]))
        if row["status"] == "no_show":
            entry["no_shows"] += 1
        elif row["status"] == "signed_up":
            if str(row["on_date"]) >= on.isoformat():
                entry["upcoming"] += 1
        else:
            entry["duty_turns"] += 1
            entry["duty_minutes"] += int(row["minutes"])
            if str(row["on_date"]) >= recent_from:
                entry["recent_minutes"] += int(row["minutes"])
            if entry["last_on"] is None or str(row["on_date"]) > entry["last_on"]:
                entry["last_on"] = str(row["on_date"])
    for row in store.all(
        "SELECT ra.person_id AS person_id, s.service_date AS on_date,"
        " s.arrive_min - s.depart_min AS minutes, s.status AS status"
        " FROM roster_assignments ra"
        " JOIN services s ON s.id = ra.service_id"
        " WHERE ra.status IN ('assigned', 'confirmed')"
        " AND s.status IN ('completed', 'planned', 'confirmed')"
    ):
        entry = slot(int(row["person_id"]))
        if row["status"] == "completed":
            entry["train_turns"] += 1
            entry["train_minutes"] += int(row["minutes"])
            if str(row["on_date"]) >= recent_from:
                entry["recent_minutes"] += int(row["minutes"])
            if entry["last_on"] is None or str(row["on_date"]) > entry["last_on"]:
                entry["last_on"] = str(row["on_date"])
        elif str(row["on_date"]) >= on.isoformat():
            entry["upcoming"] += 1
    return activity


def _awards_by_person(store: Store) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in store.all("SELECT * FROM retention_awards ORDER BY milestone_years, id"):
        grouped.setdefault(int(row["person_id"]), []).append(row)
    return grouped


def _person_view(
    row: dict[str, Any],
    activity: dict[str, Any] | None,
    awards: list[dict[str, Any]],
    *,
    on: date,
    quiet_days: int,
) -> dict[str, Any]:
    joined = date.fromisoformat(str(row["joined_on"]))
    entry = activity or {
        "duty_turns": 0,
        "duty_minutes": 0,
        "train_turns": 0,
        "train_minutes": 0,
        "no_shows": 0,
        "last_on": None,
        "recent_minutes": 0,
        "upcoming": 0,
    }
    last_on = entry["last_on"]
    days_since = (
        (on - date.fromisoformat(str(last_on))).days if last_on is not None else None
    )
    tenure_days = (on - joined).days
    years = _completed_years(joined, on)
    awarded = sorted(int(a["milestone_years"]) for a in awards)
    due = [m for m in MILESTONES if m <= years and m not in awarded]
    next_milestone = next((m for m in MILESTONES if m > years), None)
    turns = int(entry["duty_turns"]) + int(entry["train_turns"])
    if row["status"] == "left":
        standing = "left"
    elif row["status"] == "suspended":
        standing = "suspended"
    elif turns == 0:
        standing = (
            "never_active" if tenure_days > NEW_JOINER_GRACE_DAYS else "settling_in"
        )
    elif (
        days_since is not None
        and days_since > quiet_days
        and int(entry["upcoming"]) == 0
    ):
        standing = "quiet"
    else:
        standing = "active"
    booked = turns + int(entry["no_shows"])
    return {
        "person": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "status": row["status"],
        "joined_on": row["joined_on"],
        "tenure_days": tenure_days,
        "years_of_service": years,
        "standing": standing,
        "duty_turns": entry["duty_turns"],
        "train_turns": entry["train_turns"],
        "turns": turns,
        "minutes": int(entry["duty_minutes"]) + int(entry["train_minutes"]),
        "recent_minutes": entry["recent_minutes"],
        "no_shows": entry["no_shows"],
        "no_show_rate": (
            round(100.0 * int(entry["no_shows"]) / booked, 1) if booked else None
        ),
        "last_activity_on": last_on,
        "days_since_activity": days_since,
        "upcoming_turns": entry["upcoming"],
        "awards": awarded,
        "milestones_due": due,
        "next_milestone": (
            {
                "years": next_milestone,
                "on": _anniversary(joined, next_milestone).isoformat(),
            }
            if next_milestone is not None
            else None
        ),
    }


def _views(store: Store, *, on: date, quiet_days: int) -> list[dict[str, Any]]:
    people = store.all("SELECT * FROM people ORDER BY joined_on, id")
    activity = _activity(store, on)
    awards = _awards_by_person(store)
    return [
        _person_view(
            row,
            activity.get(int(row["id"])),
            awards.get(int(row["id"]), []),
            on=on,
            quiet_days=quiet_days,
        )
        for row in people
    ]


def person_retention(
    store: Store,
    ref: str | int,
    *,
    on: date | None = None,
    quiet_days: int = DEFAULT_QUIET_DAYS,
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(quiet_days, what="quiet days", low=7, high=730)
    person = get_person(store, ref)
    view = _person_view(
        person,
        _activity(store, on).get(int(person["id"])),
        child_rows(
            store, "retention_awards", "person_id", int(person["id"]), "milestone_years"
        ),
        on=on,
        quiet_days=quiet_days,
    )
    checkins = child_rows(
        store, "retention_checkins", "person_id", int(person["id"]), "on_date, id"
    )
    mentors = rows_by_id(
        store,
        "people",
        [int(c["mentor_id"]) for c in checkins if c["mentor_id"] is not None],
    )
    view["checkins"] = [
        _checkin_view(store, row, mentors=mentors, on=on) for row in checkins
    ]
    return view


def at_risk(
    store: Store,
    *,
    on: date | None = None,
    quiet_days: int = DEFAULT_QUIET_DAYS,
) -> dict[str, Any]:
    """Active volunteers gone quiet or never started, worst first."""
    on = on or date.today()
    require_int_range(quiet_days, what="quiet days", low=7, high=730)
    views = _views(store, on=on, quiet_days=quiet_days)
    risky = [v for v in views if v["standing"] in ("quiet", "never_active")]
    risky.sort(
        key=lambda v: (
            -(v["days_since_activity"] or v["tenure_days"]),
            str(v["person"]),
        )
    )
    return {
        "on": on.isoformat(),
        "quiet_days": quiet_days,
        "at_risk": risky,
        "count": len(risky),
    }


def milestones_due(
    store: Store, *, on: date | None = None, within_days: int = 0
) -> dict[str, Any]:
    """Anniversaries reached but not yet presented, plus near ones."""
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=366)
    views = _views(store, on=on, quiet_days=DEFAULT_QUIET_DAYS)
    due = []
    upcoming = []
    for view in views:
        if view["status"] == "left":
            continue
        for years in view["milestones_due"]:
            due.append(
                {
                    "person": view["person"],
                    "name": view["name"],
                    "milestone_years": years,
                    "reached_on": _anniversary(
                        date.fromisoformat(str(view["joined_on"])), years
                    ).isoformat(),
                }
            )
        nxt = view["next_milestone"]
        if nxt is not None and within_days:
            reached = date.fromisoformat(str(nxt["on"]))
            if on < reached <= on + timedelta(days=within_days):
                upcoming.append(
                    {
                        "person": view["person"],
                        "name": view["name"],
                        "milestone_years": nxt["years"],
                        "reached_on": nxt["on"],
                    }
                )
    due.sort(key=lambda d: (str(d["reached_on"]), str(d["person"])))
    upcoming.sort(key=lambda d: (str(d["reached_on"]), str(d["person"])))
    return {
        "on": on.isoformat(),
        "due": due,
        "count": len(due),
        "upcoming": upcoming,
    }


def record_award(
    store: Store,
    actor: str | None,
    *,
    person_ref: str | int,
    milestone_years: int,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Present a long-service award for an anniversary already passed."""
    actor = require_actor(actor)
    on = on or date.today()
    if milestone_years not in MILESTONES:
        raise ValidationError(
            f"milestone must be one of {', '.join(str(m) for m in MILESTONES)}"
            f" years: {milestone_years}"
        )
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    with store.write():
        person = get_person(store, person_ref)
        if person["status"] == "left":
            raise ConflictError(
                f"{person['code']} has left the book; long-service awards"
                " are presented to people still on it"
            )
        joined = date.fromisoformat(str(person["joined_on"]))
        reached = _anniversary(joined, milestone_years)
        if on < reached:
            raise ConflictError(
                f"{person['code']} reaches {milestone_years} years on"
                f" {reached.isoformat()}, after {on.isoformat()};"
                " an award cannot precede its anniversary"
            )
        existing = store.one(
            "SELECT code FROM retention_awards"
            " WHERE person_id = ? AND milestone_years = ?",
            (person["id"], milestone_years),
        )
        if existing is not None:
            raise ConflictError(
                f"{person['code']} already holds the {milestone_years}-year"
                f" award ({existing['code']})"
            )
        code = next_code(store, "retention_awards", "RETA")
        award_id = store.execute(
            "INSERT INTO retention_awards (code, person_id,"
            " milestone_years, awarded_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (code, person["id"], milestone_years, on.isoformat(), notes, now_iso()),
        )
        store.audit(
            actor,
            "retention.award",
            "retention_award",
            award_id,
            {"code": code, "person": person["code"], "years": milestone_years},
        )
        return _award_view(store, get_award(store, award_id))


def _award_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "person": person_code(store, row["person_id"]),
        "milestone_years": row["milestone_years"],
        "awarded_on": row["awarded_on"],
        "notes": row["notes"],
    }


def list_awards(
    store: Store, *, person_ref: str | int | None = None
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM retention_awards WHERE 1 = 1"
    params: list[Any] = []
    if person_ref is not None:
        sql += " AND person_id = ?"
        params.append(get_person(store, person_ref)["id"])
    sql += " ORDER BY awarded_on, id"
    return [_award_view(store, row) for row in store.all(sql, tuple(params))]


def record_checkin(
    store: Store,
    actor: str | None,
    *,
    person_ref: str | int,
    kind: str,
    outcome: str,
    on: date | None = None,
    mentor_ref: str | int | None = None,
    follow_up_on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record one retention conversation and what it decided."""
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(kind, CHECKIN_KINDS, "check-in kind")
    require_choice(outcome, OUTCOMES, "outcome")
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    if follow_up_on is not None and follow_up_on < on:
        raise ValidationError(
            f"follow-up {follow_up_on.isoformat()} is before the"
            f" check-in {on.isoformat()}"
        )
    if kind == "return_plan" and follow_up_on is None:
        raise ValidationError(
            "a return plan needs a follow-up date to check it happened"
        )
    if kind == "mentor" and mentor_ref is None:
        raise ValidationError("a mentor pairing must name the mentor")
    if kind != "mentor" and mentor_ref is not None:
        raise ValidationError("only a mentor pairing names a mentor")
    with store.write():
        person = get_person(store, person_ref)
        if on.isoformat() < str(person["joined_on"]):
            raise ValidationError(
                f"check-in dated {on.isoformat()} before {person['code']}"
                f" joined on {person['joined_on']}"
            )
        if kind in ("check_in", "return_plan", "mentor") and (
            person["status"] == "left"
        ):
            raise ConflictError(
                f"{person['code']} has left; record an exit interview"
                " instead of a retention check-in"
            )
        if (
            kind == "exit_interview"
            and person["status"] != "left"
            and (outcome not in ("leaving", "left"))
        ):
            raise ConflictError(
                f"an exit interview for {person['code']}, still on the"
                " book, needs a leaving or left outcome"
            )
        mentor_id: int | None = None
        if mentor_ref is not None:
            mentor = get_person(store, mentor_ref)
            if int(mentor["id"]) == int(person["id"]):
                raise ValidationError("a volunteer cannot mentor themselves")
            if mentor["status"] != "active":
                raise ConflictError(
                    f"mentor {mentor['code']} is {mentor['status']};"
                    " pairings need somebody active"
                )
            mentor_id = int(mentor["id"])
        code = next_code(store, "retention_checkins", "RETC")
        checkin_id = store.execute(
            "INSERT INTO retention_checkins (code, person_id, kind,"
            " outcome, on_date, mentor_id, follow_up_on, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                person["id"],
                kind,
                outcome,
                on.isoformat(),
                mentor_id,
                follow_up_on.isoformat() if follow_up_on else None,
                notes,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            f"retention.{kind}",
            "retention_checkin",
            checkin_id,
            {"code": code, "person": person["code"], "outcome": outcome},
        )
        return _checkin_view(store, get_checkin(store, checkin_id), on=on)


def _checkin_view(
    store: Store,
    row: dict[str, Any],
    *,
    mentors: dict[int, dict[str, Any]] | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    on = on or date.today()
    if mentors is not None and row["mentor_id"] is not None:
        mentor_row = mentors.get(int(row["mentor_id"]))
        mentor = str(mentor_row["code"]) if mentor_row else None
    else:
        mentor = person_code(store, row["mentor_id"])
    follow_up = row["follow_up_on"]
    return {
        "id": row["id"],
        "code": row["code"],
        "person": person_code(store, row["person_id"]),
        "kind": row["kind"],
        "outcome": row["outcome"],
        "on": row["on_date"],
        "mentor": mentor,
        "follow_up_on": follow_up,
        "follow_up_overdue": bool(
            follow_up is not None and str(follow_up) < on.isoformat()
        ),
        "notes": row["notes"],
    }


def list_checkins(
    store: Store,
    *,
    person_ref: str | int | None = None,
    kind: str | None = None,
    overdue_on: date | None = None,
) -> list[dict[str, Any]]:
    if kind is not None:
        require_choice(kind, CHECKIN_KINDS, "check-in kind")
    sql = "SELECT * FROM retention_checkins WHERE 1 = 1"
    params: list[Any] = []
    if person_ref is not None:
        sql += " AND person_id = ?"
        params.append(get_person(store, person_ref)["id"])
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if overdue_on is not None:
        sql += " AND follow_up_on IS NOT NULL AND follow_up_on < ?"
        params.append(overdue_on.isoformat())
    sql += " ORDER BY on_date, id"
    rows = store.all(sql, tuple(params))
    mentors = rows_by_id(
        store, "people", [int(r["mentor_id"]) for r in rows if r["mentor_id"]]
    )
    return [_checkin_view(store, row, mentors=mentors, on=overdue_on) for row in rows]


def retention_report(
    store: Store,
    *,
    on: date | None = None,
    quiet_days: int = DEFAULT_QUIET_DAYS,
) -> dict[str, Any]:
    """Cohorts, standings, tenure and the lists that need action."""
    on = on or date.today()
    require_int_range(quiet_days, what="quiet days", low=7, high=730)
    views = _views(store, on=on, quiet_days=quiet_days)
    cohorts: dict[int, dict[str, Any]] = {}
    for view in views:
        year = int(str(view["joined_on"])[:4])
        cohort = cohorts.setdefault(
            year, {"joined_year": year, "joined": 0, "still_on_book": 0, "left": 0}
        )
        cohort["joined"] += 1
        if view["status"] == "left":
            cohort["left"] += 1
        else:
            cohort["still_on_book"] += 1
    cohort_rows = []
    for year in sorted(cohorts):
        cohort = cohorts[year]
        cohort["retention_rate"] = round(
            100.0 * int(cohort["still_on_book"]) / int(cohort["joined"]), 1
        )
        cohort_rows.append(cohort)
    standings: dict[str, int] = {}
    for view in views:
        standings[str(view["standing"])] = standings.get(str(view["standing"]), 0) + 1
    active_tenure = [int(v["tenure_days"]) for v in views if v["status"] != "left"]
    overdue = list_checkins(store, overdue_on=on)
    due = milestones_due(store, on=on)
    risky = at_risk(store, on=on, quiet_days=quiet_days)
    return {
        "on": on.isoformat(),
        "quiet_days": quiet_days,
        "people": len(views),
        "volunteers": sum(1 for v in views if v["kind"] == "volunteer"),
        "staff": sum(1 for v in views if v["kind"] == "staff"),
        "standings": standings,
        "cohorts": cohort_rows,
        "median_tenure_days": (float(median(active_tenure)) if active_tenure else None),
        "total_minutes": sum(int(v["minutes"]) for v in views),
        "recent_minutes": sum(int(v["recent_minutes"]) for v in views),
        "at_risk": risky["at_risk"],
        "milestones_due": due["due"],
        "overdue_follow_ups": overdue,
    }
