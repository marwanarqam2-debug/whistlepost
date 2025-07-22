"""Boiler washouts and boiler-water treatment: the full job sheet.

The shed book (``steamings``) already counts the washout cycle --
``MAX_STEAMING_DAYS`` steaming days or ``MAX_CALENDAR_DAYS`` calendar
days since the last washout, whichever bites first -- and refuses to
light a locomotive past either limit.  This module is the work that
resets that cycle: a planned job that drains the boiler cold, takes
the plugs out, washes, inspects, refills, steam-tests and returns
the engine to service.  Steaming days are counted from the
``steamings`` table itself (non-cancelled days after the baseline),
never from a parallel counter that could drift from the shed book.
The baseline is the latest of the shed book's ``boiler_washouts``
row and the last returned washout job; returning a job writes the
``boiler_washouts`` row, so ``steamings.washout_state`` and this
module can never disagree about when the boiler was last washed.

The lifecycle is planned -> drained -> plugs_removed -> washed ->
inspected -> refilled -> steam_tested -> returned_to_service, with
cancellation only while planned: once a boiler is drained the job
finishes, it is not stood down.  One live job per locomotive -- a
boiler in pieces is unavailable, and nobody plans a second washout
around it.  Stages are timestamped to the minute with the person
who did them, and the physics is enforced: plugs stay in for a
cooling period after draining (and after a same-day disposal),
washing takes a minimum soak, raising steam after a refill takes
hours not minutes, and a steam test that finds leaks or cannot
reach pressure is recorded as a failed attempt that leaves the job
refilled, not waved through.  Inspection is signed by a fitter.

Findings are recorded while the boiler is open (washed or
inspected): scale thickness, tube and stay leaks, fusible plug and
mudhole door condition.  Severity has floors the recorder cannot
talk down -- thick scale, a leaking tube or stay, or a fusible
plug in poor order is at least major, very thick scale is
critical.  A critical finding raises a safety defect in
``maintenance`` at once (which stops the engine), blocks refilling
until resolved, and cannot be resolved on paper while its defect
is still open; an unresolved major blocks the return to service.
Returning also needs a fresh boiler-water test taken after the
refill that is not out of spec, a boiler certificate and exam in
date on the day, and the locomotive back to operational status.

Water tests here are the boiler's own samples -- total dissolved
solids, pH and hardness, with the treatment chemical dosed --
which is a different sample from the water-column feed water in
``water`` and carries tighter bands.  The verdict is derived,
worst measure wins.  Consecutive out-of-spec tests since the last
washout shorten the next interval: each one beyond the first cuts
seven days off both limits (floors apply), because a boiler being
fed bad water scales faster than the standard cycle assumes; an
in-spec or warning test breaks the streak.

Costs are arithmetic, not estimates: labour minutes at an hourly
rate, chemicals by weight, water by volume, each rounded half-up
to whole cents exactly once, plus plain other amounts.  Moments
are naive local datetimes stored as ISO text to the minute, money
is integer cents, pH and scale thickness are integer tenths.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from . import identifiers
from .crew import get_person, require_competency
from .errors import ConflictError, FitnessError, ValidationError
from .maintenance import get_defect, report_defect
from .mutations import check_transition, require_actor
from .steamings import MAX_CALENDAR_DAYS, MAX_STEAMING_DAYS, WARN_STEAMING_DAYS
from .stock import get_locomotive, locomotive_fitness, open_blocking_defects
from .store import Store, get_record, next_code, now_iso, parse_stored_date
from .values import format_money, require_choice, require_int_range, require_text

JOB_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("drained", "cancelled"),
    "drained": ("plugs_removed",),
    "plugs_removed": ("washed",),
    "washed": ("inspected",),
    "inspected": ("refilled",),
    "refilled": ("steam_tested",),
    "steam_tested": ("returned_to_service",),
    "returned_to_service": (),
    "cancelled": (),
}
JOB_LIVE = (
    "planned",
    "drained",
    "plugs_removed",
    "washed",
    "inspected",
    "refilled",
    "steam_tested",
)
FINDING_KINDS = (
    "scale",
    "tube_leak",
    "stay_leak",
    "fusible_plug",
    "mudhole_door",
    "other",
)
SEVERITIES = ("minor", "major", "critical")
_SEVERITY_RANK = {"minor": 0, "major": 1, "critical": 2}
# Severity floors a finding cannot be talked below, whatever the
# recorder claims; scale adds its own floor from the thickness.
FINDING_SEVERITY_FLOORS = {
    "tube_leak": "major",
    "stay_leak": "major",
    "fusible_plug": "major",
}
SCALE_MAJOR_TENTHS_MM = 30  # 3.0mm of scale is at least major
SCALE_CRITICAL_TENTHS_MM = 60  # 6.0mm is critical
SAMPLE_POINTS = ("boiler", "feed", "tender")
VERDICTS = ("in_spec", "warning", "out_of_spec")
# Boiler-water bands, worst measure wins.  TDS and hardness are
# (in-spec at or below, warning at or below); pH is a window in
# tenths.  These are the boiler's own limits, far tighter than the
# feed-water column limits in ``water``.
TDS_LIMITS_PPM = (3000, 3500)
HARDNESS_LIMITS_MG_L = (50, 100)
PH_IN_SPEC_TENTHS = (100, 115)
PH_WARNING_TENTHS = (95, 120)
COST_KINDS = ("labour", "chemicals", "water", "other")
# Interval shortening: each consecutive out-of-spec test beyond the
# first cuts this many days off both limits, down to the floors.
SHORTENING_DAYS = 7
MIN_STEAMING_LIMIT = 7
MIN_CALENDAR_LIMIT = 14
WARN_CALENDAR_DAYS = 7
# Stage physics, in minutes.
MIN_COOLING_MINUTES = 240  # drained (or disposed) before plugs out
MIN_WASH_MINUTES = 120  # plugs out before the wash is done
MIN_RAISE_STEAM_MINUTES = 180  # refilled before steam test
MIN_STEAM_TEST_MINUTES = 30  # steam test before return
MIN_STEAM_TEST_PRESSURE_PSI = 120
PAPERWORK_WARN_DAYS = 30  # certificate/exam expiry warning horizon
STALE_JOB_DAYS = 7  # drained this long without return is flagged


def parse_moment(text: str) -> datetime:
    """Parse 'YYYY-MM-DDTHH:MM' (a space separator is also accepted)."""
    cleaned = text.strip().replace(" ", "T") if isinstance(text, str) else ""
    try:
        moment = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValidationError(
            f"invalid moment (want YYYY-MM-DDTHH:MM): {text!r}"
        ) from exc
    if moment.tzinfo is not None or moment.second or moment.microsecond:
        raise ValidationError(
            f"moment must be naive local time to the minute: {text!r}"
        )
    return moment


def format_moment(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


def _moment(text: Any) -> datetime:
    return datetime.fromisoformat(str(text))


def _now(now: datetime | None) -> datetime:
    return now or datetime.now().replace(second=0, microsecond=0)


def _minutes_between(start: Any, end: Any) -> int:
    if start is None or end is None:
        return 0
    start_moment = start if isinstance(start, datetime) else _moment(start)
    end_moment = end if isinstance(end, datetime) else _moment(end)
    return int((end_moment - start_moment).total_seconds() // 60)


def get_job(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "washout_jobs", ref, "washout job")


def get_finding(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "washout_findings", ref, "washout finding")


def get_water_test(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "washout_water_tests", ref, "water test")


def _rows(store: Store, table: str, job_id: int, order: str) -> list[dict[str, Any]]:
    # Table and order come only from closed literals at the call sites;
    # the allowlist check fails loudly if that ever stops being true.
    safe_table = identifiers.table(table)
    safe_order = ", ".join(identifiers.column(c.strip()) for c in order.split(","))
    return store.all(
        f"SELECT * FROM {safe_table} WHERE job_id = ?"  # noqa: S608
        f" ORDER BY {safe_order}",
        (job_id,),
    )


def _stage_rows(store: Store, job_id: int) -> list[dict[str, Any]]:
    return _rows(store, "washout_stages", job_id, "at, id")


def _finding_rows(store: Store, job_id: int) -> list[dict[str, Any]]:
    return _rows(store, "washout_findings", job_id, "found_at, id")


def _cost_rows(store: Store, job_id: int) -> list[dict[str, Any]]:
    return _rows(store, "washout_costs", job_id, "id")


def _person_code(store: Store, person_id: Any) -> str | None:
    if person_id is None:
        return None
    return str(get_person(store, int(person_id))["code"])


def _loco_number(store: Store, loco_id: Any) -> str:
    return str(get_locomotive(store, int(loco_id))["number"])


def _require_steam(loco: dict[str, Any], what: str) -> None:
    if loco["kind"] != "steam":
        raise ConflictError(
            f"{loco['number']} is a {loco['kind']} locomotive;"
            f" it has no boiler to {what}"
        )


def _require_active(person: dict[str, Any], what: str) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['code']} is {person['status']}; {what} is done"
            " by active shed staff"
        )


def water_verdict(
    tds_ppm: int, ph_tenths: int, hardness_mg_l: int
) -> tuple[str, list[str]]:
    """The derived verdict for a boiler-water sample, worst wins."""
    verdict = "in_spec"
    reasons: list[str] = []

    def grade(value: int, limits: tuple[int, int], label: str, unit: str) -> None:
        nonlocal verdict
        if value > limits[1]:
            verdict = "out_of_spec"
            reasons.append(f"{label} {value}{unit} over the {limits[1]}{unit} limit")
        elif value > limits[0]:
            if verdict == "in_spec":
                verdict = "warning"
            reasons.append(
                f"{label} {value}{unit} over the {limits[0]}{unit} in-spec band"
            )

    grade(tds_ppm, TDS_LIMITS_PPM, "TDS", "ppm")
    grade(hardness_mg_l, HARDNESS_LIMITS_MG_L, "hardness", "mg/l")
    if not PH_WARNING_TENTHS[0] <= ph_tenths <= PH_WARNING_TENTHS[1]:
        verdict = "out_of_spec"
        reasons.append(
            f"pH {ph_tenths / 10:.1f} outside"
            f" {PH_WARNING_TENTHS[0] / 10:.1f}-{PH_WARNING_TENTHS[1] / 10:.1f}"
        )
    elif not PH_IN_SPEC_TENTHS[0] <= ph_tenths <= PH_IN_SPEC_TENTHS[1]:
        if verdict == "in_spec":
            verdict = "warning"
        reasons.append(
            f"pH {ph_tenths / 10:.1f} outside the in-spec"
            f" {PH_IN_SPEC_TENTHS[0] / 10:.1f}-{PH_IN_SPEC_TENTHS[1] / 10:.1f} band"
        )
    return verdict, reasons


def effective_limits(out_of_spec_streak: int) -> tuple[int, int]:
    """(steaming-day limit, calendar-day limit) for a water streak.

    The standard cycle is the shed book's; each consecutive
    out-of-spec test beyond the first shortens both limits by
    ``SHORTENING_DAYS``, never below the floors.
    """
    reduction = SHORTENING_DAYS * max(0, out_of_spec_streak - 1)
    return (
        max(MIN_STEAMING_LIMIT, MAX_STEAMING_DAYS - reduction),
        max(MIN_CALENDAR_LIMIT, MAX_CALENDAR_DAYS - reduction),
    )


def _baseline(
    store: Store, locomotive_id: int, on: date
) -> tuple[date | None, str | None]:
    """Last washout on or before ``on``, and where it is recorded.

    The shed book's ``boiler_washouts`` and returned washout jobs
    both count; returning a job writes the shed-book row, so in
    practice they agree, but taking the latest of the two keeps the
    cycle honest however the washout was recorded.
    """
    book = store.one(
        "SELECT washed_on FROM boiler_washouts WHERE locomotive_id = ?"
        " AND washed_on <= ? ORDER BY washed_on DESC, id DESC",
        (locomotive_id, on.isoformat()),
    )
    job = store.one(
        "SELECT code, returned_at FROM washout_jobs"
        " WHERE locomotive_id = ? AND status = 'returned_to_service'"
        " AND substr(returned_at, 1, 10) <= ?"
        " ORDER BY returned_at DESC, id DESC",
        (locomotive_id, on.isoformat()),
    )
    book_on = parse_stored_date(book["washed_on"]) if book else None
    job_on = parse_stored_date(str(job["returned_at"])[:10]) if job else None
    if job_on is not None and (book_on is None or job_on >= book_on):
        return job_on, f"washout job {job['code'] if job else ''}"
    if book_on is not None:
        return book_on, "shed book"
    return None, None


def _steaming_days(store: Store, locomotive_id: int, after: date, on: date) -> int:
    row = store.one(
        "SELECT COUNT(*) AS n FROM steamings WHERE locomotive_id = ?"
        " AND status != 'cancelled' AND steaming_date > ?"
        " AND steaming_date <= ?",
        (locomotive_id, after.isoformat(), on.isoformat()),
    )
    return int(row["n"]) if row else 0


def _water_tests_since(
    store: Store, locomotive_id: int, baseline: date | None, on: date
) -> list[dict[str, Any]]:
    sql = (
        "SELECT * FROM washout_water_tests WHERE locomotive_id = ?"
        " AND substr(tested_at, 1, 10) <= ?"
    )
    params: list[Any] = [locomotive_id, on.isoformat()]
    if baseline is not None:
        sql += " AND substr(tested_at, 1, 10) > ?"
        params.append(baseline.isoformat())
    sql += " ORDER BY tested_at, id"
    return store.all(sql, tuple(params))


def _out_of_spec_streak(tests: list[dict[str, Any]]) -> int:
    """Trailing consecutive out-of-spec tests; anything else breaks it."""
    streak = 0
    for test in reversed(tests):
        if test["verdict"] != "out_of_spec":
            break
        streak += 1
    return streak


def _live_job(store: Store, locomotive_id: int) -> dict[str, Any] | None:
    placeholders = ", ".join("?" for _ in JOB_LIVE)
    return store.one(
        f"SELECT * FROM washout_jobs WHERE locomotive_id = ?"  # noqa: S608
        f" AND status IN ({placeholders}) ORDER BY id",
        (locomotive_id, *JOB_LIVE),
    )


def _paperwork_warnings(loco: dict[str, Any], on: date) -> list[str]:
    warnings: list[str] = []
    cert = loco["boiler_cert_expires"]
    if cert is not None:
        cert_on = parse_stored_date(cert)
        if cert_on < on:
            warnings.append(f"boiler certificate expired {cert}")
        elif (cert_on - on).days <= PAPERWORK_WARN_DAYS:
            warnings.append(
                f"boiler certificate expires {cert}" f" ({(cert_on - on).days} days)"
            )
    exam_on = parse_stored_date(loco["exam_due"])
    if exam_on < on:
        warnings.append(f"exam overdue since {loco['exam_due']}")
    elif (exam_on - on).days <= PAPERWORK_WARN_DAYS:
        warnings.append(f"exam due {loco['exam_due']} ({(exam_on - on).days} days)")
    return warnings


def due_state(store: Store, loco: dict[str, Any], on: date) -> dict[str, Any]:
    """Where a steam locomotive stands in its washout cycle on ``on``.

    Both triggers are answered: steaming days counted from the shed
    book since the baseline, and calendar days since it, against
    limits shortened by the current out-of-spec water streak.
    """
    loco_id = int(loco["id"])
    baseline, baseline_source = _baseline(store, loco_id, on)
    tests = _water_tests_since(store, loco_id, baseline, on)
    streak = _out_of_spec_streak(tests)
    steaming_limit, calendar_limit = effective_limits(streak)
    live = _live_job(store, loco_id)
    state: dict[str, Any] = {
        "locomotive": loco["number"],
        "name": loco["name"],
        "status": loco["status"],
        "on": on.isoformat(),
        "last_washout_on": baseline.isoformat() if baseline else None,
        "last_washout_source": baseline_source,
        "out_of_spec_streak": streak,
        "steaming_day_limit": steaming_limit,
        "calendar_day_limit": calendar_limit,
        "interval_shortened": (steaming_limit, calendar_limit)
        != (MAX_STEAMING_DAYS, MAX_CALENDAR_DAYS),
        "live_job": live["code"] if live else None,
        "live_job_status": live["status"] if live else None,
        "boiler_cert_expires": loco["boiler_cert_expires"],
        "exam_due": loco["exam_due"],
        "paperwork_warnings": _paperwork_warnings(loco, on),
    }
    if baseline is None:
        state.update(
            {
                "steaming_days_since": None,
                "calendar_days_since": None,
                "due": True,
                "overdue": True,
                "due_soon": False,
                "reason": "no washout on the book; record one before steaming",
                "steaming_days_remaining": None,
                "calendar_deadline": None,
                "days_to_calendar_deadline": None,
                "projected_overdue_on": on.isoformat(),
                "recent_steaming_days_28d": None,
            }
        )
        return state
    since = _steaming_days(store, loco_id, baseline, on)
    calendar = (on - baseline).days
    overdue = since >= steaming_limit or calendar > calendar_limit
    due_soon = not overdue and (
        since >= steaming_limit - WARN_STEAMING_DAYS
        or calendar > calendar_limit - WARN_CALENDAR_DAYS
    )
    reason = None
    if since >= steaming_limit:
        reason = (
            f"{since} steaming days since washout"
            f" {baseline.isoformat()} (limit {steaming_limit})"
        )
    elif calendar > calendar_limit:
        reason = (
            f"{calendar} days since washout {baseline.isoformat()}"
            f" (limit {calendar_limit})"
        )
    elif due_soon:
        reason = (
            f"{since} of {steaming_limit} steaming days and"
            f" {calendar} of {calendar_limit} calendar days used"
        )
    if streak >= 2:
        note = f"interval shortened by {streak} consecutive" " out-of-spec water tests"
        reason = f"{reason}; {note}" if reason else note
    deadline = baseline + timedelta(days=calendar_limit)
    remaining = max(0, steaming_limit - since)
    recent = _steaming_days(store, loco_id, on - timedelta(days=28), on)
    projected: date | None = None
    if remaining == 0:
        projected = on
    elif recent > 0:
        # At the last 28 days' steaming rate, whole days rounded up.
        projected = on + timedelta(days=-(-remaining * 28 // recent))
    first_calendar_overdue = deadline + timedelta(days=1)
    projected_overdue = (
        min(projected, first_calendar_overdue) if projected else first_calendar_overdue
    )
    if overdue:
        projected_overdue = on
    state.update(
        {
            "steaming_days_since": since,
            "calendar_days_since": calendar,
            "due": overdue or due_soon,
            "overdue": overdue,
            "due_soon": due_soon,
            "reason": reason,
            "steaming_days_remaining": remaining,
            "calendar_deadline": deadline.isoformat(),
            "days_to_calendar_deadline": (deadline - on).days,
            "projected_overdue_on": projected_overdue.isoformat(),
            "recent_steaming_days_28d": recent,
        }
    )
    return state


def locomotive_due(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """The due view for one locomotive, paperwork and defects included."""
    on = on or date.today()
    loco = get_locomotive(store, ref)
    _require_steam(loco, "wash out")
    state = due_state(store, loco, on)
    defects = open_blocking_defects(store, "locomotive", int(loco["id"]))
    state["unfit_reasons"] = locomotive_fitness(loco, on)
    state["open_blocking_defects"] = [
        {"id": d["id"], "severity": d["severity"], "title": d["title"]} for d in defects
    ]
    tests = _water_tests_since(
        store,
        int(loco["id"]),
        parse_stored_date(state["last_washout_on"])
        if state["last_washout_on"]
        else None,
        on,
    )
    state["last_water_test"] = _water_test_view(store, tests[-1]) if tests else None
    state["water_tests_since_washout"] = len(tests)
    return state


def _finding_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    defect_status = None
    if row["defect_id"] is not None:
        defect_status = get_defect(store, int(row["defect_id"]))["status"]
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "severity": row["severity"],
        "scale_mm": (
            int(row["scale_mm_tenths"]) / 10
            if row["scale_mm_tenths"] is not None
            else None
        ),
        "description": row["description"],
        "found_at": row["found_at"],
        "found_by": _person_code(store, row["found_by_id"]),
        "status": row["status"],
        "resolved_at": row["resolved_at"],
        "resolved_by": _person_code(store, row["resolved_by_id"]),
        "resolution": row["resolution"] or None,
        "defect_id": row["defect_id"],
        "defect_status": defect_status,
    }


def _water_test_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    verdict, reasons = water_verdict(
        int(row["tds_ppm"]), int(row["ph_tenths"]), int(row["hardness_mg_l"])
    )
    job_code = None
    if row["job_id"] is not None:
        job_code = get_job(store, int(row["job_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": _loco_number(store, row["locomotive_id"]),
        "job": job_code,
        "tested_at": row["tested_at"],
        "tested_by": _person_code(store, row["tested_by_id"]),
        "sample_point": row["sample_point"],
        "tds_ppm": row["tds_ppm"],
        "ph": int(row["ph_tenths"]) / 10,
        "hardness_mg_l": row["hardness_mg_l"],
        "chemical": row["chemical"] or None,
        "dose_g": row["dose_g"],
        "dose_kg": int(row["dose_g"]) / 1000,
        "verdict": row["verdict"],
        "verdict_reasons": reasons,
        "notes": row["notes"] or None,
    }


def _costs_summary(store: Store, job_id: int) -> dict[str, Any]:
    costs = _cost_rows(store, job_id)
    by_kind = {
        kind: sum(int(c["amount_cents"]) for c in costs if c["kind"] == kind)
        for kind in COST_KINDS
    }
    total = sum(by_kind.values())
    return {
        "cost_rows": len(costs),
        "labour_cents": by_kind["labour"],
        "chemicals_cents": by_kind["chemicals"],
        "water_cents": by_kind["water"],
        "other_cents": by_kind["other"],
        "labour_minutes": sum(int(c["labour_minutes"] or 0) for c in costs),
        "chemical_kg": sum(int(c["chemical_kg_tenths"] or 0) for c in costs) / 10,
        "water_litres": sum(int(c["water_litres"] or 0) for c in costs),
        "total_cents": total,
        "total": format_money(total),
    }


def _open_findings(
    store: Store, job_id: int, severities: tuple[str, ...]
) -> list[dict[str, Any]]:
    return [
        f
        for f in _finding_rows(store, job_id)
        if f["status"] == "open" and f["severity"] in severities
    ]


def _job_problems(store: Store, row: dict[str, Any], now: datetime) -> list[str]:
    problems: list[str] = []
    loco = get_locomotive(store, int(row["locomotive_id"]))
    for finding in _open_findings(store, int(row["id"]), ("critical", "major")):
        problems.append(
            f"open {finding['severity']} finding {finding['code']}"
            f" ({finding['kind']}): {finding['description']}"
        )
    if row["status"] in JOB_LIVE and row["drained_at"] is not None:
        days = (now.date() - _moment(row["drained_at"]).date()).days
        if days > STALE_JOB_DAYS:
            problems.append(
                f"drained {row['drained_at']}, {days} days ago and"
                " still not returned to service"
            )
        steamed = store.one(
            "SELECT code, steaming_date FROM steamings"
            " WHERE locomotive_id = ? AND status != 'cancelled'"
            " AND steaming_date > substr(?, 1, 10)"
            " ORDER BY steaming_date, id",
            (row["locomotive_id"], row["drained_at"]),
        )
        if steamed is not None:
            problems.append(
                f"{loco['number']} steamed on {steamed['steaming_date']}"
                f" ({steamed['code']}) while drained for this washout"
            )
    if row["status"] == "returned_to_service":
        if _costs_summary(store, int(row["id"]))["cost_rows"] == 0:
            problems.append("returned to service with no costs recorded")
        if loco["status"] != "operational":
            problems.append(
                f"returned but locomotive status is {loco['status']},"
                " not operational"
            )
    for warning in _paperwork_warnings(loco, now.date()):
        problems.append(warning)
    return problems


def _job_view(store: Store, row: dict[str, Any], now: datetime) -> dict[str, Any]:
    loco = get_locomotive(store, int(row["locomotive_id"]))
    turnaround = (
        _minutes_between(row["drained_at"], row["returned_at"])
        if row["drained_at"] and row["returned_at"]
        else None
    )
    problems = _job_problems(store, row, now)
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": loco["number"],
        "locomotive_name": loco["name"],
        "locomotive_status": loco["status"],
        "status": row["status"],
        "planned_for": row["planned_for"],
        "planned_at": row["planned_at"],
        "planned_by": _person_code(store, row["planned_by_id"]),
        "lead": _person_code(store, row["lead_id"]),
        "reason": row["reason"] or None,
        "steaming_days_at_plan": row["steaming_days_at_plan"],
        "calendar_days_at_plan": row["calendar_days_at_plan"],
        "steaming_limit_at_plan": row["steaming_limit_at_plan"],
        "calendar_limit_at_plan": row["calendar_limit_at_plan"],
        "drained_at": row["drained_at"],
        "drained_by": _person_code(store, row["drained_by_id"]),
        "plugs_removed_at": row["plugs_removed_at"],
        "plugs_removed_by": _person_code(store, row["plugs_removed_by_id"]),
        "washed_at": row["washed_at"],
        "washed_by": _person_code(store, row["washed_by_id"]),
        "inspected_at": row["inspected_at"],
        "inspected_by": _person_code(store, row["inspected_by_id"]),
        "refilled_at": row["refilled_at"],
        "refilled_by": _person_code(store, row["refilled_by_id"]),
        "steam_tested_at": row["steam_tested_at"],
        "steam_tested_by": _person_code(store, row["steam_tested_by_id"]),
        "steam_test_pressure_psi": row["steam_test_pressure_psi"],
        "steam_test_attempts": row["steam_test_attempts"],
        "returned_at": row["returned_at"],
        "returned_by": _person_code(store, row["returned_by_id"]),
        "cancelled_at": row["cancelled_at"],
        "cancel_reason": row["cancel_reason"] or None,
        "notes": row["notes"] or None,
        "turnaround_minutes": turnaround,
        "turnaround_hours": (
            round(turnaround / 60, 1) if turnaround is not None else None
        ),
        "open_critical_findings": len(
            _open_findings(store, int(row["id"]), ("critical",))
        ),
        "open_major_findings": len(_open_findings(store, int(row["id"]), ("major",))),
        "costs": _costs_summary(store, int(row["id"])),
        "compliant": not problems,
        "problems": problems,
    }


def _log(
    store: Store,
    job_id: int,
    at: datetime,
    stage: str,
    summary: str,
    *,
    by_id: int | None = None,
) -> None:
    store.execute(
        "INSERT INTO washout_stages (job_id, at, stage, summary,"
        " by_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (job_id, format_moment(at), stage, summary, by_id, now_iso()),
    )


def _finish(
    store: Store,
    actor: str,
    action: str,
    job_id: int,
    details: dict[str, Any],
    now: datetime,
) -> dict[str, Any]:
    """Audit a washout mutation and return the job's fresh view."""
    store.audit(actor, action, "washout_job", job_id, details)
    return _job_view(store, get_job(store, job_id), now)


def _live_job_row(store: Store, ref: str | int) -> dict[str, Any]:
    row = get_job(store, ref)
    if row["status"] not in JOB_LIVE:
        raise ConflictError(f"{row['code']} is {row['status']}")
    return row


def plan_job(
    store: Store,
    actor: str | None,
    *,
    locomotive_ref: str | int,
    planned_by_ref: str | int,
    lead_ref: str | int,
    planned_for: date,
    reason: str = "",
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Plan a washout job; the due snapshot is taken now, not later."""
    actor = require_actor(actor)
    at = _now(at)
    if planned_for < at.date():
        raise ValidationError(
            f"planned for {planned_for.isoformat()}, before today"
            f" {at.date().isoformat()}; a washout is planned ahead,"
            " not backdated"
        )
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        _require_steam(loco, "wash out")
        if loco["status"] == "withdrawn":
            raise ConflictError(f"{loco['number']} is withdrawn; it is not washed out")
        planner = get_person(store, planned_by_ref)
        _require_active(planner, "planning")
        lead = get_person(store, lead_ref)
        _require_active(lead, "leading a washout")
        live = _live_job(store, int(loco["id"]))
        if live is not None:
            raise ConflictError(
                f"{loco['number']} already has live washout job"
                f" {live['code']} ({live['status']}); one boiler,"
                " one job"
            )
        state = due_state(store, loco, at.date())
        code = next_code(store, "washout_jobs", "WSH")
        try:
            job_id = store.execute(
                "INSERT INTO washout_jobs (code, locomotive_id, status,"
                " planned_for, planned_at, planned_by_id, lead_id,"
                " reason, steaming_days_at_plan,"
                " calendar_days_at_plan, steaming_limit_at_plan,"
                " calendar_limit_at_plan, notes, created_at)"
                " VALUES (?, ?, 'planned', ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?)",
                (
                    code,
                    loco["id"],
                    planned_for.isoformat(),
                    format_moment(at),
                    planner["id"],
                    lead["id"],
                    reason.strip() or (state["reason"] or ""),
                    state["steaming_days_since"],
                    state["calendar_days_since"],
                    state["steaming_day_limit"],
                    state["calendar_day_limit"],
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"{loco['number']} already has a live washout job"
            ) from exc
        _log(
            store,
            job_id,
            at,
            "planned",
            f"Washout planned for {planned_for.isoformat()},"
            f" lead {lead['code']}"
            + (f": {state['reason']}" if state["reason"] else ""),
            by_id=int(planner["id"]),
        )
        return _finish(
            store,
            actor,
            "washout.plan",
            job_id,
            {"code": code, "locomotive": loco["number"]},
            at,
        )


def cancel_job(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Stand a planned job down; a drained boiler is not stood down."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="cancellation reason")
    with store.write():
        row = get_job(store, ref)
        check_transition("washout job", row["status"], "cancelled", JOB_STATUSES)
        if at < _moment(row["planned_at"]):
            raise ValidationError(
                f"cancellation at {format_moment(at)} is before the"
                f" job was planned {row['planned_at']}"
            )
        store.execute(
            "UPDATE washout_jobs SET status = 'cancelled',"
            " cancelled_at = ?, cancel_reason = ? WHERE id = ?",
            (format_moment(at), reason, row["id"]),
        )
        _log(store, int(row["id"]), at, "cancelled", f"Cancelled: {reason}")
        return _finish(
            store,
            actor,
            "washout.cancel",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
            at,
        )


# Stage columns in lifecycle order: (status, at column, by column,
# minimum minutes since the previous stage).
_STAGE_COLUMNS = {
    "drained": ("drained_at", "drained_by_id", 0),
    "plugs_removed": ("plugs_removed_at", "plugs_removed_by_id", MIN_COOLING_MINUTES),
    "washed": ("washed_at", "washed_by_id", MIN_WASH_MINUTES),
    "inspected": ("inspected_at", "inspected_by_id", 0),
    "refilled": ("refilled_at", "refilled_by_id", 0),
    "steam_tested": (
        "steam_tested_at",
        "steam_tested_by_id",
        MIN_RAISE_STEAM_MINUTES,
    ),
    "returned_to_service": (
        "returned_at",
        "returned_by_id",
        MIN_STEAM_TEST_MINUTES,
    ),
}
_PREVIOUS_STAGE_AT = {
    "drained": "planned_at",
    "plugs_removed": "drained_at",
    "washed": "plugs_removed_at",
    "inspected": "washed_at",
    "refilled": "inspected_at",
    "steam_tested": "refilled_at",
    "returned_to_service": "steam_tested_at",
}


def _advance(
    store: Store,
    actor: str,
    row: dict[str, Any],
    target: str,
    *,
    by: dict[str, Any],
    at: datetime,
    summary: str,
    extra_sql: str = "",
    extra_params: tuple[Any, ...] = (),
) -> dict[str, Any]:
    """Move a job one stage on, enforcing order and minimum durations."""
    check_transition("washout job", row["status"], target, JOB_STATUSES)
    at_column, by_column, minimum = _STAGE_COLUMNS[target]
    previous = row[_PREVIOUS_STAGE_AT[target]]
    if previous is not None and at < _moment(previous):
        raise ValidationError(
            f"{target} at {format_moment(at)} is before {previous};"
            " the job sheet runs forwards"
        )
    if previous is not None and minimum:
        elapsed = _minutes_between(previous, at)
        if elapsed < minimum:
            raise ConflictError(
                f"{row['code']} cannot be {target} yet: {elapsed} of"
                f" the minimum {minimum} minutes since {previous}"
                " have passed"
            )
    store.execute(
        f"UPDATE washout_jobs SET status = ?, {at_column} = ?,"  # noqa: S608
        f" {by_column} = ?{extra_sql} WHERE id = ?",
        (target, format_moment(at), by["id"], *extra_params, row["id"]),
    )
    _log(store, int(row["id"]), at, target, summary, by_id=int(by["id"]))
    return _finish(
        store,
        actor,
        f"washout.{target}",
        int(row["id"]),
        {"code": row["code"], "by": by["code"]},
        at,
    )


def drain(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Drain the boiler cold.  Not in steam, not before the plan date."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_job(store, ref)
        by = get_person(store, by_ref)
        _require_active(by, "draining")
        if at.date() < parse_stored_date(row["planned_for"]):
            raise ConflictError(
                f"{row['code']} is planned for {row['planned_for']};"
                f" draining on {at.date().isoformat()} is ahead of"
                " the plan"
            )
        steaming = store.one(
            "SELECT * FROM steamings WHERE locomotive_id = ?"
            " AND steaming_date = ? AND status != 'cancelled'",
            (row["locomotive_id"], at.date().isoformat()),
        )
        if steaming is not None and steaming["status"] == "lit":
            raise ConflictError(
                f"{_loco_number(store, row['locomotive_id'])} is in"
                f" steam today ({steaming['code']}); a boiler is"
                " drained cold"
            )
        if steaming is not None and steaming["disposed_min"] is not None:
            disposed = datetime.combine(at.date(), datetime.min.time()) + timedelta(
                minutes=int(steaming["disposed_min"])
            )
            if at < disposed + timedelta(minutes=MIN_COOLING_MINUTES):
                raise ConflictError(
                    f"{_loco_number(store, row['locomotive_id'])} was"
                    f" disposed at {format_moment(disposed)}; the"
                    f" boiler cools for {MIN_COOLING_MINUTES} minutes"
                    " before it is drained"
                )
        return _advance(
            store,
            actor,
            row,
            "drained",
            by=by,
            at=at,
            summary=f"Boiler drained by {by['code']}",
        )


def remove_plugs(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Washout plugs and mudhole doors out, once the boiler is cold."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_job(store, ref)
        by = get_person(store, by_ref)
        _require_active(by, "removing plugs")
        return _advance(
            store,
            actor,
            row,
            "plugs_removed",
            by=by,
            at=at,
            summary=f"Plugs and mudhole doors removed by {by['code']}",
        )


def wash(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """The wash itself done, after the minimum soak and wash time."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_job(store, ref)
        by = get_person(store, by_ref)
        _require_active(by, "washing out")
        return _advance(
            store,
            actor,
            row,
            "washed",
            by=by,
            at=at,
            summary=f"Boiler washed out by {by['code']}",
        )


def inspect(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Internal inspection signed by a fitter with the ticket in date."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_job(store, ref)
        by = get_person(store, by_ref)
        require_competency(store, by, "fitter", at.date())
        return _advance(
            store,
            actor,
            row,
            "inspected",
            by=by,
            at=at,
            summary=f"Internal inspection signed by {by['code']}",
        )


def refill(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Plugs back in and boiler refilled; no open critical findings."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_job(store, ref)
        by = get_person(store, by_ref)
        _require_active(by, "refilling")
        critical = _open_findings(store, int(row["id"]), ("critical",))
        if critical:
            codes = ", ".join(str(f["code"]) for f in critical)
            raise ConflictError(
                f"{row['code']} has open critical findings ({codes});"
                " the boiler is not refilled over them"
            )
        return _advance(
            store,
            actor,
            row,
            "refilled",
            by=by,
            at=at,
            summary=f"Plugs refitted and boiler refilled by {by['code']}",
        )


def steam_test(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    pressure_psi: int,
    leaks_found: int = 0,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Raise steam and prove the boiler tight.

    A test that finds leaks, or cannot reach the minimum pressure,
    is recorded as a failed attempt and the job stays refilled for
    another try; only a tight boiler at pressure moves on.
    """
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(pressure_psi, what="steam test pressure psi", low=1, high=400)
    require_int_range(leaks_found, what="leaks found", low=0, high=100)
    with store.write():
        row = get_job(store, ref)
        by = get_person(store, by_ref)
        _require_active(by, "steam testing")
        if row["status"] != "refilled":
            check_transition("washout job", row["status"], "steam_tested", JOB_STATUSES)
        if at < _moment(row["refilled_at"]):
            raise ValidationError(
                f"steam test at {format_moment(at)} is before the"
                f" refill {row['refilled_at']}"
            )
        elapsed = _minutes_between(row["refilled_at"], at)
        if elapsed < MIN_RAISE_STEAM_MINUTES:
            raise ConflictError(
                f"{row['code']} cannot be steam-tested yet: {elapsed}"
                f" of the minimum {MIN_RAISE_STEAM_MINUTES} minutes"
                " to raise steam have passed"
            )
        attempts = int(row["steam_test_attempts"]) + 1
        passed = leaks_found == 0 and pressure_psi >= MIN_STEAM_TEST_PRESSURE_PSI
        if not passed:
            reasons = []
            if leaks_found:
                reasons.append(f"{leaks_found} leaks found")
            if pressure_psi < MIN_STEAM_TEST_PRESSURE_PSI:
                reasons.append(
                    f"only {pressure_psi}psi against the"
                    f" {MIN_STEAM_TEST_PRESSURE_PSI}psi minimum"
                )
            store.execute(
                "UPDATE washout_jobs SET steam_test_attempts = ?" " WHERE id = ?",
                (attempts, row["id"]),
            )
            _log(
                store,
                int(row["id"]),
                at,
                "steam_test_failed",
                f"Steam test attempt {attempts} failed:" f" {'; '.join(reasons)}",
                by_id=int(by["id"]),
            )
            view = _finish(
                store,
                actor,
                "washout.steam_test_failed",
                int(row["id"]),
                {"code": row["code"], "attempt": attempts},
                at,
            )
            view["steam_test_passed"] = False
            return view
        view = _advance(
            store,
            actor,
            row,
            "steam_tested",
            by=by,
            at=at,
            summary=(
                f"Steam test passed at {pressure_psi}psi,"
                f" attempt {attempts}, by {by['code']}"
            ),
            extra_sql=", steam_test_pressure_psi = ?, steam_test_attempts = ?",
            extra_params=(pressure_psi, attempts),
        )
        view["steam_test_passed"] = True
        return view


def return_to_service(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Hand the engine back, resetting the shed book's washout cycle.

    Refused while a critical or major finding is open, without a
    fresh not-out-of-spec boiler-water test after the refill, with
    the boiler certificate or exam out of date, or while the
    locomotive is not back to operational status.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_job(store, ref)
        by = get_person(store, by_ref)
        _require_active(by, "returning to service")
        check_transition(
            "washout job", row["status"], "returned_to_service", JOB_STATUSES
        )
        blocking = _open_findings(store, int(row["id"]), ("critical", "major"))
        if blocking:
            codes = ", ".join(f"{f['code']} ({f['severity']})" for f in blocking)
            raise ConflictError(
                f"{row['code']} has open findings ({codes}); the"
                " engine is not returned over them"
            )
        loco = get_locomotive(store, int(row["locomotive_id"]))
        fresh = store.one(
            "SELECT * FROM washout_water_tests"
            " WHERE locomotive_id = ? AND tested_at >= ?"
            " ORDER BY tested_at DESC, id DESC",
            (row["locomotive_id"], row["refilled_at"]),
        )
        if fresh is None:
            raise ConflictError(
                f"no boiler-water test since the refill"
                f" {row['refilled_at']}; fresh water is proved"
                " before the engine goes back"
            )
        if fresh["verdict"] == "out_of_spec":
            raise ConflictError(
                f"latest boiler-water test {fresh['code']} is out of"
                " spec; treat the water and test again before return"
            )
        cert = loco["boiler_cert_expires"]
        if cert is None or parse_stored_date(cert) < at.date():
            raise FitnessError(
                f"{loco['number']}: boiler certificate"
                f" {'missing' if cert is None else f'expired {cert}'};"
                " a washout does not renew the ticket"
            )
        if parse_stored_date(loco["exam_due"]) < at.date():
            raise FitnessError(
                f"{loco['number']}: exam overdue since"
                f" {loco['exam_due']}; the engine is not returned"
                " past its exam"
            )
        if loco["status"] != "operational":
            raise FitnessError(
                f"{loco['number']} is {loco['status']}, not"
                " operational; set it operational (defects resolved)"
                " before returning it to service"
            )
        view = _advance(
            store,
            actor,
            row,
            "returned_to_service",
            by=by,
            at=at,
            summary=f"Returned to service by {by['code']}",
        )
        # The shed book row the steamings cycle counts from.  A
        # same-day row can only be this washout recorded by hand;
        # the cycle baseline is the same either way.
        existing = store.one(
            "SELECT id FROM boiler_washouts WHERE locomotive_id = ?"
            " AND washed_on = ?",
            (row["locomotive_id"], at.date().isoformat()),
        )
        if existing is None:
            store.execute(
                "INSERT INTO boiler_washouts (locomotive_id,"
                " washed_by_id, washed_on, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    row["locomotive_id"],
                    by["id"],
                    at.date().isoformat(),
                    f"Washout job {row['code']}",
                    now_iso(),
                ),
            )
        view["washout_cycle_reset_on"] = at.date().isoformat()
        return view


def _severity_floor(kind: str, scale_mm_tenths: int | None) -> str:
    floor = FINDING_SEVERITY_FLOORS.get(kind, "minor")
    if kind == "scale" and scale_mm_tenths is not None:
        if scale_mm_tenths >= SCALE_CRITICAL_TENTHS_MM:
            floor = "critical"
        elif scale_mm_tenths >= SCALE_MAJOR_TENTHS_MM:
            floor = "major"
    return floor


def record_finding(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    severity: str,
    description: str,
    found_by_ref: str | int,
    scale_mm_tenths: int | None = None,
    raise_defect: bool = False,
    at: datetime | None = None,
) -> dict[str, Any]:
    """A finding while the boiler is open; critical raises a defect."""
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, FINDING_KINDS, "finding kind")
    severity = require_choice(severity, SEVERITIES, "severity")
    description = require_text(description, what="finding description", max_len=500)
    if kind == "scale":
        if scale_mm_tenths is None:
            raise ValidationError("a scale finding needs its thickness in mm")
        require_int_range(
            scale_mm_tenths, what="scale thickness tenths of mm", low=0, high=500
        )
    elif scale_mm_tenths is not None:
        raise ValidationError(f"scale thickness belongs to a scale finding, not {kind}")
    floor = _severity_floor(kind, scale_mm_tenths)
    if _SEVERITY_RANK[severity] < _SEVERITY_RANK[floor]:
        severity = floor
    with store.write():
        row = _live_job_row(store, ref)
        if row["status"] not in ("washed", "inspected"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; findings are"
                " recorded while the boiler is open, washed or"
                " inspected"
            )
        if at < _moment(row["washed_at"]):
            raise ValidationError(
                f"finding at {format_moment(at)} is before the wash"
                f" {row['washed_at']}"
            )
        finder = get_person(store, found_by_ref)
        _require_active(finder, "recording findings")
        code = next_code(store, "washout_findings", "WSHF")
        defect_id = None
        if severity == "critical" or raise_defect:
            defect_severity = {
                "critical": "safety",
                "major": "major",
                "minor": "minor",
            }[severity]
            defect = report_defect(
                store,
                actor,
                title=(
                    f"Washout finding {code} ({kind}) on"
                    f" {_loco_number(store, row['locomotive_id'])}:"
                    f" {description}"
                )[:200],
                severity=defect_severity,
                locomotive=int(row["locomotive_id"]),
                reported_on=at.date(),
            )
            defect_id = int(defect["id"])
        finding_id = store.execute(
            "INSERT INTO washout_findings (code, job_id, kind,"
            " severity, scale_mm_tenths, description, found_at,"
            " found_by_id, status, defect_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (
                code,
                row["id"],
                kind,
                severity,
                scale_mm_tenths,
                description,
                format_moment(at),
                finder["id"],
                defect_id,
                now_iso(),
            ),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "finding",
            f"{severity} finding {code} ({kind}): {description}",
            by_id=int(finder["id"]),
        )
        view = _finish(
            store,
            actor,
            "washout.finding",
            int(row["id"]),
            {"code": row["code"], "finding": code, "severity": severity},
            at,
        )
        view["finding"] = _finding_view(store, get_finding(store, finding_id))
        return view


def resolve_finding(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    resolution: str,
    resolved_by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Close a finding; a linked defect must be resolved first."""
    actor = require_actor(actor)
    at = _now(at)
    resolution = require_text(resolution, what="resolution", max_len=500)
    with store.write():
        finding = get_finding(store, ref)
        if finding["status"] != "open":
            raise ConflictError(
                f"finding {finding['code']} is already {finding['status']}"
            )
        job = _live_job_row(store, int(finding["job_id"]))
        if at < _moment(finding["found_at"]):
            raise ValidationError(
                f"resolution at {format_moment(at)} is before the"
                f" finding {finding['found_at']}"
            )
        resolver = get_person(store, resolved_by_ref)
        _require_active(resolver, "resolving findings")
        if finding["defect_id"] is not None:
            defect = get_defect(store, int(finding["defect_id"]))
            if defect["status"] != "resolved":
                raise ConflictError(
                    f"finding {finding['code']} raised defect"
                    f" #{defect['id']}, still {defect['status']};"
                    " resolve the defect, then the finding"
                )
        store.execute(
            "UPDATE washout_findings SET status = 'resolved',"
            " resolved_at = ?, resolved_by_id = ?, resolution = ?"
            " WHERE id = ?",
            (format_moment(at), resolver["id"], resolution, finding["id"]),
        )
        _log(
            store,
            int(job["id"]),
            at,
            "finding_resolved",
            f"Finding {finding['code']} resolved: {resolution}",
            by_id=int(resolver["id"]),
        )
        view = _finish(
            store,
            actor,
            "washout.finding_resolved",
            int(job["id"]),
            {"code": job["code"], "finding": finding["code"]},
            at,
        )
        view["finding"] = _finding_view(store, get_finding(store, int(finding["id"])))
        return view


def record_water_test(
    store: Store,
    actor: str | None,
    *,
    locomotive_ref: str | int,
    tested_by_ref: str | int,
    tds_ppm: int,
    ph_tenths: int,
    hardness_mg_l: int,
    sample_point: str = "boiler",
    chemical: str = "",
    dose_g: int = 0,
    job_ref: str | int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """A boiler-water sample; the verdict is derived, never claimed."""
    actor = require_actor(actor)
    at = _now(at)
    sample_point = require_choice(sample_point, SAMPLE_POINTS, "sample point")
    require_int_range(tds_ppm, what="TDS ppm", low=0, high=20_000)
    require_int_range(ph_tenths, what="pH tenths", low=0, high=140)
    require_int_range(hardness_mg_l, what="hardness mg/l", low=0, high=2000)
    require_int_range(dose_g, what="treatment dose grams", low=0, high=1_000_000)
    chemical = chemical.strip()
    if dose_g and not chemical:
        raise ValidationError("a treatment dose names its chemical")
    if chemical and not dose_g:
        raise ValidationError(f"chemical {chemical!r} dosed at 0g is not a dose")
    verdict, reasons = water_verdict(tds_ppm, ph_tenths, hardness_mg_l)
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        _require_steam(loco, "test boiler water for")
        tester = get_person(store, tested_by_ref)
        _require_active(tester, "testing boiler water")
        job_id = None
        if job_ref is not None:
            job = _live_job_row(store, job_ref)
            if int(job["locomotive_id"]) != int(loco["id"]):
                raise ValidationError(
                    f"job {job['code']} is for"
                    f" {_loco_number(store, job['locomotive_id'])},"
                    f" not {loco['number']}"
                )
            job_id = int(job["id"])
        code = next_code(store, "washout_water_tests", "WTST")
        test_id = store.execute(
            "INSERT INTO washout_water_tests (code, locomotive_id,"
            " job_id, tested_at, tested_by_id, sample_point,"
            " tds_ppm, ph_tenths, hardness_mg_l, chemical, dose_g,"
            " verdict, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                loco["id"],
                job_id,
                format_moment(at),
                tester["id"],
                sample_point,
                tds_ppm,
                ph_tenths,
                hardness_mg_l,
                chemical,
                dose_g,
                verdict,
                notes.strip(),
                now_iso(),
            ),
        )
        if job_id is not None:
            _log(
                store,
                job_id,
                at,
                "water_test",
                f"Boiler water test {code}: {verdict}"
                + (f" ({'; '.join(reasons)})" if reasons else ""),
                by_id=int(tester["id"]),
            )
        store.audit(
            actor,
            "washout.water_test",
            "locomotive",
            int(loco["id"]),
            {"code": code, "locomotive": loco["number"], "verdict": verdict},
        )
        view = _water_test_view(store, get_water_test(store, test_id))
        state = due_state(store, loco, at.date())
        view["out_of_spec_streak"] = state["out_of_spec_streak"]
        view["steaming_day_limit"] = state["steaming_day_limit"]
        view["calendar_day_limit"] = state["calendar_day_limit"]
        return view


def list_water_tests(
    store: Store,
    *,
    locomotive_ref: str | int | None = None,
    verdict: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if verdict is not None:
        require_choice(verdict, VERDICTS, "verdict")
    sql = "SELECT * FROM washout_water_tests WHERE 1 = 1"
    params: list[Any] = []
    if locomotive_ref is not None:
        loco = get_locomotive(store, locomotive_ref)
        sql += " AND locomotive_id = ?"
        params.append(loco["id"])
    if verdict is not None:
        sql += " AND verdict = ?"
        params.append(verdict)
    if on is not None:
        sql += " AND substr(tested_at, 1, 10) = ?"
        params.append(on.isoformat())
    sql += " ORDER BY tested_at, id"
    return [_water_test_view(store, r) for r in store.all(sql, tuple(params))]


def _round_half_up(numerator: int, denominator: int) -> int:
    return (2 * numerator + denominator) // (2 * denominator)


def record_cost(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    amount_cents: int | None = None,
    labour_minutes: int | None = None,
    rate_cents_per_hour: int | None = None,
    chemical_kg_tenths: int | None = None,
    price_cents_per_kg: int | None = None,
    water_litres: int | None = None,
    price_cents_per_kl: int | None = None,
    incurred_on: date | None = None,
    reference: str = "",
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """A job cost; measured kinds derive their amount, exactly.

    Labour is minutes at an hourly rate, chemicals weight at a
    price per kilogram, water volume at a price per kilolitre --
    each rounded half-up to whole cents once.  A stated amount that
    disagrees with the arithmetic is refused, not filed.
    """
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, COST_KINDS, "cost kind")
    fields = {
        "labour": (labour_minutes, rate_cents_per_hour),
        "chemicals": (chemical_kg_tenths, price_cents_per_kg),
        "water": (water_litres, price_cents_per_kl),
    }
    for other_kind, (quantity, price) in fields.items():
        if other_kind != kind and (quantity is not None or price is not None):
            raise ValidationError(
                f"{other_kind} quantity/price does not belong on a" f" {kind} cost"
            )
    if kind == "labour":
        if labour_minutes is None or rate_cents_per_hour is None:
            raise ValidationError("a labour cost needs minutes and an hourly rate")
        require_int_range(labour_minutes, what="labour minutes", low=1, high=100_000)
        require_int_range(
            rate_cents_per_hour, what="rate cents per hour", low=0, high=1_000_000
        )
        derived = _round_half_up(labour_minutes * rate_cents_per_hour, 60)
    elif kind == "chemicals":
        if chemical_kg_tenths is None or price_cents_per_kg is None:
            raise ValidationError("a chemicals cost needs a weight and a price per kg")
        require_int_range(
            chemical_kg_tenths, what="chemical tenths of kg", low=1, high=100_000
        )
        require_int_range(
            price_cents_per_kg, what="price cents per kg", low=0, high=1_000_000
        )
        derived = _round_half_up(chemical_kg_tenths * price_cents_per_kg, 10)
    elif kind == "water":
        if water_litres is None or price_cents_per_kl is None:
            raise ValidationError("a water cost needs litres and a price per kilolitre")
        require_int_range(water_litres, what="water litres", low=1, high=10_000_000)
        require_int_range(
            price_cents_per_kl, what="price cents per kl", low=0, high=1_000_000
        )
        derived = _round_half_up(water_litres * price_cents_per_kl, 1000)
    else:
        if amount_cents is None:
            raise ValidationError("an other cost needs its amount")
        derived = amount_cents
    require_int_range(derived, what="amount cents", low=0, high=100_000_000)
    if amount_cents is not None and kind != "other" and amount_cents != derived:
        raise ValidationError(
            f"stated amount {format_money(amount_cents)} disagrees"
            f" with the arithmetic {format_money(derived)}"
        )
    with store.write():
        row = get_job(store, ref)
        if row["status"] == "cancelled":
            raise ConflictError(
                f"{row['code']} is cancelled; its costs are not"
                " recorded against a job that never happened"
            )
        incurred = incurred_on or at.date()
        store.execute(
            "INSERT INTO washout_costs (job_id, kind, amount_cents,"
            " labour_minutes, rate_cents_per_hour,"
            " chemical_kg_tenths, price_cents_per_kg, water_litres,"
            " price_cents_per_kl, incurred_on, reference, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?)",
            (
                row["id"],
                kind,
                derived,
                labour_minutes,
                rate_cents_per_hour,
                chemical_kg_tenths,
                price_cents_per_kg,
                water_litres,
                price_cents_per_kl,
                incurred.isoformat(),
                reference.strip(),
                notes.strip(),
                now_iso(),
            ),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "cost",
            f"{kind} cost {format_money(derived)}",
        )
        return _finish(
            store,
            actor,
            "washout.cost",
            int(row["id"]),
            {"code": row["code"], "kind": kind, "amount_cents": derived},
            at,
        )


def log_note(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    summary: str,
    by_ref: str | int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """A free note on the job sheet; stage entries cannot be forged."""
    actor = require_actor(actor)
    at = _now(at)
    summary = require_text(summary, what="note summary", max_len=500)
    with store.write():
        row = get_job(store, ref)
        if at < _moment(row["planned_at"]):
            raise ValidationError(
                f"note at {format_moment(at)} is before the job was"
                f" planned {row['planned_at']}"
            )
        by_id = None
        if by_ref is not None:
            by_id = int(get_person(store, by_ref)["id"])
        _log(store, int(row["id"]), at, "note", summary, by_id=by_id)
        return _finish(
            store,
            actor,
            "washout.note",
            int(row["id"]),
            {"code": row["code"]},
            at,
        )


def list_jobs(
    store: Store,
    *,
    status: str | None = None,
    locomotive_ref: str | int | None = None,
    on: date | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    now = _now(now)
    if status is not None:
        require_choice(status, tuple(JOB_STATUSES), "status")
    sql = "SELECT * FROM washout_jobs WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if locomotive_ref is not None:
        sql += " AND locomotive_id = ?"
        params.append(get_locomotive(store, locomotive_ref)["id"])
    if on is not None:
        sql += " AND planned_for = ?"
        params.append(on.isoformat())
    sql += " ORDER BY planned_for, planned_at, id"
    return [_job_view(store, r, now) for r in store.all(sql, tuple(params))]


def show_job(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_job(store, ref)
    view = _job_view(store, row, now)
    job_id = int(row["id"])
    view["stages"] = [
        {
            "at": s["at"],
            "stage": s["stage"],
            "summary": s["summary"],
            "by": _person_code(store, s["by_id"]),
            "elapsed_minutes": _minutes_between(row["planned_at"], s["at"]),
        }
        for s in _stage_rows(store, job_id)
    ]
    view["findings"] = [_finding_view(store, f) for f in _finding_rows(store, job_id)]
    view["water_tests"] = [
        _water_test_view(store, t)
        for t in store.all(
            "SELECT * FROM washout_water_tests WHERE job_id = ?"
            " ORDER BY tested_at, id",
            (job_id,),
        )
    ]
    view["cost_rows"] = [
        {
            "kind": c["kind"],
            "amount_cents": c["amount_cents"],
            "amount": format_money(int(c["amount_cents"])),
            "labour_minutes": c["labour_minutes"],
            "rate_cents_per_hour": c["rate_cents_per_hour"],
            "chemical_kg": (
                int(c["chemical_kg_tenths"]) / 10
                if c["chemical_kg_tenths"] is not None
                else None
            ),
            "price_cents_per_kg": c["price_cents_per_kg"],
            "water_litres": c["water_litres"],
            "price_cents_per_kl": c["price_cents_per_kl"],
            "incurred_on": c["incurred_on"],
            "reference": c["reference"] or None,
            "notes": c["notes"] or None,
        }
        for c in _cost_rows(store, job_id)
    ]
    view["due"] = locomotive_due(store, int(row["locomotive_id"]), on=now.date())
    return view


def compliance(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_job(store, ref)
    problems = _job_problems(store, row, now)
    return {
        "code": row["code"],
        "locomotive": _loco_number(store, row["locomotive_id"]),
        "status": row["status"],
        "at": format_moment(now),
        "compliant": not problems,
        "problems": problems,
        "open_critical_findings": len(
            _open_findings(store, int(row["id"]), ("critical",))
        ),
        "open_major_findings": len(_open_findings(store, int(row["id"]), ("major",))),
        "costs_recorded": _costs_summary(store, int(row["id"]))["cost_rows"] > 0,
    }


def costs_summary(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_job(store, ref)
    summary = _costs_summary(store, int(row["id"]))
    summary.update(
        {
            "code": row["code"],
            "locomotive": _loco_number(store, row["locomotive_id"]),
            "status": row["status"],
            "at": format_moment(now),
        }
    )
    return summary


def _steam_locomotives(store: Store) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM locomotives WHERE kind = 'steam'"
        " AND status != 'withdrawn' ORDER BY number"
    )


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """The shed foreman's list: overdue, due soon, in the washout bay."""
    on = on or date.today()
    states = [due_state(store, loco, on) for loco in _steam_locomotives(store)]
    overdue = [s for s in states if s["overdue"] and not s["live_job"]]
    due_soon = [s for s in states if s["due_soon"] and not s["live_job"]]
    in_washout = [s for s in states if s["live_job"]]
    return {
        "on": on.isoformat(),
        "steam_locomotives": len(states),
        "overdue": overdue,
        "due_soon": due_soon,
        "in_washout": in_washout,
        "overdue_count": len(overdue),
        "due_soon_count": len(due_soon),
        "in_washout_count": len(in_washout),
        "paperwork_warnings": [
            {"locomotive": s["locomotive"], "warnings": s["paperwork_warnings"]}
            for s in states
            if s["paperwork_warnings"]
        ],
        "shortened_intervals": [
            {
                "locomotive": s["locomotive"],
                "out_of_spec_streak": s["out_of_spec_streak"],
                "steaming_day_limit": s["steaming_day_limit"],
                "calendar_day_limit": s["calendar_day_limit"],
            }
            for s in states
            if s["interval_shortened"]
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Fleet summary: who is due, turnaround, findings, water, costs."""
    on = on or date.today()
    now = datetime.combine(on, datetime.min.time())
    rows = store.all("SELECT * FROM washout_jobs ORDER BY planned_at, id")
    views = [_job_view(store, r, now) for r in rows]
    by_status: dict[str, int] = {}
    for view in views:
        by_status[str(view["status"])] = by_status.get(str(view["status"]), 0) + 1
    returned = [v for v in views if v["turnaround_minutes"] is not None]
    findings = store.all("SELECT * FROM washout_findings ORDER BY id")
    tests = store.all("SELECT * FROM washout_water_tests ORDER BY tested_at, id")
    cost_totals = {kind: 0 for kind in COST_KINDS}
    for row in rows:
        summary = _costs_summary(store, int(row["id"]))
        for kind in COST_KINDS:
            cost_totals[kind] += int(summary[f"{kind}_cents"])
    total_cents = sum(cost_totals.values())
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "steam_locomotives": due["steam_locomotives"],
        "jobs": len(views),
        "live_jobs": sum(1 for v in views if v["status"] in JOB_LIVE),
        "by_status": by_status,
        "overdue_count": due["overdue_count"],
        "due_soon_count": due["due_soon_count"],
        "in_washout_count": due["in_washout_count"],
        "returned_jobs": len(returned),
        "average_turnaround_hours": (
            round(
                sum(int(v["turnaround_minutes"]) for v in returned)
                / len(returned)
                / 60,
                1,
            )
            if returned
            else None
        ),
        "steam_test_attempts": sum(int(v["steam_test_attempts"]) for v in views),
        "findings": len(findings),
        "open_critical_findings": sum(
            1 for f in findings if f["status"] == "open" and f["severity"] == "critical"
        ),
        "open_major_findings": sum(
            1 for f in findings if f["status"] == "open" and f["severity"] == "major"
        ),
        "water_tests": len(tests),
        "water_tests_out_of_spec": sum(
            1 for t in tests if t["verdict"] == "out_of_spec"
        ),
        "treatment_dose_kg": sum(int(t["dose_g"]) for t in tests) / 1000,
        "costs_by_kind_cents": cost_totals,
        "cost_total_cents": total_cents,
        "cost_total": format_money(total_cents),
        "due": due,
    }
