"""Actual running: what really happened to a confirmed service.

Planning says when a train should run; this module records when it
did. Recording an actual closes the service out — ``ran`` and
``part_cancelled`` complete it, ``cancelled`` cancels it — so the
timetable and the record of the day can never disagree about whether
a train ran.

Delay is attributed, not just totalled. Each delay event names a
cause (locomotive, crew, signalling, weather, passengers,
infrastructure, late inbound stock, other), optionally where it
happened, and how many minutes it cost. Attributed minutes may not
exceed the gross time actually lost — late departure plus any extra
running time — so the report can state honestly how much delay is
explained, how much was recovered en route, and how much is still
unattributed.

The punctuality report rolls a window up: trains ran, on-time share
(arrival within five minutes), average departure/arrival delay,
cancellations by reason, and delay minutes by cause. ``missing``
lists confirmed services in a window with no actual recorded, the
signalman's end-of-day chase list.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_station
from .mutations import require_actor
from .store import Store, now_iso
from .trains import get_service
from .values import format_time, require_int_range, require_text

OUTCOMES = ("ran", "part_cancelled", "cancelled")
CAUSE_CODES = (
    "locomotive",
    "crew",
    "signalling",
    "weather",
    "passengers",
    "infrastructure",
    "late_inbound",
    "other",
)
CANCEL_REASONS = (
    "locomotive_failure",
    "crew_unavailable",
    "infrastructure",
    "weather",
    "operational",
    "other",
)
ON_TIME_TOLERANCE_MIN = 5
MIN_TURNAROUND_MIN = 20


def _delay_totals(store: Store, actual_id: int) -> tuple[int, dict[str, int]]:
    rows = store.all(
        "SELECT cause_code, SUM(minutes) AS total FROM delay_events"
        " WHERE actual_id = ? GROUP BY cause_code",
        (actual_id,),
    )
    by_cause = {r["cause_code"]: int(r["total"]) for r in rows}
    return sum(by_cause.values()), by_cause


def _gross_lost_min(service: dict[str, Any], actual: dict[str, Any]) -> int:
    """Minutes actually lost: late start plus extra running time."""
    if actual["actual_depart_min"] is None:
        return 0
    lost = max(0, int(actual["actual_depart_min"]) - int(service["depart_min"]))
    if actual["actual_arrive_min"] is not None:
        booked = int(service["arrive_min"]) - int(service["depart_min"])
        ran = int(actual["actual_arrive_min"]) - int(actual["actual_depart_min"])
        lost += max(0, ran - booked)
    return lost


def _actual_view(
    store: Store, service: dict[str, Any], actual: dict[str, Any]
) -> dict[str, Any]:
    attributed, by_cause = _delay_totals(store, int(actual["id"]))
    depart_delay = (
        int(actual["actual_depart_min"]) - int(service["depart_min"])
        if actual["actual_depart_min"] is not None
        else None
    )
    arrive_delay = (
        int(actual["actual_arrive_min"]) - int(service["arrive_min"])
        if actual["actual_arrive_min"] is not None
        else None
    )
    gross = _gross_lost_min(service, actual)
    view: dict[str, Any] = {
        "service": service["code"],
        "service_date": service["service_date"],
        "service_status": service["status"],
        "outcome": actual["outcome"],
        "booked_depart": format_time(int(service["depart_min"])),
        "booked_arrive": format_time(int(service["arrive_min"])),
        "actual_depart": format_time(int(actual["actual_depart_min"]))
        if actual["actual_depart_min"] is not None
        else None,
        "actual_arrive": format_time(int(actual["actual_arrive_min"]))
        if actual["actual_arrive_min"] is not None
        else None,
        "depart_delay_min": depart_delay,
        "arrive_delay_min": arrive_delay,
        "on_time": (
            arrive_delay <= ON_TIME_TOLERANCE_MIN if arrive_delay is not None else None
        ),
        "reason_code": actual["reason_code"] or None,
        "gross_lost_min": gross,
        "attributed_min": attributed,
        "unattributed_min": gross - attributed,
        "recovered_min": (
            max(0, gross - max(0, arrive_delay)) if arrive_delay is not None else 0
        ),
        "delay_by_cause": by_cause,
        "notes": actual["notes"],
        "amended": actual["amended_at"] is not None,
    }
    view["knock_on"] = _knock_on(store, service, actual)
    return view


def _knock_on(
    store: Store, service: dict[str, Any], actual: dict[str, Any]
) -> dict[str, Any] | None:
    """The formation's next booked train that day, if the turn is tight."""
    if actual["actual_arrive_min"] is None:
        return None
    nxt = store.one(
        "SELECT * FROM services WHERE formation_id = ? AND service_date = ?"
        " AND id <> ? AND status IN ('planned', 'confirmed')"
        " AND depart_min >= ? ORDER BY depart_min LIMIT 1",
        (
            service["formation_id"],
            service["service_date"],
            service["id"],
            service["arrive_min"],
        ),
    )
    if nxt is None:
        return None
    available = int(nxt["depart_min"]) - int(actual["actual_arrive_min"])
    return {
        "next_service": nxt["code"],
        "next_depart": format_time(int(nxt["depart_min"])),
        "turnaround_available_min": available,
        "turnaround_minimum_min": MIN_TURNAROUND_MIN,
        "at_risk": available < MIN_TURNAROUND_MIN,
    }


def _get_actual(store: Store, service_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM service_actuals WHERE service_id = ?", (service_id,)
    )


def record_actual(
    store: Store,
    actor: str | None,
    service_ref: str | int,
    *,
    on: date | None = None,
    outcome: str = "ran",
    actual_depart_min: int | None = None,
    actual_arrive_min: int | None = None,
    reason_code: str = "",
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if outcome not in OUTCOMES:
        raise ValidationError(f"outcome must be one of {OUTCOMES}: {outcome!r}")
    if outcome == "ran":
        if actual_depart_min is None or actual_arrive_min is None:
            raise ValidationError("a ran actual needs --depart and --arrive")
        if reason_code:
            raise ValidationError("a ran actual takes no --reason-code")
    elif outcome == "part_cancelled":
        if actual_depart_min is None or actual_arrive_min is not None:
            raise ValidationError(
                "a part-cancelled actual needs --depart and no --arrive"
            )
    else:  # cancelled
        if actual_depart_min is not None or actual_arrive_min is not None:
            raise ValidationError("a cancelled actual takes no times")
    if outcome != "ran":
        if reason_code not in CANCEL_REASONS:
            raise ValidationError(
                f"--reason-code must be one of {CANCEL_REASONS}: {reason_code!r}"
            )
    for value, what in (
        (actual_depart_min, "actual departure"),
        (actual_arrive_min, "actual arrival"),
    ):
        if value is not None:
            require_int_range(value, what=what, low=0, high=1439)
    if (
        actual_depart_min is not None
        and actual_arrive_min is not None
        and actual_arrive_min <= actual_depart_min
    ):
        raise ValidationError("actual arrival must be after actual departure")
    with store.write():
        service = get_service(store, service_ref, on=on)
        if service["status"] != "confirmed":
            raise ConflictError(
                f"service {service['code']} on {service['service_date']} is"
                f" {service['status']}; only a confirmed service can be"
                " recorded as run"
            )
        if _get_actual(store, int(service["id"])) is not None:
            raise ConflictError(
                f"service {service['code']} already has an actual recorded;"
                " amend it instead"
            )
        try:
            actual_id = store.execute(
                "INSERT INTO service_actuals (service_id, outcome,"
                " actual_depart_min, actual_arrive_min, reason_code, notes,"
                " recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    service["id"],
                    outcome,
                    actual_depart_min,
                    actual_arrive_min,
                    reason_code,
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"service {service['code']} already has an actual"
            ) from exc
        new_status = "cancelled" if outcome == "cancelled" else "completed"
        store.execute(
            "UPDATE services SET status = ? WHERE id = ?",
            (new_status, service["id"]),
        )
        store.audit(
            actor,
            "actual.record",
            "service",
            int(service["id"]),
            {"outcome": outcome, "actual_id": actual_id},
        )
        actual = _get_actual(store, int(service["id"]))
        if actual is None:  # pragma: no cover - just inserted
            raise ConflictError("actual vanished during insert")
        return _actual_view(store, get_service(store, int(service["id"])), actual)


def show_actual(
    store: Store, service_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    service = get_service(store, service_ref, on=on)
    actual = _get_actual(store, int(service["id"]))
    if actual is None:
        raise NotFoundError(
            f"no actual recorded for service {service['code']}"
            f" on {service['service_date']}"
        )
    return _actual_view(store, service, actual)


def amend_actual(
    store: Store,
    actor: str | None,
    service_ref: str | int,
    *,
    on: date | None = None,
    actual_depart_min: int | None = None,
    actual_arrive_min: int | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Correct recorded times; the outcome itself never changes."""
    actor = require_actor(actor)
    reason = require_text(reason, what="amendment reason")
    if actual_depart_min is None and actual_arrive_min is None:
        raise ValidationError("give --depart and/or --arrive to amend")
    with store.write():
        service = get_service(store, service_ref, on=on)
        actual = _get_actual(store, int(service["id"]))
        if actual is None:
            raise NotFoundError(
                f"no actual recorded for service {service['code']}"
                f" on {service['service_date']}"
            )
        if actual["outcome"] == "cancelled":
            raise ConflictError("a cancelled actual has no times to amend")
        depart = (
            actual_depart_min
            if actual_depart_min is not None
            else actual["actual_depart_min"]
        )
        arrive = (
            actual_arrive_min
            if actual_arrive_min is not None
            else actual["actual_arrive_min"]
        )
        if actual["outcome"] == "part_cancelled" and actual_arrive_min is not None:
            raise ValidationError("a part-cancelled actual has no arrival")
        if arrive is not None and depart is not None and arrive <= depart:
            raise ValidationError("actual arrival must be after actual departure")
        # Attributed delay must still fit inside the corrected gross loss.
        corrected = dict(actual)
        corrected["actual_depart_min"] = depart
        corrected["actual_arrive_min"] = arrive
        attributed, _ = _delay_totals(store, int(actual["id"]))
        if attributed > _gross_lost_min(service, corrected):
            raise ConflictError(
                f"{attributed}min of delay is already attributed, more than"
                " the corrected times lost; the amendment cannot stand"
            )
        store.execute(
            "UPDATE service_actuals SET actual_depart_min = ?,"
            " actual_arrive_min = ?, amended_at = ? WHERE id = ?",
            (depart, arrive, now_iso(), actual["id"]),
        )
        store.audit(
            actor,
            "actual.amend",
            "service",
            int(service["id"]),
            {"reason": reason},
        )
        updated = _get_actual(store, int(service["id"]))
        if updated is None:  # pragma: no cover - just updated
            raise ConflictError("actual vanished during amendment")
        return _actual_view(store, service, updated)


def add_delay(
    store: Store,
    actor: str | None,
    service_ref: str | int,
    *,
    on: date | None = None,
    minutes: int,
    cause_code: str,
    station_ref: str | int | None = None,
    description: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if cause_code not in CAUSE_CODES:
        raise ValidationError(f"cause must be one of {CAUSE_CODES}: {cause_code!r}")
    require_int_range(minutes, what="delay minutes", low=1, high=600)
    with store.write():
        service = get_service(store, service_ref, on=on)
        actual = _get_actual(store, int(service["id"]))
        if actual is None:
            raise NotFoundError(
                f"no actual recorded for service {service['code']}"
                f" on {service['service_date']}; record the actual first"
            )
        if actual["outcome"] == "cancelled":
            raise ConflictError("a cancelled train accrues no delay events")
        station_id = None
        if station_ref is not None:
            station_id = int(get_station(store, station_ref)["id"])
        attributed, _ = _delay_totals(store, int(actual["id"]))
        gross = _gross_lost_min(service, actual)
        if attributed + minutes > gross:
            raise ConflictError(
                f"attributing {minutes}min would exceed the {gross}min"
                f" actually lost ({attributed}min already attributed)"
            )
        delay_id = store.execute(
            "INSERT INTO delay_events (actual_id, station_id, minutes,"
            " cause_code, description, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                actual["id"],
                station_id,
                minutes,
                cause_code,
                description.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "actual.delay",
            "service",
            int(service["id"]),
            {"cause": cause_code, "minutes": minutes, "delay_id": delay_id},
        )
        return _actual_view(store, service, actual)


def list_delays(
    store: Store, service_ref: str | int, *, on: date | None = None
) -> list[dict[str, Any]]:
    service = get_service(store, service_ref, on=on)
    actual = _get_actual(store, int(service["id"]))
    if actual is None:
        raise NotFoundError(
            f"no actual recorded for service {service['code']}"
            f" on {service['service_date']}"
        )
    rows = store.all(
        "SELECT d.*, s.code AS station_code FROM delay_events d"
        " LEFT JOIN stations s ON s.id = d.station_id"
        " WHERE d.actual_id = ? ORDER BY d.id",
        (actual["id"],),
    )
    return [
        {
            "id": r["id"],
            "minutes": r["minutes"],
            "cause": r["cause_code"],
            "station": r["station_code"],
            "description": r["description"],
        }
        for r in rows
    ]


def missing_actuals(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    """Confirmed services in the window with no actual recorded."""
    if to_date < from_date:
        raise ValidationError("window end is before its start")
    rows = store.all(
        "SELECT s.* FROM services s"
        " LEFT JOIN service_actuals a ON a.service_id = s.id"
        " WHERE s.status = 'confirmed' AND a.id IS NULL"
        " AND s.service_date BETWEEN ? AND ?"
        " ORDER BY s.service_date, s.depart_min, s.code",
        (from_date.isoformat(), to_date.isoformat()),
    )
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "missing": [
            {
                "service": r["code"],
                "service_date": r["service_date"],
                "depart": format_time(int(r["depart_min"])),
                "arrive": format_time(int(r["arrive_min"])),
                "kind": r["kind"],
            }
            for r in rows
        ],
        "missing_count": len(rows),
    }


def punctuality_report(
    store: Store, *, from_date: date, to_date: date
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT s.code, s.service_date, s.depart_min, s.arrive_min,"
        " a.id AS actual_id, a.outcome, a.actual_depart_min,"
        " a.actual_arrive_min, a.reason_code"
        " FROM service_actuals a JOIN services s ON s.id = a.service_id"
        " WHERE s.service_date BETWEEN ? AND ?"
        " ORDER BY s.service_date, s.depart_min",
        (from_date.isoformat(), to_date.isoformat()),
    )
    ran = [r for r in rows if r["outcome"] == "ran"]
    part = [r for r in rows if r["outcome"] == "part_cancelled"]
    cancelled = [r for r in rows if r["outcome"] == "cancelled"]
    arrive_delays = [int(r["actual_arrive_min"]) - int(r["arrive_min"]) for r in ran]
    depart_delays = [
        int(r["actual_depart_min"]) - int(r["depart_min"]) for r in ran + part
    ]
    on_time = sum(1 for d in arrive_delays if d <= ON_TIME_TOLERANCE_MIN)
    by_reason: dict[str, int] = {}
    for r in part + cancelled:
        by_reason[r["reason_code"]] = by_reason.get(r["reason_code"], 0) + 1
    cause_rows = store.all(
        "SELECT d.cause_code, SUM(d.minutes) AS total, COUNT(*) AS events"
        " FROM delay_events d"
        " JOIN service_actuals a ON a.id = d.actual_id"
        " JOIN services s ON s.id = a.service_id"
        " WHERE s.service_date BETWEEN ? AND ?"
        " GROUP BY d.cause_code ORDER BY total DESC",
        (from_date.isoformat(), to_date.isoformat()),
    )
    worst = sorted(
        (
            {
                "service": r["code"],
                "service_date": r["service_date"],
                "arrive_delay_min": int(r["actual_arrive_min"]) - int(r["arrive_min"]),
            }
            for r in ran
        ),
        key=lambda w: -w["arrive_delay_min"],
    )[:5]
    total = len(rows)
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "recorded": total,
        "ran": len(ran),
        "part_cancelled": len(part),
        "cancelled": len(cancelled),
        "cancellation_rate_percent": (
            round(100.0 * (len(part) + len(cancelled)) / total, 1) if total else 0.0
        ),
        "on_time": on_time,
        "on_time_percent": round(100.0 * on_time / len(ran), 1) if ran else 0.0,
        "average_depart_delay_min": (
            round(sum(depart_delays) / len(depart_delays), 1) if depart_delays else 0.0
        ),
        "average_arrive_delay_min": (
            round(sum(arrive_delays) / len(arrive_delays), 1) if arrive_delays else 0.0
        ),
        "cancellations_by_reason": by_reason,
        "delay_by_cause": [
            {
                "cause": r["cause_code"],
                "minutes": int(r["total"]),
                "events": int(r["events"]),
            }
            for r in cause_rows
        ],
        "attributed_delay_min": sum(int(r["total"]) for r in cause_rows),
        "worst_arrivals": worst,
    }
