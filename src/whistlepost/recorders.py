"""On-train data/event recorders: units, downloads, events, calibration.

A recorder unit (OTMR-style) is fitted to one locomotive at a time and
writes speed, brake and warning-system channels to its own memory.
The evidence chain this module keeps is unit -> download -> event:
a download is a file taken off the unit by a named person, covering a
stated period, identified by its SHA-256 checksum and size, with any
gaps in the recording declared; events are extracted from a download
(overspeed against the section's own speed limit, harsh braking,
AWS/TPWS-type interventions, station overruns, signals passed at
danger, data gaps) and worked through a review workflow
unreviewed -> reviewed -> actioned -> closed.  Nothing in the chain
is taken on trust: the checksum must verify before a download is
analysed, download periods for one unit may not overlap (a second
file claiming the same minutes is a different story, not a copy),
and the gap between one download's period and the next is derived
and reported, never silently absorbed.

Severity has floors the extractor cannot talk down.  An overspeed is
graded from the excess over the section limit, by whichever bites
harder -- absolute excess or excess as a share of the limit, because
8 km/h over a 25 km/h limit is not the same fact as 8 over 80.  A
TPWS brake demand, a signal passed at danger, a long overrun or a
long data gap are likewise floored.  Critical events raise an
incident in ``incidents`` at once; any event can raise or be linked
to a maintenance defect, and an event with a linked defect or
incident cannot close while that record is still open.  Severity
can be escalated on review, never lowered.

Calibration is what makes the evidence worth relying on.  A unit
whose calibration is out of date cannot be fitted, and a download
whose period runs past the calibration due date is flagged
``calibration_in_date = False`` from a snapshot taken at download
time: major and critical events from such a download cannot be
closed on the recorder's word alone -- an incident must carry them.
A calibration exam measures the speed error against a reference;
beyond the tolerance the exam fails whatever the examiner claimed,
a fitted unit that fails raises a major defect, and only a pass
sets the next due date (and returns a faulty or quarantined unit to
service).  Downloads are due on the unit's own interval, counted
from the end of the last downloaded period (or from fitting), so a
locomotive running with an overdue download or an expired
calibration shows up in the due list before its memory overwrites
the evidence.  Archived downloads are immutable and are kept until
their retention date; there is deliberately no purge.

Units: speeds are integer tenths of a km/h (the line's limits are
whole km/h, so an excess is exact), deceleration integer tenths of
a m/s^2, memory capacity whole megabytes of 1,000,000 bytes, file
sizes bytes, money integer cents.  Moments are naive local datetimes
stored as ISO text to the minute.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from . import identifiers
from .crew import get_person, require_competency
from .errors import ConflictError, FitnessError, NotFoundError, ValidationError
from .incidents import get_incident, report_incident
from .line import get_section, get_station, sections_between
from .maintenance import get_defect, report_defect
from .mutations import check_transition, require_actor
from .stock import get_locomotive, locomotive_fitness, open_blocking_defects
from .store import (
    Store,
    get_record,
    lookup_code_or_id,
    next_code,
    now_iso,
    parse_stored_date,
)
from .trains import get_formation, get_service
from .values import (
    add_months,
    format_money,
    require_choice,
    require_int_range,
    require_text,
)

RECORDER_TYPES = ("otmr", "event_recorder", "speed_recorder", "combined")
UNIT_STATUSES: dict[str, tuple[str, ...]] = {
    "spare": ("fitted", "faulty", "quarantined", "withdrawn"),
    "fitted": ("spare", "faulty", "quarantined"),
    "faulty": ("spare", "fitted", "quarantined", "withdrawn"),
    "quarantined": ("spare", "fitted", "withdrawn"),
    "withdrawn": (),
}
# A unit in one of these states is physically on its locomotive.
ATTACHED_STATUSES = ("fitted", "faulty", "quarantined")
DOWNLOAD_STATUSES: dict[str, tuple[str, ...]] = {
    "received": ("analysed", "quarantined"),
    "analysed": ("archived", "quarantined"),
    "quarantined": ("received",),
    "archived": (),
}
EVENT_KINDS = (
    "overspeed",
    "harsh_braking",
    "aws_intervention",
    "tpws_intervention",
    "station_overrun",
    "signal_passed_at_danger",
    "data_gap",
)
EVENT_STATUSES: dict[str, tuple[str, ...]] = {
    "unreviewed": ("reviewed",),
    "reviewed": ("actioned", "closed"),
    "actioned": ("closed",),
    "closed": (),
}
SEVERITIES = ("minor", "major", "critical")
_SEVERITY_RANK = {name: rank for rank, name in enumerate(SEVERITIES)}
# Severity floors by kind, before the measured magnitude is considered.
EVENT_SEVERITY_FLOORS = {
    "aws_intervention": "major",
    "tpws_intervention": "major",
    "station_overrun": "major",
    "signal_passed_at_danger": "critical",
}
# Overspeed floors: absolute excess in tenths of a km/h, and excess as
# a share of the limit (major at a quarter over, critical at half).
OVERSPEED_MAJOR_EXCESS_TENTHS = 50  # 5.0 km/h over
OVERSPEED_CRITICAL_EXCESS_TENTHS = 100  # 10.0 km/h over
HARSH_BRAKING_MAJOR_TENTHS = 12  # 1.2 m/s^2
HARSH_BRAKING_CRITICAL_TENTHS = 18  # 1.8 m/s^2
OVERRUN_CRITICAL_M = 50
DATA_GAP_MAJOR_MINUTES = 60
DATA_GAP_CRITICAL_MINUTES = 240
# Who may do what.  Fitting, removing and calibrating are shed work;
# reviewing evidence is a supervisory act, and never the driver's own.
TECHNICIAN_ROLES = ("fitter", "signalling_technician")
REVIEWER_ROLES = ("station_master", "signalling_technician", "fitter")
CALIBRATION_TOLERANCE_TENTHS = 5  # 0.5 km/h against the reference
DEFAULT_CALIBRATION_MONTHS = 12
DEFAULT_DOWNLOAD_INTERVAL_DAYS = 28
DEFAULT_RETENTION_DAYS = 730
WARN_DAYS = 30  # calibration/download warning horizon
STALE_UNREVIEWED_DAYS = 14
BYTES_PER_MB = 1_000_000
_SERIAL_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,23}$")
_CHECKSUM_RE = re.compile(r"^[0-9a-f]{64}$")
# Critical events open an incident of this kind, at serious severity.
_INCIDENT_KIND = {
    "overspeed": "other",
    "harsh_braking": "other",
    "aws_intervention": "near_miss",
    "tpws_intervention": "near_miss",
    "station_overrun": "near_miss",
    "signal_passed_at_danger": "spad",
    "data_gap": "other",
}
_DEFECT_SEVERITY = {"minor": "minor", "major": "major", "critical": "safety"}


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


def get_unit(store: Store, ref: str | int) -> dict[str, Any]:
    """A recorder unit by code, serial or id (code first)."""
    row = lookup_code_or_id(
        store, "recorder_units", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None and isinstance(ref, str):
        row = store.one(
            "SELECT * FROM recorder_units WHERE serial = ?",
            (ref.strip().upper(),),
        )
    if row is None:
        raise NotFoundError(f"no such recorder unit: {ref!r}")
    return row


def get_download(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "recorder_downloads", ref, "recorder download")


def get_event(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "recorder_events", ref, "recorder event")


def get_calibration(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "recorder_calibrations", ref, "recorder calibration")


def _rows(
    store: Store, table: str, fk_column: str, parent_id: int, order: str
) -> list[dict[str, Any]]:
    # Table, column and order come only from closed literals at the
    # call sites; the allowlist check fails loudly if that changes.
    safe_table = identifiers.table(table)
    safe_fk = identifiers.column(fk_column)
    safe_order = ", ".join(identifiers.column(c.strip()) for c in order.split(","))
    return store.all(
        f"SELECT * FROM {safe_table} WHERE {safe_fk} = ?"  # noqa: S608
        f" ORDER BY {safe_order}",
        (parent_id,),
    )


def _person_code(store: Store, person_id: Any) -> str | None:
    if person_id is None:
        return None
    return str(get_person(store, int(person_id))["code"])


def _loco_number(store: Store, loco_id: Any) -> str | None:
    if loco_id is None:
        return None
    return str(get_locomotive(store, int(loco_id))["number"])


def _require_active(person: dict[str, Any], what: str) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['code']} is {person['status']}; {what} is done" " by active staff"
        )


def _require_competency_any(
    store: Store,
    person: dict[str, Any],
    roles: tuple[str, ...],
    on: date,
    what: str,
) -> None:
    """The person holds at least one of ``roles`` in date on ``on``."""
    errors: list[str] = []
    for role in roles:
        try:
            require_competency(store, person, role, on)
            return
        except ConflictError as exc:
            errors.append(exc.message)
    raise ConflictError(
        f"{person['code']} cannot {what}: needs one of"
        f" {', '.join(roles)} in date ({'; '.join(errors)})"
    )


def severity_floor(
    kind: str,
    *,
    excess_tenths: int | None = None,
    limit_tenths: int | None = None,
    deceleration_tenths: int | None = None,
    overrun_m: int | None = None,
    gap_minutes: int | None = None,
) -> str:
    """The lowest severity an event of this kind and size may carry."""
    floor = EVENT_SEVERITY_FLOORS.get(kind, "minor")
    if kind == "overspeed" and excess_tenths is not None:
        if excess_tenths >= OVERSPEED_CRITICAL_EXCESS_TENTHS or (
            limit_tenths and excess_tenths * 2 >= limit_tenths
        ):
            floor = "critical"
        elif excess_tenths >= OVERSPEED_MAJOR_EXCESS_TENTHS or (
            limit_tenths and excess_tenths * 4 >= limit_tenths
        ):
            floor = "major"
    elif kind == "harsh_braking" and deceleration_tenths is not None:
        if deceleration_tenths >= HARSH_BRAKING_CRITICAL_TENTHS:
            floor = "critical"
        elif deceleration_tenths >= HARSH_BRAKING_MAJOR_TENTHS:
            floor = "major"
    elif kind == "station_overrun" and overrun_m is not None:
        if overrun_m >= OVERRUN_CRITICAL_M:
            floor = "critical"
    elif kind == "data_gap" and gap_minutes is not None:
        if gap_minutes >= DATA_GAP_CRITICAL_MINUTES:
            floor = "critical"
        elif gap_minutes >= DATA_GAP_MAJOR_MINUTES:
            floor = "major"
    return floor


def _attached_unit(store: Store, locomotive_id: int) -> dict[str, Any] | None:
    placeholders = ", ".join("?" for _ in ATTACHED_STATUSES)
    return store.one(
        f"SELECT * FROM recorder_units WHERE locomotive_id = ?"  # noqa: S608
        f" AND status IN ({placeholders}) ORDER BY id",
        (locomotive_id, *ATTACHED_STATUSES),
    )


def _downloads_of(store: Store, unit_id: int) -> list[dict[str, Any]]:
    return _rows(store, "recorder_downloads", "unit_id", unit_id, "period_start, id")


def _events_of_download(store: Store, download_id: int) -> list[dict[str, Any]]:
    return _rows(
        store, "recorder_events", "download_id", download_id, "occurred_at, id"
    )


def _last_download(store: Store, unit_id: int) -> dict[str, Any] | None:
    rows = [r for r in _downloads_of(store, unit_id) if r["status"] != "quarantined"]
    return rows[-1] if rows else None


def _coverage_gaps(store: Store, unit_id: int) -> list[dict[str, Any]]:
    """Minutes between successive downloaded periods, derived."""
    gaps: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    for row in _downloads_of(store, unit_id):
        if row["status"] == "quarantined":
            continue
        if previous is not None:
            minutes = _minutes_between(previous["period_end"], row["period_start"])
            if minutes > 1:
                gaps.append(
                    {
                        "after_download": previous["code"],
                        "before_download": row["code"],
                        "from": previous["period_end"],
                        "to": row["period_start"],
                        "gap_minutes": minutes - 1,
                    }
                )
        previous = row
    return gaps


def due_state(store: Store, unit: dict[str, Any], on: date) -> dict[str, Any]:
    """Where a unit stands on calibration and downloads on ``on``.

    The download clock runs from the end of the last downloaded
    period -- that is the newest minute known to be off the unit --
    or from fitting when nothing has been downloaded yet.  Memory
    fill is projected from the last download's bytes per recorded
    day against the unit's capacity.
    """
    unit_id = int(unit["id"])
    calibration_due = parse_stored_date(unit["calibration_due_on"])
    calibration_overdue = calibration_due < on
    last = _last_download(store, unit_id)
    fitted = unit["status"] in ATTACHED_STATUSES
    clock_start: datetime | None = None
    if last is not None:
        clock_start = _moment(last["period_end"])
    elif unit["fitted_at"] is not None:
        clock_start = _moment(unit["fitted_at"])
    download_due_on: date | None = None
    download_overdue = False
    days_since_download: int | None = None
    if fitted and clock_start is not None:
        download_due_on = clock_start.date() + timedelta(
            days=int(unit["download_interval_days"])
        )
        download_overdue = on > download_due_on
        days_since_download = (on - clock_start.date()).days
    projected_full_on: str | None = None
    if last is not None:
        period_minutes = max(
            1, _minutes_between(last["period_start"], last["period_end"])
        )
        bytes_per_day = int(last["size_bytes"]) * 1440 // period_minutes
        if bytes_per_day > 0:
            capacity_days = (
                int(unit["memory_capacity_mb"]) * BYTES_PER_MB // bytes_per_day
            )
            projected_full_on = (
                _moment(last["period_end"]).date() + timedelta(days=capacity_days)
            ).isoformat()
    return {
        "on": on.isoformat(),
        "calibration_due_on": unit["calibration_due_on"],
        "calibration_overdue": calibration_overdue,
        "calibration_due_soon": not calibration_overdue
        and (calibration_due - on).days <= WARN_DAYS,
        "days_to_calibration_due": (calibration_due - on).days,
        "last_download": last["code"] if last else None,
        "last_download_period_end": last["period_end"] if last else None,
        "download_due_on": download_due_on.isoformat() if download_due_on else None,
        "download_overdue": download_overdue,
        "download_due_soon": bool(
            fitted
            and download_due_on is not None
            and not download_overdue
            and (download_due_on - on).days <= WARN_DAYS
        ),
        "days_since_download_clock": days_since_download,
        "projected_memory_full_on": projected_full_on,
        "coverage_gaps": _coverage_gaps(store, unit_id),
    }


def _unit_problems(store: Store, unit: dict[str, Any], on: date) -> list[str]:
    problems: list[str] = []
    state = due_state(store, unit, on)
    if unit["status"] == "faulty":
        problems.append(f"unit is faulty: {unit['fault_description']}")
    if unit["status"] == "quarantined":
        problems.append(f"unit is quarantined: {unit['quarantine_reason']}")
    if state["calibration_overdue"]:
        problems.append(
            f"calibration overdue since {unit['calibration_due_on']};"
            " its evidence cannot be relied on"
        )
    # Due-soon is a warning carried in the due state, not a
    # compliance problem; only overdue bites here.
    if state["download_overdue"]:
        problems.append(
            f"download overdue since {state['download_due_on']}"
            f" (last period ended {state['last_download_period_end']})"
        )
    for gap in state["coverage_gaps"]:
        problems.append(
            f"coverage gap of {gap['gap_minutes']} minutes between"
            f" {gap['after_download']} and {gap['before_download']}"
        )
    stale = store.one(
        "SELECT COUNT(*) AS n FROM recorder_events e"
        " JOIN recorder_downloads d ON d.id = e.download_id"
        " WHERE d.unit_id = ? AND e.status = 'unreviewed'"
        " AND e.severity IN ('major', 'critical')"
        " AND substr(e.occurred_at, 1, 10) <= ?",
        (unit["id"], (on - timedelta(days=STALE_UNREVIEWED_DAYS)).isoformat()),
    )
    if stale and int(stale["n"]):
        problems.append(
            f"{stale['n']} major/critical events unreviewed for over"
            f" {STALE_UNREVIEWED_DAYS} days"
        )
    return problems


def _unit_view(store: Store, unit: dict[str, Any], on: date) -> dict[str, Any]:
    problems = _unit_problems(store, unit, on)
    downloads = _downloads_of(store, int(unit["id"]))
    events = store.all(
        "SELECT e.* FROM recorder_events e"
        " JOIN recorder_downloads d ON d.id = e.download_id"
        " WHERE d.unit_id = ? ORDER BY e.occurred_at, e.id",
        (unit["id"],),
    )
    return {
        "id": unit["id"],
        "code": unit["code"],
        "serial": unit["serial"],
        "recorder_type": unit["recorder_type"],
        "manufacturer": unit["manufacturer"] or None,
        "model": unit["model"] or None,
        "firmware": unit["firmware"] or None,
        "channels": unit["channels"],
        "memory_capacity_mb": unit["memory_capacity_mb"],
        "download_interval_days": unit["download_interval_days"],
        "status": unit["status"],
        "locomotive": _loco_number(store, unit["locomotive_id"]),
        "fitted_at": unit["fitted_at"],
        "fitted_by": _person_code(store, unit["fitted_by_id"]),
        "removed_at": unit["removed_at"],
        "removed_by": _person_code(store, unit["removed_by_id"]),
        "remove_reason": unit["remove_reason"] or None,
        "fault_description": unit["fault_description"] or None,
        "quarantine_reason": unit["quarantine_reason"] or None,
        "acquired_on": unit["acquired_on"],
        "notes": unit["notes"] or None,
        "downloads": len(downloads),
        "events": len(events),
        "unreviewed_events": sum(1 for e in events if e["status"] == "unreviewed"),
        "open_critical_events": sum(
            1 for e in events if e["severity"] == "critical" and e["status"] != "closed"
        ),
        "due": due_state(store, unit, on),
        "compliant": not problems,
        "problems": problems,
    }


def _download_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    events = _events_of_download(store, int(row["id"]))
    period_minutes = _minutes_between(row["period_start"], row["period_end"])
    return {
        "id": row["id"],
        "code": row["code"],
        "unit": get_unit(store, int(row["unit_id"]))["code"],
        "serial": get_unit(store, int(row["unit_id"]))["serial"],
        "locomotive": _loco_number(store, row["locomotive_id"]),
        "status": row["status"],
        "downloaded_at": row["downloaded_at"],
        "downloaded_by": _person_code(store, row["downloaded_by_id"]),
        "period_start": row["period_start"],
        "period_end": row["period_end"],
        "period_minutes": period_minutes,
        "period_hours": round(period_minutes / 60, 1),
        "file_name": row["file_name"],
        "checksum_sha256": row["checksum_sha256"],
        "size_bytes": row["size_bytes"],
        "gap_count": row["gap_count"],
        "gap_minutes": row["gap_minutes"],
        "coverage_gap_minutes": row["coverage_gap_minutes"],
        "complete": row["gap_count"] == 0 and row["coverage_gap_minutes"] == 0,
        "calibration_due_on": row["calibration_due_on"],
        "calibration_in_date": bool(row["calibration_in_date"]),
        "verified_at": row["verified_at"],
        "verified_by": _person_code(store, row["verified_by_id"]),
        "analysed_at": row["analysed_at"],
        "analysed_by": _person_code(store, row["analysed_by_id"]),
        "retention_until": row["retention_until"],
        "archived_at": row["archived_at"],
        "archived_by": _person_code(store, row["archived_by_id"]),
        "archive_ref": row["archive_ref"] or None,
        "quarantine_reason": row["quarantine_reason"] or None,
        "notes": row["notes"] or None,
        "events": len(events),
        "unreviewed_events": sum(1 for e in events if e["status"] == "unreviewed"),
        "open_events": sum(1 for e in events if e["status"] != "closed"),
    }


def _event_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    download = get_download(store, int(row["download_id"]))
    incident_code = None
    incident_status = None
    if row["incident_id"] is not None:
        incident = get_incident(store, int(row["incident_id"]))
        incident_code = incident["code"]
        incident_status = incident["status"]
    defect_status = None
    if row["defect_id"] is not None:
        defect_status = get_defect(store, int(row["defect_id"]))["status"]
    service_label = None
    if row["service_id"] is not None:
        service = get_service(store, int(row["service_id"]))
        service_label = f"{service['code']} {service['service_date']}"
    return {
        "id": row["id"],
        "code": row["code"],
        "download": download["code"],
        "unit": get_unit(store, int(download["unit_id"]))["code"],
        "locomotive": _loco_number(store, row["locomotive_id"]),
        "kind": row["kind"],
        "severity": row["severity"],
        "status": row["status"],
        "occurred_at": row["occurred_at"],
        "section": (
            get_section(store, int(row["section_id"]))["code"]
            if row["section_id"] is not None
            else None
        ),
        "station": (
            get_station(store, int(row["station_id"]))["code"]
            if row["station_id"] is not None
            else None
        ),
        "service": service_label,
        "driver": _person_code(store, row["driver_id"]),
        "speed_kmh": (
            int(row["speed_tenths_kmh"]) / 10
            if row["speed_tenths_kmh"] is not None
            else None
        ),
        "limit_kmh": (
            int(row["limit_tenths_kmh"]) / 10
            if row["limit_tenths_kmh"] is not None
            else None
        ),
        "excess_kmh": (
            int(row["excess_tenths_kmh"]) / 10
            if row["excess_tenths_kmh"] is not None
            else None
        ),
        "deceleration_ms2": (
            int(row["deceleration_tenths"]) / 10
            if row["deceleration_tenths"] is not None
            else None
        ),
        "overrun_m": row["overrun_m"],
        "gap_minutes": row["gap_minutes"],
        "description": row["description"],
        "extracted_by": _person_code(store, row["extracted_by_id"]),
        "calibration_in_date": bool(download["calibration_in_date"]),
        "reviewed_at": row["reviewed_at"],
        "reviewed_by": _person_code(store, row["reviewed_by_id"]),
        "review_notes": row["review_notes"] or None,
        "action": row["action_text"] or None,
        "action_owner": _person_code(store, row["action_owner_id"]),
        "action_due_on": row["action_due_on"],
        "actioned_at": row["actioned_at"],
        "closed_at": row["closed_at"],
        "closed_by": _person_code(store, row["closed_by_id"]),
        "closure": row["closure"] or None,
        "incident": incident_code,
        "incident_status": incident_status,
        "defect_id": row["defect_id"],
        "defect_status": defect_status,
    }


def _calibration_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "unit": get_unit(store, int(row["unit_id"]))["code"],
        "examined_at": row["examined_at"],
        "examined_by": _person_code(store, row["examined_by_id"]),
        "reference_speed_kmh": int(row["reference_speed_tenths_kmh"]) / 10,
        "measured_error_kmh": int(row["measured_error_tenths_kmh"]) / 10,
        "claimed_result": row["claimed_result"],
        "result": row["result"],
        "next_due_on": row["next_due_on"],
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
        "notes": row["notes"] or None,
    }


def _log(
    store: Store,
    unit_id: int,
    at: datetime,
    stage: str,
    summary: str,
    *,
    by_id: int | None = None,
) -> None:
    store.execute(
        "INSERT INTO recorder_log (unit_id, at, stage, summary,"
        " by_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (unit_id, format_moment(at), stage, summary, by_id, now_iso()),
    )


def _finish_unit(
    store: Store,
    actor: str,
    action: str,
    unit_id: int,
    details: dict[str, Any],
    on: date,
) -> dict[str, Any]:
    """Audit a unit mutation and return the unit's fresh view."""
    store.audit(actor, action, "recorder_unit", unit_id, details)
    return _unit_view(store, get_unit(store, unit_id), on)


def register_unit(
    store: Store,
    actor: str | None,
    *,
    serial: str,
    recorder_type: str = "otmr",
    calibration_due_on: date,
    memory_capacity_mb: int = 512,
    download_interval_days: int = DEFAULT_DOWNLOAD_INTERVAL_DAYS,
    channels: int = 16,
    manufacturer: str = "",
    model: str = "",
    firmware: str = "",
    acquired_on: date | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Put a recorder unit on the register, as a spare.

    The calibration due date is required from the start: a unit with
    no calibration history is not evidence, it is a box.
    """
    actor = require_actor(actor)
    at = _now(at)
    serial = serial.strip().upper() if isinstance(serial, str) else ""
    if not _SERIAL_RE.match(serial):
        raise ValidationError(
            f"invalid recorder serial: {serial!r}"
            " (3-24 chars, letters/digits/hyphens)"
        )
    recorder_type = require_choice(recorder_type, RECORDER_TYPES, "recorder type")
    require_int_range(memory_capacity_mb, what="memory capacity MB", low=1, high=65_536)
    require_int_range(
        download_interval_days, what="download interval days", low=1, high=365
    )
    require_int_range(channels, what="channels", low=1, high=64)
    with store.write():
        code = next_code(store, "recorder_units", "RCR")
        try:
            unit_id = store.execute(
                "INSERT INTO recorder_units (code, serial, recorder_type,"
                " manufacturer, model, firmware, channels,"
                " memory_capacity_mb, download_interval_days, status,"
                " calibration_due_on, acquired_on, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'spare', ?, ?, ?, ?)",
                (
                    code,
                    serial,
                    recorder_type,
                    manufacturer.strip(),
                    model.strip(),
                    firmware.strip(),
                    channels,
                    memory_capacity_mb,
                    download_interval_days,
                    calibration_due_on.isoformat(),
                    acquired_on.isoformat() if acquired_on else None,
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"recorder serial already registered: {serial}"
            ) from exc
        _log(
            store,
            unit_id,
            at,
            "registered",
            f"Recorder {serial} ({recorder_type}) registered,"
            f" calibration due {calibration_due_on.isoformat()}",
        )
        return _finish_unit(
            store,
            actor,
            "recorder.register",
            unit_id,
            {"code": code, "serial": serial},
            at.date(),
        )


def fit_unit(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    locomotive_ref: str | int,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Fit a spare unit to a locomotive, calibration in date.

    One attached unit per locomotive: a faulty or quarantined unit
    still on the engine blocks a replacement until it comes off, so
    the evidence chain for a locomotive is never ambiguous.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        unit = get_unit(store, ref)
        if unit["status"] != "spare":
            raise ConflictError(
                f"{unit['code']} is {unit['status']}; only a spare" " unit is fitted"
            )
        loco = get_locomotive(store, locomotive_ref)
        if loco["status"] == "withdrawn":
            raise ConflictError(
                f"{loco['number']} is withdrawn; no recorder is fitted to it"
            )
        attached = _attached_unit(store, int(loco["id"]))
        if attached is not None:
            raise ConflictError(
                f"{loco['number']} already carries recorder"
                f" {attached['code']} ({attached['status']}); remove"
                " it before fitting another"
            )
        by = get_person(store, by_ref)
        _require_competency_any(
            store, by, TECHNICIAN_ROLES, at.date(), "fit a recorder"
        )
        if parse_stored_date(unit["calibration_due_on"]) < at.date():
            raise FitnessError(
                f"{unit['code']} calibration expired"
                f" {unit['calibration_due_on']}; calibrate it before"
                " fitting, or its evidence cannot be relied on"
            )
        store.execute(
            "UPDATE recorder_units SET status = 'fitted',"
            " locomotive_id = ?, fitted_at = ?, fitted_by_id = ?,"
            " removed_at = NULL, removed_by_id = NULL,"
            " remove_reason = '' WHERE id = ?",
            (loco["id"], format_moment(at), by["id"], unit["id"]),
        )
        _log(
            store,
            int(unit["id"]),
            at,
            "fitted",
            f"Fitted to {loco['number']} by {by['code']}",
            by_id=int(by["id"]),
        )
        return _finish_unit(
            store,
            actor,
            "recorder.fit",
            int(unit["id"]),
            {"code": unit["code"], "locomotive": loco["number"]},
            at.date(),
        )


def remove_unit(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Take a unit off its locomotive, data downloaded first.

    A unit that has recorded since fitting and never been downloaded
    stays on the engine: removing it would strand the only copy of
    that period in a box on a shelf.
    """
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="removal reason", max_len=500)
    with store.write():
        unit = get_unit(store, ref)
        if unit["status"] not in ATTACHED_STATUSES:
            raise ConflictError(
                f"{unit['code']} is {unit['status']}; it is not on"
                " a locomotive to remove"
            )
        if at < _moment(unit["fitted_at"]):
            raise ValidationError(
                f"removal at {format_moment(at)} is before the unit"
                f" was fitted {unit['fitted_at']}"
            )
        by = get_person(store, by_ref)
        _require_competency_any(
            store, by, TECHNICIAN_ROLES, at.date(), "remove a recorder"
        )
        last = _last_download(store, int(unit["id"]))
        if last is None or _moment(last["period_end"]) < _moment(unit["fitted_at"]):
            raise ConflictError(
                f"{unit['code']} has no download covering its time on"
                f" {_loco_number(store, unit['locomotive_id'])} since"
                f" {unit['fitted_at']}; download it before removal"
            )
        loco_number = _loco_number(store, unit["locomotive_id"])
        store.execute(
            "UPDATE recorder_units SET status = 'spare',"
            " locomotive_id = NULL, fitted_at = NULL,"
            " fitted_by_id = NULL, removed_at = ?,"
            " removed_by_id = ?, remove_reason = ?,"
            " fault_description = '', quarantine_reason = ''"
            " WHERE id = ?",
            (format_moment(at), by["id"], reason, unit["id"]),
        )
        _log(
            store,
            int(unit["id"]),
            at,
            "removed",
            f"Removed from {loco_number} by {by['code']}: {reason}",
            by_id=int(by["id"]),
        )
        return _finish_unit(
            store,
            actor,
            "recorder.remove",
            int(unit["id"]),
            {"code": unit["code"], "locomotive": loco_number},
            at.date(),
        )


def mark_faulty(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    description: str,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record a unit fault; a fitted unit raises a major defect.

    A locomotive running without a working recorder is an
    operational fact, so the defect blocks it through the usual
    formation rules until the unit is repaired or replaced.
    """
    actor = require_actor(actor)
    at = _now(at)
    description = require_text(description, what="fault description", max_len=500)
    with store.write():
        unit = get_unit(store, ref)
        check_transition("recorder unit", unit["status"], "faulty", UNIT_STATUSES)
        by = get_person(store, by_ref)
        _require_active(by, "reporting recorder faults")
        defect_id = None
        if unit["locomotive_id"] is not None:
            defect = report_defect(
                store,
                actor,
                title=(
                    f"Recorder {unit['code']} faulty on"
                    f" {_loco_number(store, unit['locomotive_id'])}:"
                    f" {description}"
                )[:200],
                severity="major",
                locomotive=int(unit["locomotive_id"]),
                reported_on=at.date(),
            )
            defect_id = int(defect["id"])
        store.execute(
            "UPDATE recorder_units SET status = 'faulty',"
            " fault_description = ? WHERE id = ?",
            (description, unit["id"]),
        )
        _log(
            store,
            int(unit["id"]),
            at,
            "faulty",
            f"Fault reported by {by['code']}: {description}",
            by_id=int(by["id"]),
        )
        view = _finish_unit(
            store,
            actor,
            "recorder.faulty",
            int(unit["id"]),
            {"code": unit["code"], "defect_id": defect_id},
            at.date(),
        )
        view["defect_id"] = defect_id
        return view


def quarantine_unit(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Quarantine a unit whose evidence is in doubt.

    Released only by a calibration pass after the quarantine, so the
    doubt is answered by measurement, not by assertion.
    """
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="quarantine reason", max_len=500)
    with store.write():
        unit = get_unit(store, ref)
        check_transition("recorder unit", unit["status"], "quarantined", UNIT_STATUSES)
        by = get_person(store, by_ref)
        _require_active(by, "quarantining recorders")
        store.execute(
            "UPDATE recorder_units SET status = 'quarantined',"
            " quarantine_reason = ?, quarantined_at = ? WHERE id = ?",
            (reason, format_moment(at), unit["id"]),
        )
        _log(
            store,
            int(unit["id"]),
            at,
            "quarantined",
            f"Quarantined by {by['code']}: {reason}",
            by_id=int(by["id"]),
        )
        return _finish_unit(
            store,
            actor,
            "recorder.quarantine",
            int(unit["id"]),
            {"code": unit["code"], "reason": reason},
            at.date(),
        )


def withdraw_unit(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Withdraw a unit for good; not while it is on a locomotive."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="withdrawal reason", max_len=500)
    with store.write():
        unit = get_unit(store, ref)
        if unit["locomotive_id"] is not None:
            raise ConflictError(
                f"{unit['code']} is still on"
                f" {_loco_number(store, unit['locomotive_id'])};"
                " remove it before withdrawal"
            )
        check_transition("recorder unit", unit["status"], "withdrawn", UNIT_STATUSES)
        by = get_person(store, by_ref)
        _require_active(by, "withdrawing recorders")
        store.execute(
            "UPDATE recorder_units SET status = 'withdrawn',"
            " remove_reason = ? WHERE id = ?",
            (reason, unit["id"]),
        )
        _log(
            store,
            int(unit["id"]),
            at,
            "withdrawn",
            f"Withdrawn by {by['code']}: {reason}",
            by_id=int(by["id"]),
        )
        return _finish_unit(
            store,
            actor,
            "recorder.withdraw",
            int(unit["id"]),
            {"code": unit["code"], "reason": reason},
            at.date(),
        )


def calibrate(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    measured_error_tenths_kmh: int,
    claimed_result: str = "pass",
    reference_speed_tenths_kmh: int = 400,
    interval_months: int = DEFAULT_CALIBRATION_MONTHS,
    cost_cents: int = 0,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """A calibration exam against a reference speed.

    The verdict is derived from the measured error: beyond
    ``CALIBRATION_TOLERANCE_TENTHS`` the exam fails whatever was
    claimed.  A pass sets the next due date and returns a faulty or
    quarantined unit to service (fitted if it is still on its
    locomotive, spare otherwise); a fail makes the unit faulty and,
    if fitted, raises a major defect.
    """
    actor = require_actor(actor)
    at = _now(at)
    claimed_result = require_choice(
        claimed_result, ("pass", "fail"), "calibration result"
    )
    require_int_range(
        measured_error_tenths_kmh,
        what="measured error tenths of km/h",
        low=-1000,
        high=1000,
    )
    require_int_range(
        reference_speed_tenths_kmh,
        what="reference speed tenths of km/h",
        low=10,
        high=2000,
    )
    require_int_range(
        interval_months, what="calibration interval months", low=1, high=24
    )
    require_int_range(cost_cents, what="cost cents", low=0, high=100_000_000)
    result = (
        "pass"
        if claimed_result == "pass"
        and abs(measured_error_tenths_kmh) <= CALIBRATION_TOLERANCE_TENTHS
        else "fail"
    )
    with store.write():
        unit = get_unit(store, ref)
        if unit["status"] == "withdrawn":
            raise ConflictError(f"{unit['code']} is withdrawn; it is not calibrated")
        by = get_person(store, by_ref)
        _require_competency_any(
            store, by, TECHNICIAN_ROLES, at.date(), "calibrate a recorder"
        )
        next_due = add_months(at.date(), interval_months) if result == "pass" else None
        code = next_code(store, "recorder_calibrations", "RCA")
        calibration_id = store.execute(
            "INSERT INTO recorder_calibrations (code, unit_id,"
            " examined_at, examined_by_id,"
            " reference_speed_tenths_kmh, measured_error_tenths_kmh,"
            " claimed_result, result, next_due_on, cost_cents,"
            " notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                unit["id"],
                format_moment(at),
                by["id"],
                reference_speed_tenths_kmh,
                measured_error_tenths_kmh,
                claimed_result,
                result,
                next_due.isoformat() if next_due else None,
                cost_cents,
                notes.strip(),
                now_iso(),
            ),
        )
        defect_id = None
        if result == "pass":
            status = "fitted" if unit["locomotive_id"] is not None else "spare"
            store.execute(
                "UPDATE recorder_units SET status = ?,"
                " calibration_due_on = ?, fault_description = '',"
                " quarantine_reason = '', quarantined_at = NULL"
                " WHERE id = ?",
                (status, next_due.isoformat() if next_due else None, unit["id"]),
            )
        else:
            if unit["locomotive_id"] is not None:
                defect = report_defect(
                    store,
                    actor,
                    title=(
                        f"Recorder {unit['code']} failed calibration on"
                        f" {_loco_number(store, unit['locomotive_id'])}"
                        f" (error {measured_error_tenths_kmh / 10:+.1f} km/h)"
                    )[:200],
                    severity="major",
                    locomotive=int(unit["locomotive_id"]),
                    reported_on=at.date(),
                )
                defect_id = int(defect["id"])
            store.execute(
                "UPDATE recorder_units SET status = 'faulty',"
                " fault_description = ? WHERE id = ?",
                (
                    f"calibration failed {format_moment(at)}:"
                    f" error {measured_error_tenths_kmh / 10:+.1f} km/h"
                    f" against {reference_speed_tenths_kmh / 10:.1f} km/h"
                    " reference",
                    unit["id"],
                ),
            )
        _log(
            store,
            int(unit["id"]),
            at,
            "calibrated",
            f"Calibration {code} {result} by {by['code']}"
            f" (error {measured_error_tenths_kmh / 10:+.1f} km/h)"
            + (f", next due {next_due.isoformat()}" if next_due else ""),
            by_id=int(by["id"]),
        )
        view = _finish_unit(
            store,
            actor,
            "recorder.calibrate",
            int(unit["id"]),
            {"code": unit["code"], "calibration": code, "result": result},
            at.date(),
        )
        view["calibration"] = _calibration_view(
            store, get_calibration(store, calibration_id)
        )
        view["defect_id"] = defect_id
        return view


def list_calibrations(
    store: Store, *, unit_ref: str | int | None = None, result: str | None = None
) -> list[dict[str, Any]]:
    if result is not None:
        require_choice(result, ("pass", "fail"), "calibration result")
    sql = "SELECT * FROM recorder_calibrations WHERE 1 = 1"
    params: list[Any] = []
    if unit_ref is not None:
        sql += " AND unit_id = ?"
        params.append(get_unit(store, unit_ref)["id"])
    if result is not None:
        sql += " AND result = ?"
        params.append(result)
    sql += " ORDER BY examined_at, id"
    return [_calibration_view(store, r) for r in store.all(sql, tuple(params))]


def record_download(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    period_start: datetime,
    period_end: datetime,
    file_name: str,
    checksum_sha256: str,
    size_bytes: int,
    gap_count: int = 0,
    gap_minutes: int = 0,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record a file downloaded from a fitted unit.

    The period must lie inside the unit's time on its locomotive,
    end before the download, and not overlap any earlier
    non-quarantined period for the unit; the minutes between the
    previous period and this one are derived as the coverage gap.
    The same checksum twice is the same file twice, and is refused.
    A period running past the calibration due date is recorded --
    the data exists -- but flagged as not to be relied on alone.
    """
    actor = require_actor(actor)
    at = _now(at)
    file_name = require_text(file_name, what="download file name", max_len=200)
    checksum = (
        checksum_sha256.strip().lower() if isinstance(checksum_sha256, str) else ""
    )
    if not _CHECKSUM_RE.match(checksum):
        raise ValidationError(
            f"invalid SHA-256 checksum: {checksum_sha256!r}" " (64 hex characters)"
        )
    require_int_range(size_bytes, what="file size bytes", low=1, high=10**12)
    require_int_range(gap_count, what="gap count", low=0, high=10_000)
    require_int_range(gap_minutes, what="gap minutes", low=0, high=1_000_000)
    require_int_range(retention_days, what="retention days", low=1, high=36_500)
    if (gap_count == 0) != (gap_minutes == 0):
        raise ValidationError(
            "gaps are counted and timed together: gap_count and"
            " gap_minutes are both zero or both positive"
        )
    if period_end <= period_start:
        raise ValidationError(
            f"download period {format_moment(period_start)} to"
            f" {format_moment(period_end)} does not run forwards"
        )
    if period_end > at:
        raise ValidationError(
            f"download period ends {format_moment(period_end)}, after"
            f" the download itself {format_moment(at)}"
        )
    if gap_minutes > _minutes_between(period_start, period_end):
        raise ValidationError(
            f"{gap_minutes} gap minutes cannot fit in a"
            f" {_minutes_between(period_start, period_end)}-minute period"
        )
    with store.write():
        unit = get_unit(store, ref)
        if unit["status"] not in ATTACHED_STATUSES:
            raise ConflictError(
                f"{unit['code']} is {unit['status']}; downloads are"
                " taken from a unit on its locomotive"
            )
        if period_start < _moment(unit["fitted_at"]):
            raise ValidationError(
                f"period starts {format_moment(period_start)}, before"
                f" {unit['code']} was fitted {unit['fitted_at']}; it"
                " cannot have recorded then"
            )
        capacity_bytes = int(unit["memory_capacity_mb"]) * BYTES_PER_MB
        if size_bytes > capacity_bytes:
            raise ValidationError(
                f"file is {size_bytes} bytes but {unit['code']} holds"
                f" {capacity_bytes} bytes"
                f" ({unit['memory_capacity_mb']}MB); this file did"
                " not come off this unit"
            )
        by = get_person(store, by_ref)
        _require_active(by, "downloading recorders")
        duplicate = store.one(
            "SELECT code FROM recorder_downloads WHERE checksum_sha256 = ?",
            (checksum,),
        )
        if duplicate is not None:
            raise ConflictError(
                f"this file is already download {duplicate['code']}"
                " (same SHA-256); the same file is not filed twice"
            )
        coverage_gap = 0
        for other in _downloads_of(store, int(unit["id"])):
            if other["status"] == "quarantined":
                continue
            if format_moment(period_start) < other["period_end"] and (
                other["period_start"] < format_moment(period_end)
            ):
                raise ConflictError(
                    f"period overlaps download {other['code']}"
                    f" ({other['period_start']} to {other['period_end']});"
                    " one unit, one story per minute"
                )
            if other["period_end"] <= format_moment(period_start):
                gap = _minutes_between(other["period_end"], period_start) - 1
                coverage_gap = max(0, gap)
        calibration_due = parse_stored_date(unit["calibration_due_on"])
        calibration_in_date = period_end.date() <= calibration_due
        retention_until = period_end.date() + timedelta(days=retention_days)
        code = next_code(store, "recorder_downloads", "RDL")
        try:
            download_id = store.execute(
                "INSERT INTO recorder_downloads (code, unit_id,"
                " locomotive_id, status, downloaded_at,"
                " downloaded_by_id, period_start, period_end,"
                " file_name, checksum_sha256, size_bytes, gap_count,"
                " gap_minutes, coverage_gap_minutes,"
                " calibration_due_on, calibration_in_date,"
                " retention_until, notes, created_at)"
                " VALUES (?, ?, ?, 'received', ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    unit["id"],
                    unit["locomotive_id"],
                    format_moment(at),
                    by["id"],
                    format_moment(period_start),
                    format_moment(period_end),
                    file_name,
                    checksum,
                    size_bytes,
                    gap_count,
                    gap_minutes,
                    coverage_gap,
                    unit["calibration_due_on"],
                    int(calibration_in_date),
                    retention_until.isoformat(),
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError("this file is already recorded (same SHA-256)") from exc
        _log(
            store,
            int(unit["id"]),
            at,
            "downloaded",
            f"Download {code} by {by['code']}:"
            f" {format_moment(period_start)} to"
            f" {format_moment(period_end)}, {size_bytes} bytes"
            + (f", {gap_count} gaps ({gap_minutes} min)" if gap_count else "")
            + (f", {coverage_gap} min coverage gap" if coverage_gap else "")
            + ("" if calibration_in_date else ", CALIBRATION OUT OF DATE"),
            by_id=int(by["id"]),
        )
        store.audit(
            actor,
            "recorder.download",
            "recorder_download",
            download_id,
            {"code": code, "unit": unit["code"]},
        )
        return _download_view(store, get_download(store, download_id))


def verify_download(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    checksum_sha256: str,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Re-hash the stored file against the recorded checksum.

    A match stamps the download verified (and releases a quarantined
    download back to received); a mismatch quarantines it at once --
    the file on disk is not the file that was downloaded.
    """
    actor = require_actor(actor)
    at = _now(at)
    checksum = (
        checksum_sha256.strip().lower() if isinstance(checksum_sha256, str) else ""
    )
    if not _CHECKSUM_RE.match(checksum):
        raise ValidationError(
            f"invalid SHA-256 checksum: {checksum_sha256!r}" " (64 hex characters)"
        )
    with store.write():
        row = get_download(store, ref)
        if row["status"] == "archived":
            raise ConflictError(
                f"{row['code']} is archived; archived downloads are"
                " not re-verified in place"
            )
        if at < _moment(row["downloaded_at"]):
            raise ValidationError(
                f"verification at {format_moment(at)} is before the"
                f" download {row['downloaded_at']}"
            )
        by = get_person(store, by_ref)
        _require_active(by, "verifying downloads")
        matched = checksum == row["checksum_sha256"]
        if matched:
            status = "received" if row["status"] == "quarantined" else row["status"]
            store.execute(
                "UPDATE recorder_downloads SET status = ?,"
                " verified_at = ?, verified_by_id = ?,"
                " quarantine_reason = '' WHERE id = ?",
                (status, format_moment(at), by["id"], row["id"]),
            )
            summary = f"Download {row['code']} checksum verified by {by['code']}"
        else:
            store.execute(
                "UPDATE recorder_downloads SET status = 'quarantined',"
                " verified_at = NULL, verified_by_id = NULL,"
                " quarantine_reason = ? WHERE id = ?",
                (
                    f"checksum mismatch on verification"
                    f" {format_moment(at)} by {by['code']}",
                    row["id"],
                ),
            )
            summary = f"Download {row['code']} checksum MISMATCH;" " quarantined"
        _log(
            store,
            int(row["unit_id"]),
            at,
            "verified" if matched else "quarantined",
            summary,
            by_id=int(by["id"]),
        )
        store.audit(
            actor,
            "recorder.verify",
            "recorder_download",
            int(row["id"]),
            {"code": row["code"], "matched": matched},
        )
        view = _download_view(store, get_download(store, int(row["id"])))
        view["checksum_matched"] = matched
        return view


def analyse_download(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Mark a verified download analysed, by a reviewer.

    Analysis is the act of extracting events and standing over the
    result; an unverified or quarantined file is not analysed.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_download(store, ref)
        check_transition(
            "recorder download", row["status"], "analysed", DOWNLOAD_STATUSES
        )
        if row["verified_at"] is None:
            raise ConflictError(
                f"{row['code']} has not been checksum-verified;"
                " verify it before analysis"
            )
        if at < _moment(row["verified_at"]):
            raise ValidationError(
                f"analysis at {format_moment(at)} is before the"
                f" verification {row['verified_at']}"
            )
        by = get_person(store, by_ref)
        _require_competency_any(
            store, by, REVIEWER_ROLES, at.date(), "analyse recorder downloads"
        )
        store.execute(
            "UPDATE recorder_downloads SET status = 'analysed',"
            " analysed_at = ?, analysed_by_id = ? WHERE id = ?",
            (format_moment(at), by["id"], row["id"]),
        )
        _log(
            store,
            int(row["unit_id"]),
            at,
            "analysed",
            f"Download {row['code']} analysed by {by['code']}",
            by_id=int(by["id"]),
        )
        store.audit(
            actor,
            "recorder.analyse",
            "recorder_download",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _download_view(store, get_download(store, int(row["id"])))


def quarantine_download(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Quarantine a download by hand; released only by verification."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="quarantine reason", max_len=500)
    with store.write():
        row = get_download(store, ref)
        check_transition(
            "recorder download", row["status"], "quarantined", DOWNLOAD_STATUSES
        )
        by = get_person(store, by_ref)
        _require_active(by, "quarantining downloads")
        store.execute(
            "UPDATE recorder_downloads SET status = 'quarantined',"
            " quarantine_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        _log(
            store,
            int(row["unit_id"]),
            at,
            "quarantined",
            f"Download {row['code']} quarantined by {by['code']}: {reason}",
            by_id=int(by["id"]),
        )
        store.audit(
            actor,
            "recorder.download_quarantine",
            "recorder_download",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _download_view(store, get_download(store, int(row["id"])))


def archive_download(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    archive_ref: str,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Archive an analysed download once every event is closed.

    The retention date travels with the download; archiving is
    storage, not disposal, and an archived download is immutable.
    """
    actor = require_actor(actor)
    at = _now(at)
    archive_ref = require_text(archive_ref, what="archive reference", max_len=200)
    with store.write():
        row = get_download(store, ref)
        check_transition(
            "recorder download", row["status"], "archived", DOWNLOAD_STATUSES
        )
        open_events = [
            e
            for e in _events_of_download(store, int(row["id"]))
            if e["status"] != "closed"
        ]
        if open_events:
            codes = ", ".join(str(e["code"]) for e in open_events)
            raise ConflictError(
                f"{row['code']} still has open events ({codes});"
                " close them before archiving the evidence"
            )
        if at < _moment(row["analysed_at"]):
            raise ValidationError(
                f"archiving at {format_moment(at)} is before the"
                f" analysis {row['analysed_at']}"
            )
        by = get_person(store, by_ref)
        _require_active(by, "archiving downloads")
        store.execute(
            "UPDATE recorder_downloads SET status = 'archived',"
            " archived_at = ?, archived_by_id = ?, archive_ref = ?"
            " WHERE id = ?",
            (format_moment(at), by["id"], archive_ref, row["id"]),
        )
        _log(
            store,
            int(row["unit_id"]),
            at,
            "archived",
            f"Download {row['code']} archived by {by['code']}"
            f" as {archive_ref}, retain until {row['retention_until']}",
            by_id=int(by["id"]),
        )
        store.audit(
            actor,
            "recorder.archive",
            "recorder_download",
            int(row["id"]),
            {"code": row["code"], "archive_ref": archive_ref},
        )
        return _download_view(store, get_download(store, int(row["id"])))


def list_downloads(
    store: Store,
    *,
    unit_ref: str | int | None = None,
    locomotive_ref: str | int | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(DOWNLOAD_STATUSES), "status")
    sql = "SELECT * FROM recorder_downloads WHERE 1 = 1"
    params: list[Any] = []
    if unit_ref is not None:
        sql += " AND unit_id = ?"
        params.append(get_unit(store, unit_ref)["id"])
    if locomotive_ref is not None:
        sql += " AND locomotive_id = ?"
        params.append(get_locomotive(store, locomotive_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if on is not None:
        sql += " AND substr(downloaded_at, 1, 10) = ?"
        params.append(on.isoformat())
    sql += " ORDER BY downloaded_at, id"
    return [_download_view(store, r) for r in store.all(sql, tuple(params))]


def show_download(store: Store, ref: str | int) -> dict[str, Any]:
    row = get_download(store, ref)
    view = _download_view(store, row)
    view["event_rows"] = [
        _event_view(store, e) for e in _events_of_download(store, int(row["id"]))
    ]
    return view


def _raise_incident_for_event(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    severity: str,
    occurred_at: datetime,
    description: str,
    section_id: int | None,
    station_id: int | None,
    service_id: int | None,
    locomotive_id: int,
    reported_by_id: int,
    at: datetime,
) -> int:
    incident = report_incident(
        store,
        actor,
        kind=_INCIDENT_KIND[kind],
        severity="serious" if severity == "critical" else "major",
        occurred_on=occurred_at.date(),
        occurred_min=occurred_at.hour * 60 + occurred_at.minute,
        title=f"Recorder event {code} ({kind}): {description}"[:200],
        station=station_id,
        section=section_id,
        service=service_id,
        locomotive=locomotive_id,
        reported_by=reported_by_id,
        description=(
            f"Extracted from on-train recorder download; event {code}."
            f" {description}"
        ),
        on=max(at.date(), occurred_at.date()),
    )
    return int(incident["id"])


def record_event(
    store: Store,
    actor: str | None,
    download_ref: str | int,
    *,
    kind: str,
    severity: str,
    description: str,
    extracted_by_ref: str | int,
    occurred_at: datetime,
    section_ref: str | int | None = None,
    station_ref: str | int | None = None,
    service_ref: str | int | None = None,
    service_date: date | None = None,
    driver_ref: str | int | None = None,
    speed_tenths_kmh: int | None = None,
    deceleration_tenths: int | None = None,
    overrun_m: int | None = None,
    gap_minutes: int | None = None,
    raise_incident: bool = False,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Extract one event from a download; severity floors apply.

    The event must fall inside the download period.  Against a
    service, the cross-checks are the railway's own: the service's
    formation must be hauled by the locomotive the recorder was on,
    the moment must fall inside the service's booked window, the
    section and station must be on its route, and a named driver
    must be the rostered driver.  An overspeed's limit is the
    section's limit, snapshotted; a claimed speed at or under it is
    not an overspeed and is refused, not filed.
    """
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, EVENT_KINDS, "event kind")
    severity = require_choice(severity, SEVERITIES, "severity")
    description = require_text(description, what="event description", max_len=500)
    # Kind-specific measures, exactly as washout costs are fenced.
    if kind == "overspeed":
        if section_ref is None:
            raise ValidationError("an overspeed names its section")
        if speed_tenths_kmh is None:
            raise ValidationError("an overspeed needs its recorded speed")
    if kind == "harsh_braking" and deceleration_tenths is None:
        raise ValidationError("harsh braking needs its deceleration")
    if kind == "station_overrun":
        if station_ref is None:
            raise ValidationError("a station overrun names its station")
        if overrun_m is None:
            raise ValidationError("a station overrun needs its overrun distance")
    if kind == "data_gap" and gap_minutes is None:
        raise ValidationError("a data gap needs its length in minutes")
    if (
        kind == "signal_passed_at_danger"
        and section_ref is None
        and station_ref is None
    ):
        raise ValidationError("a signal passed at danger names its section or station")
    if deceleration_tenths is not None and kind != "harsh_braking":
        raise ValidationError(f"deceleration belongs to harsh braking, not {kind}")
    if overrun_m is not None and kind != "station_overrun":
        raise ValidationError(
            f"overrun distance belongs to a station overrun, not {kind}"
        )
    if gap_minutes is not None and kind != "data_gap":
        raise ValidationError(f"gap minutes belong to a data gap, not {kind}")
    if speed_tenths_kmh is not None and kind == "data_gap":
        raise ValidationError("a data gap has no recorded speed; that is the point")
    if speed_tenths_kmh is not None:
        require_int_range(
            speed_tenths_kmh, what="speed tenths of km/h", low=0, high=2000
        )
    if deceleration_tenths is not None:
        require_int_range(
            deceleration_tenths, what="deceleration tenths of m/s^2", low=1, high=50
        )
    if overrun_m is not None:
        require_int_range(overrun_m, what="overrun metres", low=1, high=10_000)
    if gap_minutes is not None:
        require_int_range(gap_minutes, what="gap minutes", low=1, high=1_000_000)
    with store.write():
        download = get_download(store, download_ref)
        if download["status"] in ("archived", "quarantined"):
            raise ConflictError(
                f"{download['code']} is {download['status']}; events"
                " are extracted from a live download"
            )
        if not (
            _moment(download["period_start"])
            <= occurred_at
            <= _moment(download["period_end"])
        ):
            raise ValidationError(
                f"event at {format_moment(occurred_at)} is outside"
                f" {download['code']}'s period"
                f" {download['period_start']} to {download['period_end']}"
            )
        extractor = get_person(store, extracted_by_ref)
        _require_active(extractor, "extracting recorder events")
        section = get_section(store, section_ref) if section_ref is not None else None
        station = get_station(store, station_ref) if station_ref is not None else None
        limit_tenths = int(section["speed_limit_kmh"]) * 10 if section else None
        excess_tenths = None
        if speed_tenths_kmh is not None and limit_tenths is not None:
            excess_tenths = speed_tenths_kmh - limit_tenths
        if kind == "overspeed":
            if excess_tenths is None or excess_tenths <= 0:
                raise ValidationError(
                    f"{(speed_tenths_kmh or 0) / 10:.1f} km/h on"
                    f" {section['code'] if section else '?'} is not over"
                    f" its {(limit_tenths or 0) / 10:.1f} km/h limit;"
                    " that is not an overspeed"
                )
        service = None
        if service_ref is not None:
            service = get_service(store, service_ref, on=service_date)
            formation = get_formation(store, int(service["formation_id"]))
            if int(formation["locomotive_id"]) != int(download["locomotive_id"]):
                raise ValidationError(
                    f"service {service['code']} is hauled by"
                    f" {_loco_number(store, formation['locomotive_id'])},"
                    f" but {download['code']} came off"
                    f" {_loco_number(store, download['locomotive_id'])}"
                )
            if occurred_at.date().isoformat() != service["service_date"]:
                raise ValidationError(
                    f"event on {occurred_at.date().isoformat()} is not"
                    f" on service {service['code']}'s date"
                    f" {service['service_date']}"
                )
            minute = occurred_at.hour * 60 + occurred_at.minute
            if not service["depart_min"] <= minute <= service["arrive_min"]:
                raise ValidationError(
                    f"event at {format_moment(occurred_at)} is outside"
                    f" service {service['code']}'s booked window"
                )
            route = sections_between(
                store,
                int(service["from_station_id"]),
                int(service["to_station_id"]),
            )
            if section is not None and int(section["id"]) not in {
                int(s["id"]) for s in route
            }:
                raise ValidationError(
                    f"section {section['code']} is not on service"
                    f" {service['code']}'s route"
                )
            if station is not None:
                ends = [
                    get_station(store, int(service["from_station_id"])),
                    get_station(store, int(service["to_station_id"])),
                ]
                low = min(int(e["milepost_m"]) for e in ends)
                high = max(int(e["milepost_m"]) for e in ends)
                if not low <= int(station["milepost_m"]) <= high:
                    raise ValidationError(
                        f"station {station['code']} is not on service"
                        f" {service['code']}'s route"
                    )
        driver = None
        if driver_ref is not None:
            driver = get_person(store, driver_ref)
            if service is not None:
                rostered = store.one(
                    "SELECT id FROM roster_assignments"
                    " WHERE service_id = ? AND person_id = ?"
                    " AND role = 'driver'"
                    " AND status IN ('assigned', 'confirmed')",
                    (service["id"], driver["id"]),
                )
                if rostered is None:
                    raise ConflictError(
                        f"{driver['code']} was not the rostered driver"
                        f" of {service['code']} {service['service_date']};"
                        " the event is not laid at their door"
                    )
            else:
                require_competency(store, driver, "driver", occurred_at.date())
        duplicate = store.one(
            "SELECT code FROM recorder_events WHERE download_id = ?"
            " AND kind = ? AND occurred_at = ?"
            " AND section_id IS ? AND station_id IS ?",
            (
                download["id"],
                kind,
                format_moment(occurred_at),
                int(section["id"]) if section else None,
                int(station["id"]) if station else None,
            ),
        )
        if duplicate is not None:
            raise ConflictError(
                f"this event is already {duplicate['code']} on"
                f" {download['code']}; one extraction per event"
            )
        floor = severity_floor(
            kind,
            excess_tenths=excess_tenths,
            limit_tenths=limit_tenths,
            deceleration_tenths=deceleration_tenths,
            overrun_m=overrun_m,
            gap_minutes=gap_minutes,
        )
        if _SEVERITY_RANK[severity] < _SEVERITY_RANK[floor]:
            severity = floor
        code = next_code(store, "recorder_events", "REV")
        incident_id = None
        if severity == "critical" or raise_incident:
            incident_id = _raise_incident_for_event(
                store,
                actor,
                code=code,
                kind=kind,
                severity=severity,
                occurred_at=occurred_at,
                description=description,
                section_id=int(section["id"]) if section else None,
                station_id=int(station["id"]) if station else None,
                service_id=int(service["id"]) if service else None,
                locomotive_id=int(download["locomotive_id"]),
                reported_by_id=int(extractor["id"]),
                at=at,
            )
        event_id = store.execute(
            "INSERT INTO recorder_events (code, download_id,"
            " locomotive_id, kind, severity, status, occurred_at,"
            " section_id, station_id, service_id, driver_id,"
            " speed_tenths_kmh, limit_tenths_kmh, excess_tenths_kmh,"
            " deceleration_tenths, overrun_m, gap_minutes,"
            " description, extracted_by_id, incident_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'unreviewed', ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                download["id"],
                download["locomotive_id"],
                kind,
                severity,
                format_moment(occurred_at),
                int(section["id"]) if section else None,
                int(station["id"]) if station else None,
                int(service["id"]) if service else None,
                int(driver["id"]) if driver else None,
                speed_tenths_kmh,
                limit_tenths,
                excess_tenths,
                deceleration_tenths,
                overrun_m,
                gap_minutes,
                description,
                extractor["id"],
                incident_id,
                now_iso(),
            ),
        )
        _log(
            store,
            int(download["unit_id"]),
            at,
            "event",
            f"{severity} event {code} ({kind}) at"
            f" {format_moment(occurred_at)}: {description}",
            by_id=int(extractor["id"]),
        )
        store.audit(
            actor,
            "recorder.event",
            "recorder_event",
            event_id,
            {"code": code, "kind": kind, "severity": severity},
        )
        return _event_view(store, get_event(store, event_id))


def _finish_event(
    store: Store,
    actor: str,
    action: str,
    event_id: int,
    details: dict[str, Any],
) -> dict[str, Any]:
    store.audit(actor, action, "recorder_event", event_id, details)
    return _event_view(store, get_event(store, event_id))


def review_event(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    notes: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Review an unreviewed event; never the driver reviewing themself."""
    actor = require_actor(actor)
    at = _now(at)
    notes = require_text(notes, what="review notes", max_len=1000)
    with store.write():
        event = get_event(store, ref)
        check_transition("recorder event", event["status"], "reviewed", EVENT_STATUSES)
        if at < _moment(event["occurred_at"]):
            raise ValidationError(
                f"review at {format_moment(at)} is before the event"
                f" {event['occurred_at']}"
            )
        reviewer = get_person(store, by_ref)
        _require_competency_any(
            store, reviewer, REVIEWER_ROLES, at.date(), "review recorder events"
        )
        if event["driver_id"] is not None and int(event["driver_id"]) == int(
            reviewer["id"]
        ):
            raise ConflictError(
                f"{reviewer['code']} was driving; a driver does not"
                " review their own recorder event"
            )
        store.execute(
            "UPDATE recorder_events SET status = 'reviewed',"
            " reviewed_at = ?, reviewed_by_id = ?, review_notes = ?"
            " WHERE id = ?",
            (format_moment(at), reviewer["id"], notes, event["id"]),
        )
        download = get_download(store, int(event["download_id"]))
        _log(
            store,
            int(download["unit_id"]),
            at,
            "event_reviewed",
            f"Event {event['code']} reviewed by {reviewer['code']}",
            by_id=int(reviewer["id"]),
        )
        return _finish_event(
            store,
            actor,
            "recorder.event_review",
            int(event["id"]),
            {"code": event["code"], "by": reviewer["code"]},
        )


def escalate_event(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    severity: str,
    reason: str,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Raise an event's severity on review; lowering is not offered."""
    actor = require_actor(actor)
    at = _now(at)
    severity = require_choice(severity, SEVERITIES, "severity")
    reason = require_text(reason, what="escalation reason", max_len=500)
    with store.write():
        event = get_event(store, ref)
        if event["status"] not in ("unreviewed", "reviewed"):
            raise ConflictError(
                f"{event['code']} is {event['status']}; severity is"
                " settled once an event is actioned"
            )
        if _SEVERITY_RANK[severity] <= _SEVERITY_RANK[event["severity"]]:
            raise ValidationError(
                f"{event['code']} is already {event['severity']};"
                " severity is escalated, never talked down"
            )
        by = get_person(store, by_ref)
        _require_competency_any(
            store, by, REVIEWER_ROLES, at.date(), "escalate recorder events"
        )
        incident_id = event["incident_id"]
        if severity == "critical" and incident_id is None:
            incident_id = _raise_incident_for_event(
                store,
                actor,
                code=str(event["code"]),
                kind=str(event["kind"]),
                severity=severity,
                occurred_at=_moment(event["occurred_at"]),
                description=f"{event['description']} (escalated: {reason})",
                section_id=event["section_id"],
                station_id=event["station_id"],
                service_id=event["service_id"],
                locomotive_id=int(event["locomotive_id"]),
                reported_by_id=int(by["id"]),
                at=at,
            )
        store.execute(
            "UPDATE recorder_events SET severity = ?, incident_id = ?" " WHERE id = ?",
            (severity, incident_id, event["id"]),
        )
        download = get_download(store, int(event["download_id"]))
        _log(
            store,
            int(download["unit_id"]),
            at,
            "event_escalated",
            f"Event {event['code']} escalated to {severity}"
            f" by {by['code']}: {reason}",
            by_id=int(by["id"]),
        )
        return _finish_event(
            store,
            actor,
            "recorder.event_escalate",
            int(event["id"]),
            {"code": event["code"], "severity": severity},
        )


def action_event(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    action: str,
    owner_ref: str | int,
    due_on: date,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Give a reviewed event an owned, dated action."""
    actor = require_actor(actor)
    at = _now(at)
    action = require_text(action, what="action", max_len=1000)
    if due_on < at.date():
        raise ValidationError(
            f"action due {due_on.isoformat()} is before today"
            f" {at.date().isoformat()}"
        )
    with store.write():
        event = get_event(store, ref)
        check_transition("recorder event", event["status"], "actioned", EVENT_STATUSES)
        by = get_person(store, by_ref)
        _require_competency_any(
            store, by, REVIEWER_ROLES, at.date(), "action recorder events"
        )
        owner = get_person(store, owner_ref)
        _require_active(owner, "owning recorder actions")
        store.execute(
            "UPDATE recorder_events SET status = 'actioned',"
            " action_text = ?, action_owner_id = ?,"
            " action_due_on = ?, actioned_at = ? WHERE id = ?",
            (action, owner["id"], due_on.isoformat(), format_moment(at), event["id"]),
        )
        download = get_download(store, int(event["download_id"]))
        _log(
            store,
            int(download["unit_id"]),
            at,
            "event_actioned",
            f"Event {event['code']} actioned to {owner['code']}"
            f" by {due_on.isoformat()}: {action}",
            by_id=int(by["id"]),
        )
        return _finish_event(
            store,
            actor,
            "recorder.event_action",
            int(event["id"]),
            {"code": event["code"], "owner": owner["code"]},
        )


def close_event(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    closure: str,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Close a reviewed or actioned event, guards applied.

    Critical events are never closed straight from review.  A linked
    defect must be resolved and a linked incident closed first, so
    the recorder book cannot declare done what the incident book
    still has open.  Major and critical events from a download taken
    while calibration was out of date need an incident to carry
    them; the recorder's word alone does not close them.
    """
    actor = require_actor(actor)
    at = _now(at)
    closure = require_text(closure, what="closure", max_len=1000)
    with store.write():
        event = get_event(store, ref)
        check_transition("recorder event", event["status"], "closed", EVENT_STATUSES)
        if event["status"] == "reviewed" and event["severity"] == "critical":
            raise ConflictError(
                f"{event['code']} is critical; it is actioned and"
                " worked, not closed straight from review"
            )
        if (
            event["status"] == "reviewed"
            and event["severity"] == "major"
            and event["incident_id"] is None
            and event["defect_id"] is None
        ):
            raise ConflictError(
                f"{event['code']} is major with no incident or defect;"
                " action it, or link the record that carries it"
            )
        download = get_download(store, int(event["download_id"]))
        if (
            not download["calibration_in_date"]
            and event["severity"] in ("major", "critical")
            and event["incident_id"] is None
        ):
            raise ConflictError(
                f"{event['code']} comes from {download['code']}, taken"
                " while calibration was out of date; link an incident"
                " to carry it before closing"
            )
        if event["defect_id"] is not None:
            defect = get_defect(store, int(event["defect_id"]))
            if defect["status"] != "resolved":
                raise ConflictError(
                    f"{event['code']} raised defect #{defect['id']},"
                    f" still {defect['status']}; resolve the defect,"
                    " then the event"
                )
        if event["incident_id"] is not None:
            incident = get_incident(store, int(event["incident_id"]))
            if incident["status"] != "closed":
                raise ConflictError(
                    f"{event['code']} is carried by incident"
                    f" {incident['code']}, still {incident['status']};"
                    " close the incident, then the event"
                )
        by = get_person(store, by_ref)
        _require_competency_any(
            store, by, REVIEWER_ROLES, at.date(), "close recorder events"
        )
        if event["driver_id"] is not None and int(event["driver_id"]) == int(by["id"]):
            raise ConflictError(
                f"{by['code']} was driving; a driver does not close"
                " their own recorder event"
            )
        store.execute(
            "UPDATE recorder_events SET status = 'closed',"
            " closed_at = ?, closed_by_id = ?, closure = ?"
            " WHERE id = ?",
            (format_moment(at), by["id"], closure, event["id"]),
        )
        _log(
            store,
            int(download["unit_id"]),
            at,
            "event_closed",
            f"Event {event['code']} closed by {by['code']}: {closure}",
            by_id=int(by["id"]),
        )
        return _finish_event(
            store,
            actor,
            "recorder.event_close",
            int(event["id"]),
            {"code": event["code"], "by": by["code"]},
        )


def link_incident(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    incident_ref: str | int,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Link an event to an existing incident on the same locomotive."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        event = get_event(store, ref)
        if event["status"] == "closed":
            raise ConflictError(f"{event['code']} is closed; its links are settled")
        if event["incident_id"] is not None:
            raise ConflictError(
                f"{event['code']} already links incident"
                f" {get_incident(store, int(event['incident_id']))['code']}"
            )
        incident = get_incident(store, incident_ref)
        if incident["locomotive_id"] is not None and int(
            incident["locomotive_id"]
        ) != int(event["locomotive_id"]):
            raise ValidationError(
                f"incident {incident['code']} is about"
                f" {_loco_number(store, incident['locomotive_id'])},"
                f" not {_loco_number(store, event['locomotive_id'])}"
            )
        by = get_person(store, by_ref)
        _require_active(by, "linking recorder events")
        store.execute(
            "UPDATE recorder_events SET incident_id = ? WHERE id = ?",
            (incident["id"], event["id"]),
        )
        download = get_download(store, int(event["download_id"]))
        _log(
            store,
            int(download["unit_id"]),
            at,
            "event_linked",
            f"Event {event['code']} linked to incident"
            f" {incident['code']} by {by['code']}",
            by_id=int(by["id"]),
        )
        return _finish_event(
            store,
            actor,
            "recorder.event_link_incident",
            int(event["id"]),
            {"code": event["code"], "incident": incident["code"]},
        )


def raise_event_defect(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Raise a maintenance defect from an event (critical = safety)."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        event = get_event(store, ref)
        if event["status"] == "closed":
            raise ConflictError(f"{event['code']} is closed; its links are settled")
        if event["defect_id"] is not None:
            raise ConflictError(
                f"{event['code']} already raised defect" f" #{event['defect_id']}"
            )
        by = get_person(store, by_ref)
        _require_active(by, "raising defects from recorder events")
        defect = report_defect(
            store,
            actor,
            title=(
                f"Recorder event {event['code']} ({event['kind']}) on"
                f" {_loco_number(store, event['locomotive_id'])}:"
                f" {event['description']}"
            )[:200],
            severity=_DEFECT_SEVERITY[str(event["severity"])],
            locomotive=int(event["locomotive_id"]),
            reported_on=at.date(),
        )
        store.execute(
            "UPDATE recorder_events SET defect_id = ? WHERE id = ?",
            (defect["id"], event["id"]),
        )
        download = get_download(store, int(event["download_id"]))
        _log(
            store,
            int(download["unit_id"]),
            at,
            "event_linked",
            f"Event {event['code']} raised defect #{defect['id']}"
            f" ({defect['severity']})",
            by_id=int(by["id"]),
        )
        return _finish_event(
            store,
            actor,
            "recorder.event_defect",
            int(event["id"]),
            {"code": event["code"], "defect_id": int(defect["id"])},
        )


def link_defect(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    defect_id: int,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Link an event to an existing defect on the same locomotive."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        event = get_event(store, ref)
        if event["status"] == "closed":
            raise ConflictError(f"{event['code']} is closed; its links are settled")
        if event["defect_id"] is not None:
            raise ConflictError(
                f"{event['code']} already links defect #{event['defect_id']}"
            )
        defect = get_defect(store, defect_id)
        if defect["locomotive_id"] is None or int(defect["locomotive_id"]) != int(
            event["locomotive_id"]
        ):
            raise ValidationError(
                f"defect #{defect_id} is not on"
                f" {_loco_number(store, event['locomotive_id'])}"
            )
        by = get_person(store, by_ref)
        _require_active(by, "linking recorder events")
        store.execute(
            "UPDATE recorder_events SET defect_id = ? WHERE id = ?",
            (defect_id, event["id"]),
        )
        download = get_download(store, int(event["download_id"]))
        _log(
            store,
            int(download["unit_id"]),
            at,
            "event_linked",
            f"Event {event['code']} linked to defect #{defect_id}" f" by {by['code']}",
            by_id=int(by["id"]),
        )
        return _finish_event(
            store,
            actor,
            "recorder.event_link_defect",
            int(event["id"]),
            {"code": event["code"], "defect_id": defect_id},
        )


def list_events(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    severity: str | None = None,
    locomotive_ref: str | int | None = None,
    driver_ref: str | int | None = None,
    download_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(EVENT_STATUSES), "status")
    if kind is not None:
        require_choice(kind, EVENT_KINDS, "event kind")
    if severity is not None:
        require_choice(severity, SEVERITIES, "severity")
    sql = "SELECT * FROM recorder_events WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if severity is not None:
        sql += " AND severity = ?"
        params.append(severity)
    if locomotive_ref is not None:
        sql += " AND locomotive_id = ?"
        params.append(get_locomotive(store, locomotive_ref)["id"])
    if driver_ref is not None:
        sql += " AND driver_id = ?"
        params.append(get_person(store, driver_ref)["id"])
    if download_ref is not None:
        sql += " AND download_id = ?"
        params.append(get_download(store, download_ref)["id"])
    if on is not None:
        sql += " AND substr(occurred_at, 1, 10) = ?"
        params.append(on.isoformat())
    sql += " ORDER BY occurred_at, id"
    return [_event_view(store, r) for r in store.all(sql, tuple(params))]


def show_event(store: Store, ref: str | int) -> dict[str, Any]:
    return _event_view(store, get_event(store, ref))


def log_note(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    summary: str,
    by_ref: str | int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """A free note on the unit's log; stage entries cannot be forged."""
    actor = require_actor(actor)
    at = _now(at)
    summary = require_text(summary, what="note summary", max_len=500)
    with store.write():
        unit = get_unit(store, ref)
        by_id = None
        if by_ref is not None:
            by_id = int(get_person(store, by_ref)["id"])
        _log(store, int(unit["id"]), at, "note", summary, by_id=by_id)
        return _finish_unit(
            store,
            actor,
            "recorder.note",
            int(unit["id"]),
            {"code": unit["code"]},
            at.date(),
        )


def list_units(
    store: Store,
    *,
    status: str | None = None,
    locomotive_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, tuple(UNIT_STATUSES), "status")
    sql = "SELECT * FROM recorder_units WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if locomotive_ref is not None:
        sql += " AND locomotive_id = ?"
        params.append(get_locomotive(store, locomotive_ref)["id"])
    sql += " ORDER BY code"
    return [_unit_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_unit(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    unit = get_unit(store, ref)
    view = _unit_view(store, unit, on)
    unit_id = int(unit["id"])
    view["download_rows"] = [
        _download_view(store, d) for d in _downloads_of(store, unit_id)
    ]
    view["calibration_rows"] = list_calibrations(store, unit_ref=unit_id)
    view["event_rows"] = [
        _event_view(store, e)
        for e in store.all(
            "SELECT e.* FROM recorder_events e"
            " JOIN recorder_downloads d ON d.id = e.download_id"
            " WHERE d.unit_id = ? ORDER BY e.occurred_at, e.id",
            (unit_id,),
        )
    ]
    view["log"] = [
        {
            "at": entry["at"],
            "stage": entry["stage"],
            "summary": entry["summary"],
            "by": _person_code(store, entry["by_id"]),
        }
        for entry in _rows(store, "recorder_log", "unit_id", unit_id, "at, id")
    ]
    return view


def compliance(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    unit = get_unit(store, ref)
    problems = _unit_problems(store, unit, on)
    return {
        "code": unit["code"],
        "serial": unit["serial"],
        "status": unit["status"],
        "locomotive": _loco_number(store, unit["locomotive_id"]),
        "on": on.isoformat(),
        "compliant": not problems,
        "problems": problems,
        "due": due_state(store, unit, on),
    }


def locomotive_recorder(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """The recorder answer for one locomotive, fitness included.

    ``reliance_blocked`` names why this locomotive's recorder
    evidence cannot currently be relied on: no unit fitted, a
    faulty or quarantined unit, calibration out of date, or a
    download overdue long enough that memory may have overwritten.
    """
    on = on or date.today()
    loco = get_locomotive(store, ref)
    unit = _attached_unit(store, int(loco["id"]))
    blocked: list[str] = []
    if unit is None:
        blocked.append(f"{loco['number']} carries no recorder")
    else:
        if unit["status"] != "fitted":
            blocked.append(f"recorder {unit['code']} is {unit['status']}")
        state = due_state(store, unit, on)
        if state["calibration_overdue"]:
            blocked.append(
                f"recorder {unit['code']} calibration overdue since"
                f" {unit['calibration_due_on']}"
            )
        if state["download_overdue"]:
            blocked.append(
                f"recorder {unit['code']} download overdue since"
                f" {state['download_due_on']}"
            )
    defects = open_blocking_defects(store, "locomotive", int(loco["id"]))
    return {
        "locomotive": loco["number"],
        "name": loco["name"],
        "status": loco["status"],
        "on": on.isoformat(),
        "recorder": _unit_view(store, unit, on) if unit else None,
        "reliance_blocked": blocked,
        "unfit_reasons": locomotive_fitness(loco, on),
        "open_blocking_defects": [
            {"id": d["id"], "severity": d["severity"], "title": d["title"]}
            for d in defects
        ],
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """The shed list: overdue downloads, calibrations, bare engines."""
    on = on or date.today()
    units = store.all(
        "SELECT * FROM recorder_units WHERE status != 'withdrawn'" " ORDER BY code"
    )
    views = [_unit_view(store, u, on) for u in units]
    overdue_downloads = [v for v in views if v["due"]["download_overdue"]]
    overdue_calibrations = [v for v in views if v["due"]["calibration_overdue"]]
    due_soon = [
        v
        for v in views
        if (v["due"]["download_due_soon"] or v["due"]["calibration_due_soon"])
        and v not in overdue_downloads
        and v not in overdue_calibrations
    ]
    bare = []
    for loco in store.all(
        "SELECT * FROM locomotives WHERE status = 'operational'" " ORDER BY number"
    ):
        if _attached_unit(store, int(loco["id"])) is None:
            bare.append(str(loco["number"]))
    unreviewed = store.all(
        "SELECT * FROM recorder_events WHERE status = 'unreviewed'"
        " ORDER BY occurred_at, id"
    )
    retention_due = [
        _download_view(store, d)
        for d in store.all(
            "SELECT * FROM recorder_downloads"
            " WHERE retention_until < ? ORDER BY retention_until, id",
            (on.isoformat(),),
        )
    ]
    return {
        "on": on.isoformat(),
        "units": len(views),
        "fitted_units": sum(1 for v in views if v["status"] == "fitted"),
        "overdue_downloads": overdue_downloads,
        "overdue_download_count": len(overdue_downloads),
        "overdue_calibrations": overdue_calibrations,
        "overdue_calibration_count": len(overdue_calibrations),
        "due_soon": due_soon,
        "due_soon_count": len(due_soon),
        "operational_locomotives_without_recorder": bare,
        "unreviewed_events": len(unreviewed),
        "unreviewed_critical_events": sum(
            1 for e in unreviewed if e["severity"] == "critical"
        ),
        "retention_due_downloads": retention_due,
        "retention_due_count": len(retention_due),
    }


def overspeed_league(
    store: Store, *, since: date | None = None, until: date | None = None
) -> dict[str, Any]:
    """Overspeeds by locomotive and by driver, worst excess first.

    Only events with a named driver appear in the driver table; an
    unattributed overspeed still counts against the locomotive.
    """
    sql = "SELECT * FROM recorder_events WHERE kind = 'overspeed'"
    params: list[Any] = []
    if since is not None:
        sql += " AND substr(occurred_at, 1, 10) >= ?"
        params.append(since.isoformat())
    if until is not None:
        sql += " AND substr(occurred_at, 1, 10) <= ?"
        params.append(until.isoformat())
    rows = store.all(sql, tuple(params))

    def league(key: str, label: Any) -> list[dict[str, Any]]:
        grouped: dict[Any, dict[str, Any]] = {}
        for row in rows:
            if row[key] is None:
                continue
            entry = grouped.setdefault(
                row[key],
                {
                    "overspeeds": 0,
                    "critical": 0,
                    "major": 0,
                    "worst_excess_tenths": 0,
                    "total_excess_tenths": 0,
                },
            )
            entry["overspeeds"] += 1
            if row["severity"] in ("critical", "major"):
                entry[str(row["severity"])] += 1
            excess = int(row["excess_tenths_kmh"] or 0)
            entry["worst_excess_tenths"] = max(
                int(entry["worst_excess_tenths"]), excess
            )
            entry["total_excess_tenths"] = int(entry["total_excess_tenths"]) + excess
        table = []
        for ident, entry in grouped.items():
            table.append(
                {
                    "name": label(ident),
                    "overspeeds": entry["overspeeds"],
                    "critical": entry["critical"],
                    "major": entry["major"],
                    "worst_excess_kmh": int(entry["worst_excess_tenths"]) / 10,
                    "mean_excess_kmh": round(
                        int(entry["total_excess_tenths"])
                        / int(entry["overspeeds"])
                        / 10,
                        1,
                    ),
                }
            )
        table.sort(key=lambda e: (-int(e["overspeeds"]), -float(e["worst_excess_kmh"])))
        return table

    return {
        "since": since.isoformat() if since else None,
        "until": until.isoformat() if until else None,
        "overspeed_events": len(rows),
        "by_locomotive": league(
            "locomotive_id", lambda ident: _loco_number(store, ident)
        ),
        "by_driver": league("driver_id", lambda ident: _person_code(store, ident)),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Fleet summary: units, downloads, events, calibration, costs."""
    on = on or date.today()
    units = store.all("SELECT * FROM recorder_units ORDER BY code")
    downloads = store.all("SELECT * FROM recorder_downloads ORDER BY downloaded_at, id")
    events = store.all("SELECT * FROM recorder_events ORDER BY occurred_at, id")
    calibrations = store.all(
        "SELECT * FROM recorder_calibrations ORDER BY examined_at, id"
    )
    by_status: dict[str, int] = {}
    for unit in units:
        by_status[str(unit["status"])] = by_status.get(str(unit["status"]), 0) + 1
    events_by_kind: dict[str, int] = {}
    events_by_severity: dict[str, int] = {}
    events_by_status: dict[str, int] = {}
    for event in events:
        events_by_kind[str(event["kind"])] = (
            events_by_kind.get(str(event["kind"]), 0) + 1
        )
        events_by_severity[str(event["severity"])] = (
            events_by_severity.get(str(event["severity"]), 0) + 1
        )
        events_by_status[str(event["status"])] = (
            events_by_status.get(str(event["status"]), 0) + 1
        )
    cost_cents = sum(int(c["cost_cents"]) for c in calibrations)
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "units": len(units),
        "units_by_status": by_status,
        "downloads": len(downloads),
        "downloads_archived": sum(1 for d in downloads if d["status"] == "archived"),
        "downloads_quarantined": sum(
            1 for d in downloads if d["status"] == "quarantined"
        ),
        "downloads_incomplete": sum(
            1 for d in downloads if d["gap_count"] or d["coverage_gap_minutes"]
        ),
        "downloads_calibration_out_of_date": sum(
            1 for d in downloads if not d["calibration_in_date"]
        ),
        "download_bytes": sum(int(d["size_bytes"]) for d in downloads),
        "gap_minutes_declared": sum(int(d["gap_minutes"]) for d in downloads),
        "coverage_gap_minutes": sum(int(d["coverage_gap_minutes"]) for d in downloads),
        "events": len(events),
        "events_by_kind": events_by_kind,
        "events_by_severity": events_by_severity,
        "events_by_status": events_by_status,
        "open_critical_events": sum(
            1 for e in events if e["severity"] == "critical" and e["status"] != "closed"
        ),
        "calibrations": len(calibrations),
        "calibrations_passed": sum(1 for c in calibrations if c["result"] == "pass"),
        "calibrations_failed": sum(1 for c in calibrations if c["result"] == "fail"),
        "calibration_cost_cents": cost_cents,
        "calibration_cost": format_money(cost_cents),
        "overdue_download_count": due["overdue_download_count"],
        "overdue_calibration_count": due["overdue_calibration_count"],
        "operational_locomotives_without_recorder": due[
            "operational_locomotives_without_recorder"
        ],
        "retention_due_count": due["retention_due_count"],
        "overspeed_league": overspeed_league(store),
        "due": due,
    }
