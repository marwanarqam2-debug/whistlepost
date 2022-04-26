"""Seasonal timetable patterns: one pattern, many dated services.

A heritage line runs the same train every Saturday of the season.
A pattern captures that train once — formation, route, booked times,
the weekdays it runs and the season window — and ``generate`` turns
it into real dated services through the ordinary planning checks, so
a generated train is held to exactly the same fitness, weather and
single-line conflict rules as a hand-planned one.

Generation is idempotent: every generated service is recorded against
its pattern and date, so re-running a window creates nothing twice,
and a generated service that was later cancelled is not silently
resurrected. Dates that cannot be planned (formation unfit that day,
a conflicting charter, a weather closure) are reported with their
reason and left ungenerated, so fixing the cause and re-running
fills just the gaps.

Per-date exceptions override the pattern for one day: ``cancelled``
(a gala replaces the ordinary train, engineering work) or ``retimed``
(the same train at different booked times). An exception never edits
a service that has already been generated; it governs generation.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from . import trains
from .errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_station, sections_between
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_time, normalize_code, require_int_range, require_text

PATTERN_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
EXCEPTION_KINDS = ("cancelled", "retimed")
# Monday is bit 0 ... Sunday is bit 6, matching date.weekday().
WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MAX_GENERATE_DAYS = 400


def parse_weekdays(text: str) -> int:
    """Parse 'sat,sun' (or 'weekend'/'daily'/'weekdays') into a mask."""
    aliases = {
        "daily": 0b1111111,
        "weekdays": 0b0011111,
        "weekend": 0b1100000,
    }
    cleaned = text.strip().lower() if isinstance(text, str) else ""
    if cleaned in aliases:
        return aliases[cleaned]
    mask = 0
    for part in cleaned.split(","):
        name = part.strip()[:3]
        if name not in WEEKDAY_NAMES:
            raise ValidationError(
                f"unknown weekday: {part!r} (use mon,tue,wed,thu,fri,sat,sun)"
            )
        mask |= 1 << WEEKDAY_NAMES.index(name)
    if not mask:
        raise ValidationError("a pattern must run on at least one weekday")
    return mask


def format_weekdays(mask: int) -> list[str]:
    return [name for i, name in enumerate(WEEKDAY_NAMES) if mask & (1 << i)]


def _runs_on(pattern: dict[str, Any], day: date) -> bool:
    return bool(int(pattern["weekdays_mask"]) & (1 << day.weekday()))


def get_pattern(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "timetable_patterns",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="pattern code"),
    )
    if row is None:
        raise NotFoundError(f"no such timetable pattern: {ref!r}")
    return row


def _pattern_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    formation = trains.get_formation(store, row["formation_id"])
    start = get_station(store, row["from_station_id"])
    end = get_station(store, row["to_station_id"])
    generated = store.one(
        "SELECT COUNT(*) AS n FROM pattern_generations WHERE pattern_id = ?",
        (row["id"],),
    )
    exceptions = store.one(
        "SELECT COUNT(*) AS n FROM pattern_exceptions WHERE pattern_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "formation": formation["code"],
        "from_station": start["code"],
        "to_station": end["code"],
        "depart": format_time(row["depart_min"]),
        "arrive": format_time(row["arrive_min"]),
        "duration_min": row["arrive_min"] - row["depart_min"],
        "kind": row["kind"],
        "weekdays": format_weekdays(int(row["weekdays_mask"])),
        "season_start": row["season_start"],
        "season_end": row["season_end"],
        "status": row["status"],
        "generated_services": int(generated["n"]) if generated else 0,
        "exceptions": int(exceptions["n"]) if exceptions else 0,
        "notes": row["notes"],
    }


def create_pattern(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    formation_ref: str | int,
    from_station: str | int,
    to_station: str | int,
    depart_min: int,
    arrive_min: int,
    weekdays_mask: int,
    season_start: date,
    season_end: date,
    kind: str = "timetabled",
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="pattern code")
    name = require_text(name, what="pattern name")
    if kind not in trains.SERVICE_KINDS:
        raise ValidationError(f"kind must be one of {trains.SERVICE_KINDS}: {kind!r}")
    require_int_range(depart_min, what="departure", low=0, high=1439)
    require_int_range(arrive_min, what="arrival", low=0, high=1439)
    if arrive_min <= depart_min:
        raise ValidationError("arrival must be after departure")
    require_int_range(weekdays_mask, what="weekdays mask", low=1, high=127)
    if season_end < season_start:
        raise ValidationError("season end is before its start")
    if (season_end - season_start).days > 3 * 366:
        raise ValidationError("a pattern season is at most three years")
    with store.write():
        formation = trains.get_formation(store, formation_ref)
        if formation["status"] == "disbanded":
            raise FitnessError(f"formation {formation['code']} is disbanded")
        start = get_station(store, from_station)
        end = get_station(store, to_station)
        if start["id"] == end["id"]:
            raise ValidationError("a pattern needs two different stations")
        # The pattern code becomes the service code on each date, so it
        # must not collide with another live pattern's generated trains
        # at overlapping times; same code is refused outright by UNIQUE.
        try:
            pattern_id = store.execute(
                "INSERT INTO timetable_patterns (code, name, formation_id,"
                " from_station_id, to_station_id, depart_min, arrive_min,"
                " kind, weekdays_mask, season_start, season_end, notes,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    formation["id"],
                    start["id"],
                    end["id"],
                    depart_min,
                    arrive_min,
                    kind,
                    weekdays_mask,
                    season_start.isoformat(),
                    season_end.isoformat(),
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"timetable pattern {code} already exists"
            ) from exc
        store.audit(
            actor, "pattern.create", "timetable_pattern", pattern_id, {"code": code}
        )
        return _pattern_view(store, get_pattern(store, pattern_id))


def list_patterns(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in PATTERN_STATUSES:
        raise ValidationError(f"unknown pattern status: {status!r}")
    sql = "SELECT * FROM timetable_patterns WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY code"
    return [_pattern_view(store, r) for r in store.all(sql, tuple(params))]


def show_pattern(store: Store, ref: str | int) -> dict[str, Any]:
    return _pattern_view(store, get_pattern(store, ref))


def set_pattern_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_pattern(store, ref)
        check_transition("pattern", row["status"], status, PATTERN_STATUSES)
        if status == "active":
            formation = trains.get_formation(store, row["formation_id"])
            if formation["status"] != "ready":
                raise FitnessError(
                    f"formation {formation['code']} is {formation['status']},"
                    " not ready; a pattern cannot go active on it"
                )
        store.execute(
            "UPDATE timetable_patterns SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "pattern.status",
            "timetable_pattern",
            row["id"],
            {"from": row["status"], "to": status},
        )
        return _pattern_view(store, get_pattern(store, row["id"]))


def _exception_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "date": row["exception_date"],
        "kind": row["kind"],
        "depart": format_time(row["depart_min"])
        if row["depart_min"] is not None
        else None,
        "arrive": format_time(row["arrive_min"])
        if row["arrive_min"] is not None
        else None,
        "reason": row["reason"],
    }


def add_exception(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date,
    kind: str,
    depart_min: int | None = None,
    arrive_min: int | None = None,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in EXCEPTION_KINDS:
        raise ValidationError(f"exception kind must be one of {EXCEPTION_KINDS}")
    if kind == "retimed":
        if depart_min is None or arrive_min is None:
            raise ValidationError("a retimed exception needs --depart and --arrive")
        require_int_range(depart_min, what="departure", low=0, high=1439)
        require_int_range(arrive_min, what="arrival", low=0, high=1439)
        if arrive_min <= depart_min:
            raise ValidationError("arrival must be after departure")
    elif depart_min is not None or arrive_min is not None:
        raise ValidationError("a cancelled exception takes no times")
    with store.write():
        pattern = get_pattern(store, ref)
        if pattern["status"] == "retired":
            raise ConflictError(f"pattern {pattern['code']} is retired")
        if not (pattern["season_start"] <= on.isoformat() <= pattern["season_end"]):
            raise ValidationError(
                f"{on} is outside the season"
                f" {pattern['season_start']}..{pattern['season_end']}"
            )
        if not _runs_on(pattern, on):
            raise ValidationError(
                f"pattern {pattern['code']} does not run on {on}"
                f" ({WEEKDAY_NAMES[on.weekday()]})"
            )
        generated = store.one(
            "SELECT service_id FROM pattern_generations"
            " WHERE pattern_id = ? AND service_date = ?",
            (pattern["id"], on.isoformat()),
        )
        if generated is not None:
            raise ConflictError(
                f"the {on} service is already generated;"
                " cancel or amend that service itself"
            )
        try:
            exc_id = store.execute(
                "INSERT INTO pattern_exceptions (pattern_id, exception_date,"
                " kind, depart_min, arrive_min, reason, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    pattern["id"],
                    on.isoformat(),
                    kind,
                    depart_min,
                    arrive_min,
                    reason.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"pattern {pattern['code']} already has an exception on {on}"
            ) from exc
        store.audit(
            actor,
            "pattern.exception",
            "timetable_pattern",
            pattern["id"],
            {"date": on.isoformat(), "kind": kind},
        )
        row = store.one("SELECT * FROM pattern_exceptions WHERE id = ?", (exc_id,))
        if row is None:  # pragma: no cover - just inserted above
            raise ConflictError("exception vanished during insert")
        return {"pattern": pattern["code"], "exception": _exception_view(row)}


def list_exceptions(store: Store, ref: str | int) -> list[dict[str, Any]]:
    pattern = get_pattern(store, ref)
    rows = store.all(
        "SELECT * FROM pattern_exceptions WHERE pattern_id = ?"
        " ORDER BY exception_date",
        (pattern["id"],),
    )
    return [_exception_view(r) for r in rows]


def remove_exception(
    store: Store, actor: str | None, ref: str | int, *, on: date
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        pattern = get_pattern(store, ref)
        row = store.one(
            "SELECT * FROM pattern_exceptions"
            " WHERE pattern_id = ? AND exception_date = ?",
            (pattern["id"], on.isoformat()),
        )
        if row is None:
            raise NotFoundError(f"pattern {pattern['code']} has no exception on {on}")
        store.execute("DELETE FROM pattern_exceptions WHERE id = ?", (row["id"],))
        store.audit(
            actor,
            "pattern.exception_remove",
            "timetable_pattern",
            pattern["id"],
            {"date": on.isoformat()},
        )
        return {"pattern": pattern["code"], "removed": _exception_view(row)}


def _window(
    pattern: dict[str, Any], from_date: date, to_date: date
) -> tuple[date, date]:
    if to_date < from_date:
        raise ValidationError("window end is before its start")
    if (to_date - from_date).days > MAX_GENERATE_DAYS:
        raise ValidationError(f"generate at most {MAX_GENERATE_DAYS} days at a time")
    start = max(from_date, date.fromisoformat(pattern["season_start"]))
    end = min(to_date, date.fromisoformat(pattern["season_end"]))
    return start, end


def _planned_dates(
    store: Store, pattern: dict[str, Any], start: date, end: date
) -> list[dict[str, Any]]:
    """Every date the pattern would run in the window, exceptions applied."""
    exceptions = {
        r["exception_date"]: r
        for r in store.all(
            "SELECT * FROM pattern_exceptions WHERE pattern_id = ?",
            (pattern["id"],),
        )
    }
    generated = {
        r["service_date"]: r["service_id"]
        for r in store.all(
            "SELECT * FROM pattern_generations WHERE pattern_id = ?",
            (pattern["id"],),
        )
    }
    days: list[dict[str, Any]] = []
    day = start
    while day <= end:
        if _runs_on(pattern, day):
            exc = exceptions.get(day.isoformat())
            entry: dict[str, Any] = {
                "date": day.isoformat(),
                "weekday": WEEKDAY_NAMES[day.weekday()],
                "depart_min": pattern["depart_min"],
                "arrive_min": pattern["arrive_min"],
                "exception": exc["kind"] if exc else None,
                "generated_service_id": generated.get(day.isoformat()),
            }
            if exc is not None and exc["kind"] == "retimed":
                entry["depart_min"] = exc["depart_min"]
                entry["arrive_min"] = exc["arrive_min"]
            days.append(entry)
        day += timedelta(days=1)
    return days


def preview_pattern(
    store: Store, ref: str | int, *, from_date: date, to_date: date
) -> dict[str, Any]:
    """Dry run: dates, exceptions, and conflicts with existing services."""
    pattern = get_pattern(store, ref)
    start, end = _window(pattern, from_date, to_date)
    sections = sections_between(
        store, pattern["from_station_id"], pattern["to_station_id"]
    )
    days = []
    for entry in _planned_dates(store, pattern, start, end):
        conflicts: list[str] = []
        if entry["exception"] != "cancelled" and not entry["generated_service_id"]:
            conflicts = trains.service_conflicts(
                store,
                service_date=date.fromisoformat(entry["date"]),
                formation_id=int(pattern["formation_id"]),
                sections=sections,
                depart_min=int(entry["depart_min"]),
                arrive_min=int(entry["arrive_min"]),
            )
        days.append(
            {
                "date": entry["date"],
                "weekday": entry["weekday"],
                "depart": format_time(int(entry["depart_min"])),
                "arrive": format_time(int(entry["arrive_min"])),
                "exception": entry["exception"],
                "already_generated": entry["generated_service_id"] is not None,
                "conflicts": conflicts,
            }
        )
    return {"pattern": pattern["code"], "status": pattern["status"], "days": days}


def generate_services(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    from_date: date,
    to_date: date,
) -> dict[str, Any]:
    """Create the pattern's services in the window, skipping what exists.

    Each date is planned in its own transaction through
    ``trains.plan_service``; a date that fails its checks is reported
    and left ungenerated rather than aborting the whole window.
    """
    actor = require_actor(actor)
    pattern = get_pattern(store, ref)
    if pattern["status"] != "active":
        raise ConflictError(
            f"pattern {pattern['code']} is {pattern['status']};"
            " only an active pattern generates services"
        )
    start, end = _window(pattern, from_date, to_date)
    created: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for entry in _planned_dates(store, pattern, start, end):
        day = date.fromisoformat(entry["date"])
        if entry["exception"] == "cancelled":
            skipped.append({"date": entry["date"], "reason": "exception: cancelled"})
            continue
        if entry["generated_service_id"] is not None:
            skipped.append({"date": entry["date"], "reason": "already generated"})
            continue
        existing = store.one(
            "SELECT id FROM services WHERE code = ? AND service_date = ?",
            (pattern["code"], entry["date"]),
        )
        if existing is not None:
            skipped.append(
                {
                    "date": entry["date"],
                    "reason": "a service with this code already exists that day",
                }
            )
            continue
        try:
            service = trains.plan_service(
                store,
                actor,
                code=pattern["code"],
                service_date=day,
                formation_ref=int(pattern["formation_id"]),
                from_station=int(pattern["from_station_id"]),
                to_station=int(pattern["to_station_id"]),
                depart_min=int(entry["depart_min"]),
                arrive_min=int(entry["arrive_min"]),
                kind=pattern["kind"],
            )
        except (FitnessError, ConflictError) as exc:
            failed.append({"date": entry["date"], "reason": exc.message})
            continue
        with store.write():
            store.execute(
                "INSERT INTO pattern_generations"
                " (pattern_id, service_date, service_id, created_at)"
                " VALUES (?, ?, ?, ?)",
                (pattern["id"], entry["date"], service["id"], now_iso()),
            )
            store.audit(
                actor,
                "pattern.generate",
                "timetable_pattern",
                pattern["id"],
                {"date": entry["date"], "service": service["code"]},
            )
        created.append(
            {
                "date": entry["date"],
                "service_id": service["id"],
                "depart": service["depart"],
                "arrive": service["arrive"],
            }
        )
    return {
        "pattern": pattern["code"],
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "created": created,
        "skipped": skipped,
        "failed": failed,
        "created_count": len(created),
        "skipped_count": len(skipped),
        "failed_count": len(failed),
    }


def pattern_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    """Per-pattern generation and running outcome over a window."""
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = []
    for pattern in store.all("SELECT * FROM timetable_patterns ORDER BY code"):
        stats = store.one(
            "SELECT COUNT(*) AS generated,"
            " SUM(CASE WHEN s.status = 'completed' THEN 1 ELSE 0 END) AS completed,"
            " SUM(CASE WHEN s.status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled,"
            " SUM(CASE WHEN s.status IN ('planned','confirmed')"
            "     THEN 1 ELSE 0 END) AS upcoming"
            " FROM pattern_generations g JOIN services s ON s.id = g.service_id"
            " WHERE g.pattern_id = ? AND g.service_date BETWEEN ? AND ?",
            (pattern["id"], from_date.isoformat(), to_date.isoformat()),
        )
        stats = stats or {}
        exceptions = store.one(
            "SELECT COUNT(*) AS n FROM pattern_exceptions"
            " WHERE pattern_id = ? AND exception_date BETWEEN ? AND ?",
            (pattern["id"], from_date.isoformat(), to_date.isoformat()),
        )
        rows.append(
            {
                "pattern": pattern["code"],
                "status": pattern["status"],
                "generated": int(stats.get("generated") or 0),
                "completed": int(stats.get("completed") or 0),
                "cancelled": int(stats.get("cancelled") or 0),
                "upcoming": int(stats.get("upcoming") or 0),
                "exceptions": int(exceptions["n"]) if exceptions else 0,
            }
        )
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "patterns": rows,
        "total_generated": sum(r["generated"] for r in rows),
    }
