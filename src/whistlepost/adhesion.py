"""Low-adhesion / leaf-fall management: keeping trains moving.

Autumn leaf mulch, frost, grease and dew can leave the railhead so
slippery that a train slips starting away or slides past its stopping
point.  This module is the railway's answer, end to end.  A driver or
signalman reports poor adhesion on a section -- the railhead
condition, how bad it is, whether the train slipped, slid or both,
and by how many metres a slide overran the intended stop.  Operations
assess the report and decide whether a temporary speed restriction is
needed; a restriction caps speed below the line speed (and below a
ceiling set by the severity) for a stated window, and two live
restrictions may never quietly overlap on one section: a new one that
overlaps must explicitly supersede the old, which stays on record as
superseded rather than being edited away.

The cure is a sandite/railhead treatment run.  Planning one is gated
three ways: the locomotive must be fit on the day and free of
blocking defects, its sanders must have passed a check within the
previous seven days (a failed or stale check, or sand below a quarter
full, blocks the run and flags the engine), and the driver must hold
route knowledge of the section in date -- a steam engine needs a
fireman too.  The gel quantity is not guessed: it is derived from
the section length and an application rate in millilitres per hundred
metres, rounded up, and the completed run is costed exactly from the
gel actually used and the locomotive minutes at snapshotted rates,
in integer cents.  A retest run or inspection then verifies the
railhead; only a pass, after a completed treatment where a
restriction was imposed, clears the report and lifts the restriction.
A failed retest sends the report back to restricted for another run.

Delay attribution is its own record -- which service lost how many
minutes on which section to which adhesion cause -- so totals per
section and per season, and the worst-section ranking, survive the
report that caused them.  Moments are naive local datetimes stored
as ISO text to the minute, so restriction windows, sander-check age
and overdue-treatment checks are exact.  Money is integer cents, gel
integer millilitres, speeds integer km/h like the rest of the line.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from . import identifiers
from .crew import get_person, require_competency
from .errors import ConflictError, FitnessError, ValidationError
from .line import get_section, sections_between
from .mutations import check_transition, require_actor
from .stock import get_locomotive, locomotive_fitness, open_blocking_defects
from .store import Store, get_record, next_code, now_iso
from .trains import get_service
from .values import format_money, require_choice, require_int_range

CONDITIONS = ("leaf_mulch", "frost", "grease", "dew", "ice", "drizzle")
SEVERITIES = ("minor", "moderate", "severe")
EFFECTS = ("wheelslip", "wheelslide", "both", "none")
REPORT_STATUSES: dict[str, tuple[str, ...]] = {
    "reported": ("assessed", "cancelled"),
    "assessed": ("restricted", "cleared", "cancelled"),
    "restricted": ("treated",),
    "treated": ("restricted", "cleared"),
    "cleared": ("closed",),
    "closed": (),
    "cancelled": (),
}
REPORT_LIVE = ("reported", "assessed", "restricted", "treated")
RESTRICTION_STATUSES = ("active", "superseded", "lifted")
TREATMENT_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
RETEST_KINDS = ("retest_run", "inspection")
DELAY_CAUSES = (
    "wheelslip",
    "wheelslide",
    "cautious_running",
    "restriction",
    "treatment_possession",
)
NOZZLE_TESTS = ("pass", "fail")
SEASONS = ("leaf_fall", "winter", "spring", "summer")
# A restriction may never authorise more than this, however fast the
# line itself is; the worse the report, the slower the railway goes.
SEVERITY_SPEED_CAPS_KMH = {"minor": 30, "moderate": 20, "severe": 10}
ASSESSOR_ROLES = ("station_master", "signalman")
RETEST_ROLES = ("driver", "signalman", "station_master")
SANDER_CHECKER_ROLES = ("fitter", "driver", "station_master")
SANDER_CHECK_MAX_AGE_DAYS = 7
SAND_MINIMUM_PCT = 25
DEFAULT_GEL_RATE_ML_PER_100M = 250
DEFAULT_GEL_PRICE_CENTS_PER_LITRE = 450
DEFAULT_LOCO_RATE_CENTS_PER_HOUR = 8500
RESTRICTION_MAX_MINUTES = 7 * 24 * 60
TREATMENT_OVERDUE_HOURS = 12
ASSESSMENT_DUE_MINUTES = 60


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


def _ceil_div(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


def season_of(day: date) -> str:
    """The adhesion season a date falls in (leaf-fall is Sep-Nov)."""
    if day.month in (9, 10, 11):
        return "leaf_fall"
    if day.month in (12, 1, 2):
        return "winter"
    if day.month in (3, 4, 5):
        return "spring"
    return "summer"


def planned_gel_ml(section_length_m: int, rate_ml_per_100m: int) -> int:
    """Gel for one pass: length times rate, rounded up to whole ml."""
    return _ceil_div(section_length_m * rate_ml_per_100m, 100)


def gel_cost_cents(gel_used_ml: int, price_cents_per_litre: int) -> int:
    """Exact gel cost, rounded up to the cent, never estimated."""
    return _ceil_div(gel_used_ml * price_cents_per_litre, 1000)


def loco_cost_cents(duration_minutes: int, rate_cents_per_hour: int) -> int:
    """Exact locomotive-time cost, rounded up to the cent."""
    return _ceil_div(duration_minutes * rate_cents_per_hour, 60)


def get_report(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "adhesion_reports", ref, "adhesion report")


def get_restriction(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "adhesion_restrictions", ref, "adhesion restriction")


def get_treatment(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "adhesion_treatments", ref, "adhesion treatment")


def get_sander_check(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "adhesion_sander_checks", ref, "sander check")


def _rows(
    store: Store, table: str, column: str, key: int, order: str
) -> list[dict[str, Any]]:
    # Table, column and order come only from closed literals at the
    # call sites; the allowlist check fails loudly if that changes.
    safe_table = identifiers.table(table)
    safe_column = identifiers.column(column)
    safe_order = ", ".join(identifiers.column(c.strip()) for c in order.split(","))
    return store.all(
        f"SELECT * FROM {safe_table} WHERE {safe_column} = ?"  # noqa: S608
        f" ORDER BY {safe_order}",
        (key,),
    )


def _restrictions(store: Store, report_id: int) -> list[dict[str, Any]]:
    return _rows(store, "adhesion_restrictions", "report_id", report_id, "id")


def _treatments(store: Store, report_id: int) -> list[dict[str, Any]]:
    return _rows(store, "adhesion_treatments", "report_id", report_id, "id")


def _delays(store: Store, report_id: int) -> list[dict[str, Any]]:
    return _rows(store, "adhesion_delays", "report_id", report_id, "recorded_at, id")


def _active_restrictions(store: Store, section_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM adhesion_restrictions WHERE section_id = ?"
        " AND status = 'active' ORDER BY valid_from, id",
        (section_id,),
    )


def _person_code(store: Store, person_id: Any) -> str | None:
    if person_id is None:
        return None
    return str(get_person(store, int(person_id))["code"])


def _loco_number(store: Store, loco_id: Any) -> str | None:
    if loco_id is None:
        return None
    return str(get_locomotive(store, int(loco_id))["number"])


def _require_competency_any(
    store: Store,
    person: dict[str, Any],
    roles: tuple[str, ...],
    on: date,
    what: str,
) -> str:
    for role in roles:
        try:
            require_competency(store, person, role, on)
        except ConflictError:
            continue
        return role
    raise ConflictError(
        f"{person['code']} holds none of {', '.join(roles)} in date;"
        f" {what} needs one of those"
    )


def _require_route_knowledge(
    store: Store, person: dict[str, Any], section: dict[str, Any], on: date
) -> None:
    knowledge = store.one(
        "SELECT expires_on FROM route_knowledge"
        " WHERE person_id = ? AND section_id = ?",
        (person["id"], section["id"]),
    )
    if knowledge is None or str(knowledge["expires_on"]) < on.isoformat():
        raise ConflictError(
            f"{person['code']} holds no route knowledge in date for"
            f" section {section['code']}"
        )


def _latest_sander_check(
    store: Store, loco_id: int, at: datetime
) -> dict[str, Any] | None:
    """The newest sander check at or before ``at`` for a locomotive."""
    return store.one(
        "SELECT * FROM adhesion_sander_checks WHERE locomotive_id = ?"
        " AND checked_at <= ? ORDER BY checked_at DESC, id DESC LIMIT 1",
        (loco_id, format_moment(at)),
    )


def _sander_problems(
    store: Store, loco: dict[str, Any], at: datetime
) -> tuple[dict[str, Any] | None, list[str]]:
    """Why this engine's sanders may not be trusted at ``at``."""
    check = _latest_sander_check(store, int(loco["id"]), at)
    if check is None:
        return None, [f"locomotive {loco['number']} has no sander check on record"]
    problems: list[str] = []
    age_days = (at.date() - _moment(check["checked_at"]).date()).days
    if check["result"] != "passed":
        problems.append(
            f"latest sander check {check['code']} failed"
            f" {check['checked_at']} (nozzle {check['nozzle_test']},"
            f" sand {check['sand_level_pct_after']}%)"
        )
    if age_days > SANDER_CHECK_MAX_AGE_DAYS:
        problems.append(
            f"sander check {check['code']} is {age_days} days old;"
            f" a treatment run needs one within"
            f" {SANDER_CHECK_MAX_AGE_DAYS} days"
        )
    if int(check["sand_level_pct_after"]) < SAND_MINIMUM_PCT:
        problems.append(
            f"sand is {check['sand_level_pct_after']}% full, below the"
            f" {SAND_MINIMUM_PCT}% minimum for a treatment run"
        )
    return check, problems


def _restriction_in_force(row: dict[str, Any], at: datetime) -> bool:
    return row["status"] == "active" and _moment(row["valid_from"]) <= at < _moment(
        row["valid_until"]
    )


def _restriction_view(
    store: Store, row: dict[str, Any], now: datetime
) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "report": get_report(store, int(row["report_id"]))["code"],
        "section": get_section(store, int(row["section_id"]))["code"],
        "max_speed_kmh": row["max_speed_kmh"],
        "line_speed_kmh": row["line_speed_kmh"],
        "imposed_at": row["imposed_at"],
        "imposed_by": _person_code(store, row["imposed_by_id"]),
        "valid_from": row["valid_from"],
        "valid_until": row["valid_until"],
        "lifted_at": row["lifted_at"],
        "lifted_by": _person_code(store, row["lifted_by_id"]),
        "superseded_at": row["superseded_at"],
        "status": row["status"],
        "in_force": _restriction_in_force(row, now),
        "expired": row["status"] == "active" and _moment(row["valid_until"]) <= now,
        "minutes_remaining": (
            _minutes_between(now, row["valid_until"])
            if _restriction_in_force(row, now)
            else None
        ),
        "notes": row["notes"] or None,
    }


def _treatment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "report": get_report(store, int(row["report_id"]))["code"],
        "section": get_section(store, int(row["section_id"]))["code"],
        "locomotive": _loco_number(store, row["locomotive_id"]),
        "driver": _person_code(store, row["driver_id"]),
        "fireman": _person_code(store, row["fireman_id"]),
        "planned_at": row["planned_at"],
        "completed_at": row["completed_at"],
        "cancelled_at": row["cancelled_at"],
        "cancel_reason": row["cancel_reason"] or None,
        "status": row["status"],
        "section_length_m": row["section_length_m"],
        "gel_rate_ml_per_100m": row["gel_rate_ml_per_100m"],
        "planned_gel_ml": row["planned_gel_ml"],
        "gel_used_ml": row["gel_used_ml"],
        "duration_minutes": row["duration_minutes"],
        "gel_price_cents_per_litre": row["gel_price_cents_per_litre"],
        "loco_rate_cents_per_hour": row["loco_rate_cents_per_hour"],
        "gel_cost_cents": row["gel_cost_cents"],
        "loco_cost_cents": row["loco_cost_cents"],
        "total_cost_cents": row["total_cost_cents"],
        "total_cost": (
            format_money(int(row["total_cost_cents"]))
            if row["total_cost_cents"] is not None
            else None
        ),
        "sander_check": (
            get_sander_check(store, int(row["sander_check_id"]))["code"]
            if row["sander_check_id"] is not None
            else None
        ),
        "notes": row["notes"] or None,
    }


def _sander_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": _loco_number(store, row["locomotive_id"]),
        "checked_by": _person_code(store, row["checked_by_id"]),
        "checked_at": row["checked_at"],
        "sand_level_pct_before": row["sand_level_pct_before"],
        "sand_level_pct_after": row["sand_level_pct_after"],
        "nozzle_test": row["nozzle_test"],
        "refilled_kg": row["refilled_kg"],
        "result": row["result"],
        "notes": row["notes"] or None,
    }


def _delay_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    service = get_service(store, int(row["service_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "report": (
            get_report(store, int(row["report_id"]))["code"]
            if row["report_id"] is not None
            else None
        ),
        "section": get_section(store, int(row["section_id"]))["code"],
        "service": service["code"],
        "service_date": service["service_date"],
        "delay_minutes": row["delay_minutes"],
        "cause": row["cause"],
        "season": season_of(_moment(row["recorded_at"]).date()),
        "recorded_at": row["recorded_at"],
        "recorded_by": _person_code(store, row["recorded_by_id"]),
        "notes": row["notes"] or None,
    }


def _treatment_summary(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    treatments = _treatments(store, int(row["id"]))
    completed = [t for t in treatments if t["status"] == "completed"]
    return {
        "planned": sum(1 for t in treatments if t["status"] == "planned"),
        "completed": len(completed),
        "cancelled": sum(1 for t in treatments if t["status"] == "cancelled"),
        "gel_used_ml": sum(int(t["gel_used_ml"] or 0) for t in completed),
        "total_cost_cents": sum(int(t["total_cost_cents"] or 0) for t in completed),
        "total_cost": format_money(
            sum(int(t["total_cost_cents"] or 0) for t in completed)
        ),
        "last_completed_at": (
            max(str(t["completed_at"]) for t in completed) if completed else None
        ),
    }


def _overdue_treatment(
    store: Store, row: dict[str, Any], now: datetime
) -> dict[str, Any]:
    """A live restriction older than the limit with no cure completed.

    The clock runs from the earliest still-active restriction on the
    report; a completed treatment after that moment answers it.
    """
    active = [
        r for r in _restrictions(store, int(row["id"])) if r["status"] == "active"
    ]
    if row["status"] not in ("restricted", "treated") or not active:
        return {"overdue": False, "restriction_age_minutes": None}
    since = min(str(r["valid_from"]) for r in active)
    age = _minutes_between(since, now)
    cured = any(
        t["status"] == "completed" and str(t["completed_at"]) >= since
        for t in _treatments(store, int(row["id"]))
    )
    return {
        "overdue": bool(not cured and age > TREATMENT_OVERDUE_HOURS * 60),
        "restriction_age_minutes": age,
        "overdue_after_hours": TREATMENT_OVERDUE_HOURS,
        "treatment_completed_since_restriction": cured,
    }


def _compliance(store: Store, row: dict[str, Any], now: datetime) -> dict[str, Any]:
    problems: list[str] = []
    active = [
        r for r in _restrictions(store, int(row["id"])) if r["status"] == "active"
    ]
    in_force = [r for r in active if _restriction_in_force(r, now)]
    expired = [r for r in active if _moment(r["valid_until"]) <= now]
    overdue = _overdue_treatment(store, row, now)
    if row["status"] == "reported" and (
        _minutes_between(row["reported_at"], now) > ASSESSMENT_DUE_MINUTES
    ):
        problems.append(
            f"unassessed for {_minutes_between(row['reported_at'], now)}"
            f" minutes (due within {ASSESSMENT_DUE_MINUTES})"
        )
    if row["status"] in ("restricted", "treated") and not in_force:
        if expired:
            problems.append(
                "restriction "
                + ", ".join(str(r["code"]) for r in expired)
                + " has expired but was never lifted or renewed"
            )
        elif not active:
            problems.append("report is restricted with no active restriction")
    if overdue["overdue"]:
        problems.append(
            f"restriction in force {overdue['restriction_age_minutes']}"
            " minutes with no completed treatment"
        )
    if row["status"] in ("cleared", "closed") and active:
        problems.append(
            "cleared with restriction still active: "
            + ", ".join(str(r["code"]) for r in active)
        )
    planned = [
        t for t in _treatments(store, int(row["id"])) if t["status"] == "planned"
    ]
    if row["status"] in ("closed", "cancelled") and planned:
        problems.append("treatment still planned on a finished report")
    return {
        "compliant": not problems,
        "problems": problems,
        "restriction_in_force": bool(in_force),
        "active_restrictions": [r["code"] for r in active],
        "treatment_overdue": bool(overdue["overdue"]),
        "retest_passed": row["last_retest_passed"] == 1,
    }


def _report_view(store: Store, row: dict[str, Any], now: datetime) -> dict[str, Any]:
    section = get_section(store, int(row["section_id"]))
    service = (
        get_service(store, int(row["service_id"]))
        if row["service_id"] is not None
        else None
    )
    restrictions = _restrictions(store, int(row["id"]))
    active = [r for r in restrictions if r["status"] == "active"]
    in_force = [r for r in active if _restriction_in_force(r, now)]
    delays = _delays(store, int(row["id"]))
    end = row["closed_at"] or row["cancelled_at"] or row["cleared_at"]
    return {
        "id": row["id"],
        "code": row["code"],
        "section": section["code"],
        "line_speed_kmh": section["speed_limit_kmh"],
        "service": service["code"] if service else None,
        "service_date": service["service_date"] if service else None,
        "reported_by": _person_code(store, row["reported_by_id"]),
        "reported_at": row["reported_at"],
        "condition": row["condition"],
        "severity": row["severity"],
        "effect": row["effect"],
        "chainage_m": row["chainage_m"],
        "overrun_m": row["overrun_m"],
        "description": row["description"] or None,
        "status": row["status"],
        "season": season_of(_moment(row["reported_at"]).date()),
        "assessed_at": row["assessed_at"],
        "assessed_by": _person_code(store, row["assessed_by_id"]),
        "assessment_notes": row["assessment_notes"] or None,
        "restriction_required": (
            bool(row["restriction_required"])
            if row["restriction_required"] is not None
            else None
        ),
        "recommended_max_kmh": row["recommended_max_kmh"],
        "severity_cap_kmh": SEVERITY_SPEED_CAPS_KMH[str(row["severity"])],
        "active_restriction": (
            _restriction_view(store, in_force[0], now) if in_force else None
        ),
        "restrictions": len(restrictions),
        "treatments": _treatment_summary(store, row),
        "delay_minutes": sum(int(d["delay_minutes"]) for d in delays),
        "delay_rows": len(delays),
        "last_retest_at": row["last_retest_at"],
        "last_retest_by": _person_code(store, row["last_retest_by_id"]),
        "last_retest_kind": row["last_retest_kind"],
        "last_retest_passed": (
            bool(row["last_retest_passed"])
            if row["last_retest_passed"] is not None
            else None
        ),
        "retest_count": row["retest_count"],
        "cleared_at": row["cleared_at"],
        "closed_at": row["closed_at"],
        "cancelled_at": row["cancelled_at"],
        "cancel_reason": row["cancel_reason"] or None,
        "elapsed_minutes": _minutes_between(row["reported_at"], end or now),
        "minutes_to_assess": (
            _minutes_between(row["reported_at"], row["assessed_at"])
            if row["assessed_at"]
            else None
        ),
        "minutes_to_clear": (
            _minutes_between(row["reported_at"], row["cleared_at"])
            if row["cleared_at"]
            else None
        ),
        "overdue_treatment": _overdue_treatment(store, row, now),
        "compliance": _compliance(store, row, now),
    }


def _finish(
    store: Store,
    actor: str,
    action: str,
    report_id: int,
    details: dict[str, Any],
    now: datetime,
) -> dict[str, Any]:
    """Audit an adhesion mutation and return the report's fresh view."""
    store.audit(actor, action, "adhesion_report", report_id, details)
    return _report_view(store, get_report(store, report_id), now)


def _require_moment_order(
    row: dict[str, Any], at: datetime, after: Any, what: str
) -> None:
    if at < _moment(row["reported_at"]):
        raise ValidationError(
            f"{what} at {format_moment(at)} is before the report was"
            f" made {row['reported_at']}"
        )
    if after is not None and at < _moment(after):
        raise ValidationError(f"{what} at {format_moment(at)} is before {after}")


def report_adhesion(
    store: Store,
    actor: str | None,
    *,
    section_ref: str | int,
    condition: str,
    severity: str,
    effect: str = "none",
    service_ref: str | int | None = None,
    reported_by_ref: str | int | None = None,
    chainage_m: int | None = None,
    overrun_m: int = 0,
    description: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Poor adhesion reported on a section; open the incident.

    A slide must say how far it overran, and an overrun belongs to a
    slide: the two facts are refused apart.  A named service must
    actually run over the section on the day reported, so a report
    cannot be pinned to a train that was never there.
    """
    actor = require_actor(actor)
    at = _now(at)
    condition = require_choice(condition, CONDITIONS, "condition")
    severity = require_choice(severity, SEVERITIES, "severity")
    effect = require_choice(effect, EFFECTS, "effect")
    require_int_range(overrun_m, what="overrun_m", low=0, high=10_000)
    if chainage_m is not None:
        require_int_range(chainage_m, what="chainage_m", low=0, high=100_000)
    if effect in ("wheelslide", "both") and overrun_m == 0:
        raise ValidationError(
            "a wheelslide report must state the stopping-distance" " overrun in metres"
        )
    if effect not in ("wheelslide", "both") and overrun_m:
        raise ValidationError(
            "an overrun belongs to a wheelslide; effect" f" {effect} cannot carry one"
        )
    with store.write():
        section = get_section(store, section_ref)
        if section["status"] == "closed":
            raise ConflictError(
                f"section {section['code']} is closed; no train is"
                " running over it to find poor adhesion"
            )
        if chainage_m is not None and chainage_m > int(section["length_m"]):
            raise ValidationError(
                f"chainage {chainage_m}m is beyond section"
                f" {section['code']}, which is {section['length_m']}m long"
            )
        service_id = None
        if service_ref is not None:
            service = get_service(store, service_ref, on=at.date())
            route = sections_between(
                store,
                int(service["from_station_id"]),
                int(service["to_station_id"]),
            )
            if int(section["id"]) not in [int(s["id"]) for s in route]:
                raise ValidationError(
                    f"section {section['code']} is not on the route of"
                    f" service {service['code']}"
                )
            service_id = int(service["id"])
        reported_by_id = None
        if reported_by_ref is not None:
            reporter = get_person(store, reported_by_ref)
            _require_competency_any(
                store,
                reporter,
                ("driver", "signalman", "guard", "station_master"),
                at.date(),
                "reporting poor adhesion",
            )
            reported_by_id = int(reporter["id"])
        code = next_code(store, "adhesion_reports", "ADH")
        report_id = store.execute(
            "INSERT INTO adhesion_reports (code, section_id, service_id,"
            " reported_by_id, reported_at, condition, severity, effect,"
            " chainage_m, overrun_m, description, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reported', ?)",
            (
                code,
                section["id"],
                service_id,
                reported_by_id,
                format_moment(at),
                condition,
                severity,
                effect,
                chainage_m,
                overrun_m,
                description.strip(),
                now_iso(),
            ),
        )
        return _finish(
            store,
            actor,
            "adhesion.report",
            report_id,
            {
                "code": code,
                "section": section["code"],
                "condition": condition,
                "severity": severity,
            },
            at,
        )


def assess(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    assessed_by_ref: str | int,
    restriction_required: bool = True,
    recommended_max_kmh: int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Operations assess the report and decide on a restriction.

    A recommended ceiling, when given, binds the restriction that
    follows and may not exceed the severity cap; recommending one
    while deciding no restriction is needed is refused as incoherent.
    """
    actor = require_actor(actor)
    at = _now(at)
    if recommended_max_kmh is not None:
        require_int_range(
            recommended_max_kmh, what="recommended max km/h", low=5, high=160
        )
        if not restriction_required:
            raise ValidationError(
                "a recommended ceiling belongs to a restriction;"
                " do not give one when none is required"
            )
    with store.write():
        row = get_report(store, ref)
        check_transition("adhesion report", row["status"], "assessed", REPORT_STATUSES)
        _require_moment_order(row, at, None, "assessment")
        assessor = get_person(store, assessed_by_ref)
        _require_competency_any(
            store, assessor, ASSESSOR_ROLES, at.date(), "assessment"
        )
        section = get_section(store, int(row["section_id"]))
        cap = SEVERITY_SPEED_CAPS_KMH[str(row["severity"])]
        if recommended_max_kmh is not None:
            if recommended_max_kmh >= int(section["speed_limit_kmh"]):
                raise ValidationError(
                    f"recommended {recommended_max_kmh}km/h is not below"
                    f" the {section['speed_limit_kmh']}km/h line speed"
                    f" on {section['code']}"
                )
            if recommended_max_kmh > cap:
                raise ValidationError(
                    f"a {row['severity']} report caps speed at {cap}km/h;"
                    f" {recommended_max_kmh}km/h is above that ceiling"
                )
        store.execute(
            "UPDATE adhesion_reports SET status = 'assessed',"
            " assessed_at = ?, assessed_by_id = ?, assessment_notes = ?,"
            " restriction_required = ?, recommended_max_kmh = ?"
            " WHERE id = ?",
            (
                format_moment(at),
                assessor["id"],
                notes.strip(),
                1 if restriction_required else 0,
                recommended_max_kmh,
                row["id"],
            ),
        )
        return _finish(
            store,
            actor,
            "adhesion.assess",
            int(row["id"]),
            {
                "code": row["code"],
                "by": assessor["code"],
                "restriction_required": restriction_required,
            },
            at,
        )


def impose_restriction(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    imposed_by_ref: str | int,
    max_speed_kmh: int,
    valid_minutes: int = 12 * 60,
    valid_from: datetime | None = None,
    supersede: bool = False,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Impose (or renew) a temporary speed restriction on the section.

    The cap must sit below the line speed, at or below the severity
    ceiling and any assessed recommendation.  Windows are half-open
    [valid_from, valid_until): a restriction starting the minute
    another ends does not overlap it.  An overlapping live restriction
    on the same section -- from this report or any other -- is a
    conflict unless ``supersede`` is explicit, in which case each
    overlapped restriction is marked superseded, never edited.
    Renewing after a failed retest, or extending a restriction that
    is about to expire, is this same command with ``supersede``.
    """
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(max_speed_kmh, what="max speed km/h", low=5, high=160)
    require_int_range(
        valid_minutes, what="valid minutes", low=15, high=RESTRICTION_MAX_MINUTES
    )
    valid_from = valid_from or at
    valid_until = valid_from + timedelta(minutes=valid_minutes)
    with store.write():
        row = get_report(store, ref)
        if row["status"] not in ("assessed", "restricted", "treated"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; a restriction is"
                " imposed once assessed and before clearance"
            )
        if not row["restriction_required"]:
            raise ConflictError(f"{row['code']} was assessed as needing no restriction")
        _require_moment_order(row, at, row["assessed_at"], "restriction")
        if valid_from < at:
            raise ValidationError(
                f"restriction valid from {format_moment(valid_from)}"
                f" is before it is imposed {format_moment(at)}"
            )
        section = get_section(store, int(row["section_id"]))
        line_speed = int(section["speed_limit_kmh"])
        if max_speed_kmh >= line_speed:
            raise ValidationError(
                f"{max_speed_kmh}km/h is not a restriction on"
                f" {section['code']}, whose line speed is {line_speed}km/h"
            )
        cap = SEVERITY_SPEED_CAPS_KMH[str(row["severity"])]
        if max_speed_kmh > cap:
            raise ValidationError(
                f"a {row['severity']} report caps speed at {cap}km/h;"
                f" {max_speed_kmh}km/h is above that ceiling"
            )
        recommended = row["recommended_max_kmh"]
        if recommended is not None and max_speed_kmh > int(recommended):
            raise ValidationError(
                f"assessment recommended at most {recommended}km/h;"
                f" {max_speed_kmh}km/h exceeds it"
            )
        imposer = get_person(store, imposed_by_ref)
        _require_competency_any(
            store, imposer, ASSESSOR_ROLES, at.date(), "imposing a restriction"
        )
        overlapping = [
            r
            for r in _active_restrictions(store, int(section["id"]))
            if _moment(r["valid_from"]) < valid_until
            and valid_from < _moment(r["valid_until"])
        ]
        if overlapping and not supersede:
            codes = ", ".join(str(r["code"]) for r in overlapping)
            raise ConflictError(
                f"section {section['code']} already has live"
                f" restriction {codes} overlapping"
                f" {format_moment(valid_from)} to"
                f" {format_moment(valid_until)}; supersede it"
                " explicitly to replace it"
            )
        for old in overlapping:
            store.execute(
                "UPDATE adhesion_restrictions SET status = 'superseded',"
                " superseded_at = ? WHERE id = ?",
                (format_moment(at), old["id"]),
            )
        code = next_code(store, "adhesion_restrictions", "ADHR")
        restriction_id = store.execute(
            "INSERT INTO adhesion_restrictions (code, report_id,"
            " section_id, max_speed_kmh, line_speed_kmh, imposed_at,"
            " imposed_by_id, valid_from, valid_until, status, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active',"
            " ?, ?)",
            (
                code,
                row["id"],
                section["id"],
                max_speed_kmh,
                line_speed,
                format_moment(at),
                imposer["id"],
                format_moment(valid_from),
                format_moment(valid_until),
                notes.strip(),
                now_iso(),
            ),
        )
        if row["status"] == "assessed":
            check_transition(
                "adhesion report", row["status"], "restricted", REPORT_STATUSES
            )
            store.execute(
                "UPDATE adhesion_reports SET status = 'restricted'" " WHERE id = ?",
                (row["id"],),
            )
        view = _finish(
            store,
            actor,
            "adhesion.restrict",
            int(row["id"]),
            {
                "code": row["code"],
                "restriction": code,
                "max_speed_kmh": max_speed_kmh,
                "superseded": [r["code"] for r in overlapping],
            },
            at,
        )
        view["imposed_restriction"] = _restriction_view(
            store, get_restriction(store, restriction_id), at
        )
        return view


def record_sander_check(
    store: Store,
    actor: str | None,
    *,
    locomotive_ref: str | int,
    checked_by_ref: str | int,
    sand_level_pct_before: int,
    nozzle_test: str,
    refilled_kg: int = 0,
    sand_level_pct_after: int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Check an engine's sanders: level, nozzle test, any refill.

    The result is derived, never asserted: passed means the nozzles
    blew clear and the boxes are at least a quarter full afterwards.
    A refill that does not raise the level (short of already full),
    or a level that falls during the check, is refused as a
    recording error.  One check per engine per minute.
    """
    actor = require_actor(actor)
    at = _now(at)
    nozzle_test = require_choice(nozzle_test, NOZZLE_TESTS, "nozzle test")
    require_int_range(
        sand_level_pct_before, what="sand level before %", low=0, high=100
    )
    require_int_range(refilled_kg, what="refilled kg", low=0, high=10_000)
    after = (
        sand_level_pct_before if sand_level_pct_after is None else sand_level_pct_after
    )
    require_int_range(after, what="sand level after %", low=0, high=100)
    if after < sand_level_pct_before:
        raise ValidationError(
            f"sand level fell from {sand_level_pct_before}% to {after}%"
            " during the check"
        )
    if refilled_kg and after == sand_level_pct_before and after < 100:
        raise ValidationError(
            f"{refilled_kg}kg refilled but the level stayed at {after}%"
        )
    if after > sand_level_pct_before and not refilled_kg:
        raise ValidationError(
            "sand level rose with no refill recorded; state the kg added"
        )
    result = (
        "passed" if nozzle_test == "pass" and after >= SAND_MINIMUM_PCT else "failed"
    )
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        checker = get_person(store, checked_by_ref)
        _require_competency_any(
            store, checker, SANDER_CHECKER_ROLES, at.date(), "a sander check"
        )
        duplicate = store.one(
            "SELECT code FROM adhesion_sander_checks"
            " WHERE locomotive_id = ? AND checked_at = ?",
            (loco["id"], format_moment(at)),
        )
        if duplicate is not None:
            raise ConflictError(
                f"locomotive {loco['number']} already has sander check"
                f" {duplicate['code']} at {format_moment(at)}"
            )
        code = next_code(store, "adhesion_sander_checks", "ADHS")
        check_id = store.execute(
            "INSERT INTO adhesion_sander_checks (code, locomotive_id,"
            " checked_by_id, checked_at, sand_level_pct_before,"
            " sand_level_pct_after, nozzle_test, refilled_kg, result,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                loco["id"],
                checker["id"],
                format_moment(at),
                sand_level_pct_before,
                after,
                nozzle_test,
                refilled_kg,
                result,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "adhesion.sander_check",
            "locomotive",
            int(loco["id"]),
            {"check": code, "result": result, "sand_level_pct_after": after},
        )
        return _sander_view(store, get_sander_check(store, check_id))


def sander_status(
    store: Store, locomotive_ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    """Whether an engine's sanders may be trusted for a treatment run."""
    now = _now(now)
    loco = get_locomotive(store, locomotive_ref)
    check, problems = _sander_problems(store, loco, now)
    return {
        "locomotive": loco["number"],
        "at": format_moment(now),
        "ready": not problems,
        "problems": problems,
        "latest_check": _sander_view(store, check) if check else None,
        "check_age_days": (
            (now.date() - _moment(check["checked_at"]).date()).days if check else None
        ),
        "max_age_days": SANDER_CHECK_MAX_AGE_DAYS,
        "minimum_sand_pct": SAND_MINIMUM_PCT,
    }


def _require_treatment_crew_and_engine(
    store: Store,
    row: dict[str, Any],
    section: dict[str, Any],
    loco: dict[str, Any],
    driver: dict[str, Any],
    fireman_ref: str | int | None,
    at: datetime,
) -> tuple[int, int | None]:
    """Fitness, defects, sanders and crew gates for a treatment run.

    Returns (sander_check_id, fireman_id).  Shared by planning and
    completion so an engine that goes unfit, or whose sander check
    goes stale, between the two is caught at completion too.
    """
    problems = locomotive_fitness(loco, at.date())
    problems.extend(
        f"open {d['severity']} defect: {d['title']}"
        for d in open_blocking_defects(store, "locomotive", int(loco["id"]))
    )
    check, sander_problems = _sander_problems(store, loco, at)
    problems.extend(sander_problems)
    if problems:
        raise FitnessError(
            f"locomotive {loco['number']} cannot run the treatment"
            f" for {row['code']}: {'; '.join(problems)}"
        )
    require_competency(store, driver, "driver", at.date())
    _require_route_knowledge(store, driver, section, at.date())
    fireman_id = None
    if loco["kind"] == "steam" and fireman_ref is None:
        raise ValidationError(
            f"steam locomotive {loco['number']} needs a fireman"
            " for the treatment run"
        )
    if fireman_ref is not None:
        fireman = get_person(store, fireman_ref)
        if int(fireman["id"]) == int(driver["id"]):
            raise ValidationError("driver and fireman are the same person")
        require_competency(store, fireman, "fireman", at.date())
        fireman_id = int(fireman["id"])
    if check is None:  # unreachable: no problems means a passing check
        raise FitnessError(f"locomotive {loco['number']} has no sander check")
    return int(check["id"]), fireman_id


def plan_treatment(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    locomotive_ref: str | int,
    driver_ref: str | int,
    planned_at: datetime,
    fireman_ref: str | int | None = None,
    gel_rate_ml_per_100m: int = DEFAULT_GEL_RATE_ML_PER_100M,
    gel_price_cents_per_litre: int = DEFAULT_GEL_PRICE_CENTS_PER_LITRE,
    loco_rate_cents_per_hour: int = DEFAULT_LOCO_RATE_CENTS_PER_HOUR,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Plan a sandite/railhead treatment run over the section.

    Only a restricted (or treated-but-failed-retest) report gets a
    run, one planned run per report and per locomotive.  Gel is
    derived from section length and application rate; the price and
    locomotive rates are snapshotted so completion costing cannot
    drift.  All engine/sander/crew gates are checked against the
    planned moment, not the moment of planning.
    """
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(
        gel_rate_ml_per_100m, what="gel rate ml per 100m", low=1, high=5000
    )
    require_int_range(
        gel_price_cents_per_litre,
        what="gel price cents per litre",
        low=0,
        high=1_000_000,
    )
    require_int_range(
        loco_rate_cents_per_hour,
        what="loco rate cents per hour",
        low=0,
        high=10_000_000,
    )
    with store.write():
        row = get_report(store, ref)
        if row["status"] not in ("restricted", "treated"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; a treatment run"
                " answers a restriction in force"
            )
        _require_moment_order(row, at, row["assessed_at"], "treatment planning")
        if planned_at < at:
            raise ValidationError(
                f"treatment planned for {format_moment(planned_at)}"
                f" is in the past at {format_moment(at)}"
            )
        section = get_section(store, int(row["section_id"]))
        loco = get_locomotive(store, locomotive_ref)
        driver = get_person(store, driver_ref)
        check_id, fireman_id = _require_treatment_crew_and_engine(
            store, row, section, loco, driver, fireman_ref, planned_at
        )
        planned_for_report = store.one(
            "SELECT code FROM adhesion_treatments WHERE report_id = ?"
            " AND status = 'planned'",
            (row["id"],),
        )
        if planned_for_report is not None:
            raise ConflictError(
                f"{row['code']} already has planned treatment"
                f" {planned_for_report['code']}"
            )
        planned_for_loco = store.one(
            "SELECT code FROM adhesion_treatments WHERE locomotive_id = ?"
            " AND status = 'planned'",
            (loco["id"],),
        )
        if planned_for_loco is not None:
            raise ConflictError(
                f"locomotive {loco['number']} already has planned"
                f" treatment {planned_for_loco['code']}"
            )
        gel_ml = planned_gel_ml(int(section["length_m"]), gel_rate_ml_per_100m)
        code = next_code(store, "adhesion_treatments", "ADHT")
        treatment_id = store.execute(
            "INSERT INTO adhesion_treatments (code, report_id,"
            " section_id, locomotive_id, driver_id, fireman_id,"
            " planned_at, status, section_length_m,"
            " gel_rate_ml_per_100m, planned_gel_ml,"
            " gel_price_cents_per_litre, loco_rate_cents_per_hour,"
            " sander_check_id, notes, created_at) VALUES (?, ?, ?, ?,"
            " ?, ?, ?, 'planned', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                section["id"],
                loco["id"],
                driver["id"],
                fireman_id,
                format_moment(planned_at),
                section["length_m"],
                gel_rate_ml_per_100m,
                gel_ml,
                gel_price_cents_per_litre,
                loco_rate_cents_per_hour,
                check_id,
                notes.strip(),
                now_iso(),
            ),
        )
        view = _finish(
            store,
            actor,
            "adhesion.treatment_plan",
            int(row["id"]),
            {
                "code": row["code"],
                "treatment": code,
                "locomotive": loco["number"],
                "planned_gel_ml": gel_ml,
            },
            at,
        )
        view["planned_treatment"] = _treatment_view(
            store, get_treatment(store, treatment_id)
        )
        return view


def complete_treatment(
    store: Store,
    actor: str | None,
    treatment_ref: str | int,
    *,
    duration_minutes: int,
    gel_used_ml: int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """The treatment run happened; cost it exactly and mark treated.

    Gel actually used defaults to the planned quantity but, when
    stated, must be within half to one-and-a-half times it -- outside
    that the run either missed the section or flooded it, and the
    record is refused until it is explained by replanning.  Engine,
    sander and crew gates are re-checked at completion.  Completing
    moves a restricted report to treated, awaiting its retest.
    """
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(duration_minutes, what="duration minutes", low=1, high=1440)
    if gel_used_ml is not None:
        require_int_range(gel_used_ml, what="gel used ml", low=1, high=10_000_000)
    with store.write():
        treatment = get_treatment(store, treatment_ref)
        check_transition(
            "adhesion treatment",
            treatment["status"],
            "completed",
            TREATMENT_STATUSES,
        )
        row = get_report(store, int(treatment["report_id"]))
        if row["status"] not in ("restricted", "treated"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; its treatment"
                " cannot complete now"
            )
        if at < _moment(treatment["planned_at"]):
            raise ValidationError(
                f"treatment {treatment['code']} completes"
                f" {format_moment(at)} before its planned"
                f" {treatment['planned_at']}"
            )
        used = int(treatment["planned_gel_ml"]) if gel_used_ml is None else gel_used_ml
        planned_ml = int(treatment["planned_gel_ml"])
        if used * 2 < planned_ml or used * 2 > planned_ml * 3:
            raise ValidationError(
                f"gel used {used}ml is outside half to one-and-a-half"
                f" times the planned {planned_ml}ml for"
                f" {treatment['code']}"
            )
        section = get_section(store, int(treatment["section_id"]))
        loco = get_locomotive(store, int(treatment["locomotive_id"]))
        driver = get_person(store, int(treatment["driver_id"]))
        fireman_ref = treatment["fireman_id"]
        check_id, _ = _require_treatment_crew_and_engine(
            store,
            row,
            section,
            loco,
            driver,
            int(fireman_ref) if fireman_ref is not None else None,
            at,
        )
        gel_cents = gel_cost_cents(used, int(treatment["gel_price_cents_per_litre"]))
        loco_cents = loco_cost_cents(
            duration_minutes, int(treatment["loco_rate_cents_per_hour"])
        )
        store.execute(
            "UPDATE adhesion_treatments SET status = 'completed',"
            " completed_at = ?, gel_used_ml = ?, duration_minutes = ?,"
            " gel_cost_cents = ?, loco_cost_cents = ?,"
            " total_cost_cents = ?, sander_check_id = ?, notes = ?"
            " WHERE id = ?",
            (
                format_moment(at),
                used,
                duration_minutes,
                gel_cents,
                loco_cents,
                gel_cents + loco_cents,
                check_id,
                notes.strip() or treatment["notes"],
                treatment["id"],
            ),
        )
        if row["status"] == "restricted":
            check_transition(
                "adhesion report", row["status"], "treated", REPORT_STATUSES
            )
            store.execute(
                "UPDATE adhesion_reports SET status = 'treated' WHERE id = ?",
                (row["id"],),
            )
        view = _finish(
            store,
            actor,
            "adhesion.treatment_complete",
            int(row["id"]),
            {
                "code": row["code"],
                "treatment": treatment["code"],
                "total_cost_cents": gel_cents + loco_cents,
            },
            at,
        )
        view["completed_treatment"] = _treatment_view(
            store, get_treatment(store, int(treatment["id"]))
        )
        return view


def cancel_treatment(
    store: Store,
    actor: str | None,
    treatment_ref: str | int,
    *,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Stand a planned run down; a completed run is history."""
    actor = require_actor(actor)
    at = _now(at)
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason:
        raise ValidationError("cancelling a treatment needs a reason")
    with store.write():
        treatment = get_treatment(store, treatment_ref)
        check_transition(
            "adhesion treatment",
            treatment["status"],
            "cancelled",
            TREATMENT_STATUSES,
        )
        row = get_report(store, int(treatment["report_id"]))
        store.execute(
            "UPDATE adhesion_treatments SET status = 'cancelled',"
            " cancelled_at = ?, cancel_reason = ? WHERE id = ?",
            (format_moment(at), reason, treatment["id"]),
        )
        view = _finish(
            store,
            actor,
            "adhesion.treatment_cancel",
            int(row["id"]),
            {
                "code": row["code"],
                "treatment": treatment["code"],
                "reason": reason,
            },
            at,
        )
        view["cancelled_treatment"] = _treatment_view(
            store, get_treatment(store, int(treatment["id"]))
        )
        return view


def record_retest(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    checked_by_ref: str | int,
    passed: bool,
    kind: str = "retest_run",
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Verify the railhead: a retest run or an inspection.

    Clearance is earned, not declared.  Where a restriction was
    imposed, a pass only clears after a treatment completed since
    the latest restriction began, and the pass lifts every active
    restriction on the report.  A report assessed as needing no
    restriction may clear straight from assessed.  A failure is
    recorded just as faithfully and sends a treated report back to
    restricted for another run; the restriction stays in force.
    """
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, RETEST_KINDS, "retest kind")
    with store.write():
        row = get_report(store, ref)
        if row["status"] not in ("assessed", "restricted", "treated"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; there is nothing" " to retest"
            )
        _require_moment_order(row, at, row["assessed_at"], "retest")
        checker = get_person(store, checked_by_ref)
        _require_competency_any(store, checker, RETEST_ROLES, at.date(), "a retest")
        if passed:
            if row["restriction_required"]:
                restrictions = _restrictions(store, int(row["id"]))
                if not restrictions:
                    raise ConflictError(
                        f"{row['code']} was assessed as needing a"
                        " restriction but none was imposed; impose one"
                        " before it can be cleared"
                    )
                latest_from = max(str(r["valid_from"]) for r in restrictions)
                cured = any(
                    t["status"] == "completed" and str(t["completed_at"]) >= latest_from
                    for t in _treatments(store, int(row["id"]))
                )
                if not cured:
                    raise ConflictError(
                        f"{row['code']} cannot clear: no treatment has"
                        f" completed since the restriction began"
                        f" {latest_from}"
                    )
            check_transition(
                "adhesion report", row["status"], "cleared", REPORT_STATUSES
            )
        store.execute(
            "UPDATE adhesion_reports SET last_retest_at = ?,"
            " last_retest_by_id = ?, last_retest_kind = ?,"
            " last_retest_passed = ?, retest_count = retest_count + 1,"
            " assessment_notes = CASE WHEN ? <> '' THEN ?"
            " ELSE assessment_notes END WHERE id = ?",
            (
                format_moment(at),
                checker["id"],
                kind,
                1 if passed else 0,
                notes.strip(),
                notes.strip(),
                row["id"],
            ),
        )
        lifted: list[str] = []
        if passed:
            for restriction in _restrictions(store, int(row["id"])):
                if restriction["status"] == "active":
                    store.execute(
                        "UPDATE adhesion_restrictions"
                        " SET status = 'lifted', lifted_at = ?,"
                        " lifted_by_id = ? WHERE id = ?",
                        (format_moment(at), checker["id"], restriction["id"]),
                    )
                    lifted.append(str(restriction["code"]))
            store.execute(
                "UPDATE adhesion_reports SET status = 'cleared',"
                " cleared_at = ? WHERE id = ?",
                (format_moment(at), row["id"]),
            )
        elif row["status"] == "treated":
            check_transition(
                "adhesion report", row["status"], "restricted", REPORT_STATUSES
            )
            store.execute(
                "UPDATE adhesion_reports SET status = 'restricted'" " WHERE id = ?",
                (row["id"],),
            )
        view = _finish(
            store,
            actor,
            "adhesion.retest",
            int(row["id"]),
            {
                "code": row["code"],
                "kind": kind,
                "passed": passed,
                "lifted": lifted,
            },
            at,
        )
        view["lifted_restrictions"] = lifted
        return view


def record_delay(
    store: Store,
    actor: str | None,
    *,
    section_ref: str | int,
    service_ref: str | int,
    delay_minutes: int,
    cause: str,
    report_ref: str | int | None = None,
    recorded_by_ref: str | int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Attribute delay minutes to adhesion on a section.

    One row per service per section: a second attribution for the
    same pair is a conflict to resolve, not a quiet double count.
    A named report must be on the same section, and the service must
    run over that section on the day the delay is recorded.
    """
    actor = require_actor(actor)
    at = _now(at)
    cause = require_choice(cause, DELAY_CAUSES, "delay cause")
    require_int_range(delay_minutes, what="delay minutes", low=1, high=600)
    with store.write():
        section = get_section(store, section_ref)
        service = get_service(store, service_ref, on=at.date())
        route = sections_between(
            store,
            int(service["from_station_id"]),
            int(service["to_station_id"]),
        )
        if int(section["id"]) not in [int(s["id"]) for s in route]:
            raise ValidationError(
                f"section {section['code']} is not on the route of"
                f" service {service['code']}"
            )
        report_id = None
        if report_ref is not None:
            row = get_report(store, report_ref)
            if int(row["section_id"]) != int(section["id"]):
                raise ValidationError(
                    f"report {row['code']} is on section"
                    f" {get_section(store, int(row['section_id']))['code']},"
                    f" not {section['code']}"
                )
            if row["status"] == "cancelled":
                raise ConflictError(
                    f"{row['code']} was cancelled; its delays are not"
                    " attributed after the fact"
                )
            report_id = int(row["id"])
        recorded_by_id = None
        if recorded_by_ref is not None:
            recorded_by_id = int(get_person(store, recorded_by_ref)["id"])
        duplicate = store.one(
            "SELECT code FROM adhesion_delays WHERE service_id = ?"
            " AND section_id = ?",
            (service["id"], section["id"]),
        )
        if duplicate is not None:
            raise ConflictError(
                f"service {service['code']} already has adhesion delay"
                f" {duplicate['code']} on {section['code']}"
            )
        code = next_code(store, "adhesion_delays", "ADHD")
        delay_id = store.execute(
            "INSERT INTO adhesion_delays (code, report_id, section_id,"
            " service_id, delay_minutes, cause, recorded_at,"
            " recorded_by_id, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                report_id,
                section["id"],
                service["id"],
                delay_minutes,
                cause,
                format_moment(at),
                recorded_by_id,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "adhesion.delay",
            "adhesion_report",
            report_id,
            {
                "delay": code,
                "section": section["code"],
                "service": service["code"],
                "delay_minutes": delay_minutes,
                "cause": cause,
            },
        )
        delay_row = store.one("SELECT * FROM adhesion_delays WHERE id = ?", (delay_id,))
        return _delay_view(store, delay_row or {})


def close_report(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Close a cleared report: nothing live may be left behind."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_report(store, ref)
        check_transition("adhesion report", row["status"], "closed", REPORT_STATUSES)
        _require_moment_order(row, at, row["cleared_at"], "closing")
        active = [
            r for r in _restrictions(store, int(row["id"])) if r["status"] == "active"
        ]
        if active:
            raise ConflictError(
                f"{row['code']} still has active restriction"
                f" {', '.join(str(r['code']) for r in active)}"
            )
        planned = [
            t for t in _treatments(store, int(row["id"])) if t["status"] == "planned"
        ]
        if planned:
            raise ConflictError(
                f"{row['code']} still has planned treatment"
                f" {', '.join(str(t['code']) for t in planned)};"
                " cancel it first"
            )
        store.execute(
            "UPDATE adhesion_reports SET status = 'closed',"
            " closed_at = ? WHERE id = ?",
            (format_moment(at), row["id"]),
        )
        return _finish(
            store, actor, "adhesion.close", int(row["id"]), {"code": row["code"]}, at
        )


def cancel_report(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Stand a report down before any restriction is in force.

    Once trains are being slowed for it, the way out is treatment
    and a passing retest, not cancellation.  A planned treatment
    must be cancelled first so no run is left pointing at a dead
    report.
    """
    actor = require_actor(actor)
    at = _now(at)
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason:
        raise ValidationError("cancelling a report needs a reason")
    with store.write():
        row = get_report(store, ref)
        check_transition("adhesion report", row["status"], "cancelled", REPORT_STATUSES)
        _require_moment_order(row, at, None, "cancellation")
        planned = [
            t for t in _treatments(store, int(row["id"])) if t["status"] == "planned"
        ]
        if planned:
            raise ConflictError(
                f"{row['code']} still has planned treatment"
                f" {', '.join(str(t['code']) for t in planned)};"
                " cancel it first"
            )
        store.execute(
            "UPDATE adhesion_reports SET status = 'cancelled',"
            " cancelled_at = ?, cancel_reason = ? WHERE id = ?",
            (format_moment(at), reason, row["id"]),
        )
        return _finish(
            store,
            actor,
            "adhesion.cancel",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
            at,
        )


def list_reports(
    store: Store,
    *,
    status: str | None = None,
    condition: str | None = None,
    severity: str | None = None,
    section_ref: str | int | None = None,
    on: date | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    now = _now(now)
    if status is not None:
        require_choice(status, tuple(REPORT_STATUSES), "status")
    if condition is not None:
        require_choice(condition, CONDITIONS, "condition")
    if severity is not None:
        require_choice(severity, SEVERITIES, "severity")
    sql = "SELECT * FROM adhesion_reports WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if condition is not None:
        sql += " AND condition = ?"
        params.append(condition)
    if severity is not None:
        sql += " AND severity = ?"
        params.append(severity)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if on is not None:
        sql += " AND substr(reported_at, 1, 10) = ?"
        params.append(on.isoformat())
    sql += " ORDER BY reported_at, id"
    return [_report_view(store, r, now) for r in store.all(sql, tuple(params))]


def show_report(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_report(store, ref)
    view = _report_view(store, row, now)
    view["restriction_rows"] = [
        _restriction_view(store, r, now) for r in _restrictions(store, int(row["id"]))
    ]
    view["treatment_rows"] = [
        _treatment_view(store, t) for t in _treatments(store, int(row["id"]))
    ]
    view["delay_detail"] = [
        _delay_view(store, d) for d in _delays(store, int(row["id"]))
    ]
    return view


def list_restrictions(
    store: Store,
    *,
    section_ref: str | int | None = None,
    status: str | None = None,
    in_force_at: datetime | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Restrictions, optionally only those in force at a moment."""
    now = _now(now)
    if status is not None:
        require_choice(status, RESTRICTION_STATUSES, "status")
    sql = "SELECT * FROM adhesion_restrictions WHERE 1 = 1"
    params: list[Any] = []
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if in_force_at is not None:
        sql += " AND status = 'active' AND valid_from <= ?" " AND valid_until > ?"
        params.extend([format_moment(in_force_at), format_moment(in_force_at)])
    sql += " ORDER BY valid_from, id"
    return [
        _restriction_view(store, r, in_force_at or now)
        for r in store.all(sql, tuple(params))
    ]


def restrictions_in_force(store: Store, at: datetime | None = None) -> dict[str, Any]:
    """What is slowing the railway down at ``at`` (default: now)."""
    at = _now(at)
    rows = list_restrictions(store, in_force_at=at, now=at)
    return {
        "at": format_moment(at),
        "restrictions": rows,
        "count": len(rows),
        "sections_affected": sorted({str(r["section"]) for r in rows}),
        "slowest_kmh": min((int(r["max_speed_kmh"]) for r in rows), default=None),
    }


def list_treatments(
    store: Store,
    *,
    status: str | None = None,
    locomotive_ref: str | int | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(TREATMENT_STATUSES), "status")
    sql = "SELECT * FROM adhesion_treatments WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if locomotive_ref is not None:
        sql += " AND locomotive_id = ?"
        params.append(get_locomotive(store, locomotive_ref)["id"])
    sql += " ORDER BY planned_at, id"
    return [_treatment_view(store, r) for r in store.all(sql, tuple(params))]


def list_sander_checks(
    store: Store,
    *,
    locomotive_ref: str | int | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    if result is not None:
        require_choice(result, ("passed", "failed"), "result")
    sql = "SELECT * FROM adhesion_sander_checks WHERE 1 = 1"
    params: list[Any] = []
    if locomotive_ref is not None:
        sql += " AND locomotive_id = ?"
        params.append(get_locomotive(store, locomotive_ref)["id"])
    if result is not None:
        sql += " AND result = ?"
        params.append(result)
    sql += " ORDER BY checked_at, id"
    return [_sander_view(store, r) for r in store.all(sql, tuple(params))]


def delay_summary(store: Store, *, season: str | None = None) -> dict[str, Any]:
    """Delay minutes by section, season and cause; worst first."""
    if season is not None:
        require_choice(season, SEASONS, "season")
    rows = store.all("SELECT * FROM adhesion_delays ORDER BY recorded_at, id")
    views = [_delay_view(store, r) for r in rows]
    if season is not None:
        views = [v for v in views if v["season"] == season]
    by_section: dict[str, dict[str, Any]] = {}
    by_season: dict[str, int] = {}
    by_cause: dict[str, int] = {}
    for view in views:
        entry = by_section.setdefault(
            str(view["section"]),
            {"section": view["section"], "delay_minutes": 0, "rows": 0},
        )
        entry["delay_minutes"] += int(view["delay_minutes"])
        entry["rows"] += 1
        by_season[str(view["season"])] = by_season.get(str(view["season"]), 0) + int(
            view["delay_minutes"]
        )
        by_cause[str(view["cause"])] = by_cause.get(str(view["cause"]), 0) + int(
            view["delay_minutes"]
        )
    ranking = sorted(
        by_section.values(),
        key=lambda e: (-int(e["delay_minutes"]), str(e["section"])),
    )
    return {
        "season": season,
        "delay_rows": len(views),
        "total_delay_minutes": sum(int(v["delay_minutes"]) for v in views),
        "by_section": ranking,
        "worst_section": ranking[0]["section"] if ranking else None,
        "by_season": by_season,
        "by_cause": by_cause,
        "delays": views,
    }


def compliance(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_report(store, ref)
    result = _compliance(store, row, now)
    result.update(
        {
            "code": row["code"],
            "status": row["status"],
            "at": format_moment(now),
            "overdue_treatment": _overdue_treatment(store, row, now),
        }
    )
    return result


def due_list(store: Store, *, now: datetime | None = None) -> dict[str, Any]:
    """What needs attention: assessment, treatment, expiry, sanders."""
    now = _now(now)
    rows = store.all("SELECT * FROM adhesion_reports ORDER BY reported_at, id")
    live = [r for r in rows if r["status"] in REPORT_LIVE]
    restrictions = store.all(
        "SELECT * FROM adhesion_restrictions WHERE status = 'active'"
        " ORDER BY valid_until, id"
    )
    planned = store.all(
        "SELECT * FROM adhesion_treatments WHERE status = 'planned'"
        " ORDER BY planned_at, id"
    )
    sander_flagged: list[dict[str, Any]] = []
    for loco in store.all(
        "SELECT * FROM locomotives WHERE status = 'operational'" " ORDER BY number"
    ):
        _, problems = _sander_problems(store, loco, now)
        if problems:
            sander_flagged.append({"locomotive": loco["number"], "problems": problems})
    return {
        "at": format_moment(now),
        "awaiting_assessment": [
            r["code"]
            for r in live
            if r["status"] == "reported"
            and _minutes_between(r["reported_at"], now) > ASSESSMENT_DUE_MINUTES
        ],
        "overdue_treatment": [
            r["code"] for r in live if _overdue_treatment(store, r, now)["overdue"]
        ],
        "restrictions_expiring_soon": [
            r["code"]
            for r in restrictions
            if 0 < _minutes_between(now, r["valid_until"]) <= 120
        ],
        "restrictions_expired_active": [
            r["code"] for r in restrictions if _moment(r["valid_until"]) <= now
        ],
        "treatments_planned_overdue": [
            t["code"] for t in planned if _moment(t["planned_at"]) < now
        ],
        "awaiting_retest": [r["code"] for r in live if r["status"] == "treated"],
        "sander_flagged_locomotives": sander_flagged,
    }


def report(store: Store, *, now: datetime | None = None) -> dict[str, Any]:
    """The adhesion digest: totals, money, delay and what is due."""
    now = _now(now)
    rows = store.all("SELECT * FROM adhesion_reports ORDER BY reported_at, id")
    views = [_report_view(store, r, now) for r in rows]
    by_status: dict[str, int] = {}
    by_condition: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    by_season: dict[str, int] = {}
    for view in views:
        by_status[str(view["status"])] = by_status.get(str(view["status"]), 0) + 1
        by_condition[str(view["condition"])] = (
            by_condition.get(str(view["condition"]), 0) + 1
        )
        by_severity[str(view["severity"])] = (
            by_severity.get(str(view["severity"]), 0) + 1
        )
        by_season[str(view["season"])] = by_season.get(str(view["season"]), 0) + 1
    cleared = [v for v in views if v["minutes_to_clear"] is not None]
    delays = delay_summary(store)
    in_force = restrictions_in_force(store, now)
    total_cost = sum(int(v["treatments"]["total_cost_cents"]) for v in views)
    return {
        "at": format_moment(now),
        "reports": len(views),
        "open": sum(1 for v in views if v["status"] in REPORT_LIVE),
        "by_status": by_status,
        "by_condition": by_condition,
        "by_severity": by_severity,
        "by_season": by_season,
        "restrictions_in_force": in_force["count"],
        "sections_affected": in_force["sections_affected"],
        "treatments_completed": sum(int(v["treatments"]["completed"]) for v in views),
        "gel_used_ml": sum(int(v["treatments"]["gel_used_ml"]) for v in views),
        "treatment_cost_cents": total_cost,
        "treatment_cost": format_money(total_cost),
        "total_delay_minutes": delays["total_delay_minutes"],
        "worst_section": delays["worst_section"],
        "average_minutes_to_clear": (
            round(
                sum(int(v["minutes_to_clear"]) for v in cleared) / len(cleared),
                1,
            )
            if cleared
            else None
        ),
        "due": due_list(store, now=now),
    }
