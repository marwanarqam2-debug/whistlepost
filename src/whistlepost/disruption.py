"""Disruption and recovery: the day the line stops.

Heritage lines run on goodwill and a single track, so one failed
locomotive or fallen tree bends the whole day.  A disruption is
declared against exactly one place -- a section or a station -- for
a window on one operating day.  Declaring it does not silently
rewrite the timetable: the affected live services are derived from
the route each service actually traverses, and the duty manager
then applies a recovery decision to each one exactly once (cancel,
delay by a stated number of minutes, short-turn at a station with a
loop, retime, substitute a bus, or record it as unaffected).

The rules keep the record honest.  A service can only be assessed
while the disruption is live and only if its route really touches
the blocked place inside the window.  Cancelling through a
disruption moves the service itself to ``cancelled``; a short turn
must name a loop station on the service's own route, short of its
destination, because a train cannot turn where there is nowhere to
run round.  Passenger announcements are logged with the next
promised update, and a disruption cannot be cleared while a live
affected service still has no recovery decision -- clearing means
the railway has a plan for every train it touched, not merely that
the tree is off the line.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station, sections_between
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .trains import get_service
from .values import format_time, require_int_range, require_text

KINDS = (
    "locomotive_failure",
    "infrastructure",
    "weather",
    "trespass",
    "points_failure",
    "level_crossing",
    "crew_shortage",
    "other",
)
IMPACTS = (
    "cancelled",
    "delayed",
    "short_turned",
    "retimed",
    "bus_substituted",
    "unaffected",
)
CHANNELS = ("station_pa", "on_train", "website", "social", "poster")
STATUSES: dict[str, tuple[str, ...]] = {
    "declared": ("recovering", "cleared", "stood_down"),
    "recovering": ("cleared", "stood_down"),
    "cleared": (),
    "stood_down": (),
}
LIVE_STATUSES = ("declared", "recovering")


def get_disruption(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "disruptions", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such disruption: {ref!r}")
    return row


def _place(store: Store, row: dict[str, Any]) -> tuple[str, str]:
    if row["section_id"] is not None:
        section = get_section(store, int(row["section_id"]))
        return "section", str(section["code"])
    station = get_station(store, int(row["station_id"]))
    return "station", str(station["code"])


def _assessments(store: Store, disruption_id: int) -> list[dict[str, Any]]:
    rows = store.all(
        "SELECT ds.*, s.code AS service_code, s.service_date,"
        " s.depart_min, s.arrive_min, s.status AS service_status"
        " FROM disruption_services ds"
        " JOIN services s ON s.id = ds.service_id"
        " WHERE ds.disruption_id = ? ORDER BY s.depart_min, s.code",
        (disruption_id,),
    )
    result = []
    for row in rows:
        turn = None
        if row["turn_station_id"] is not None:
            turn = get_station(store, int(row["turn_station_id"]))["code"]
        result.append(
            {
                "service": row["service_code"],
                "service_date": row["service_date"],
                "depart": format_time(int(row["depart_min"])),
                "arrive": format_time(int(row["arrive_min"])),
                "service_status": row["service_status"],
                "impact": row["impact"],
                "delay_minutes": row["delay_minutes"],
                "turn_station": turn,
                "note": row["note"],
            }
        )
    return result


def affected_services(store: Store, row: dict[str, Any]) -> list[dict[str, Any]]:
    """Live services whose route touches the blocked place in-window.

    A service is affected when it runs on the disruption day, is
    still planned or confirmed, overlaps the window from declaration
    to the expected (or actual) clearance, and either traverses the
    blocked section or starts/ends at the blocked station.  Services
    already assessed are still listed, flagged, so the manager sees
    what remains undecided.
    """
    end_min = row["cleared_min"] or row["expected_clear_min"] or 1439
    assessed = {
        int(r["service_id"]): str(r["impact"])
        for r in store.all(
            "SELECT service_id, impact FROM disruption_services"
            " WHERE disruption_id = ?",
            (row["id"],),
        )
    }
    services = store.all(
        "SELECT * FROM services WHERE service_date = ?"
        " AND status IN ('planned', 'confirmed')"
        " AND depart_min < ? AND ? < arrive_min"
        " ORDER BY depart_min, code",
        (row["starts_on"], int(end_min), int(row["starts_min"])),
    )
    result = []
    for service in services:
        if row["section_id"] is not None:
            sections = sections_between(
                store,
                int(service["from_station_id"]),
                int(service["to_station_id"]),
            )
            touches = any(int(s["id"]) == int(row["section_id"]) for s in sections)
        else:
            touches = int(row["station_id"]) in (
                int(service["from_station_id"]),
                int(service["to_station_id"]),
            )
        if not touches:
            continue
        start = get_station(store, int(service["from_station_id"]))
        end = get_station(store, int(service["to_station_id"]))
        result.append(
            {
                "service": service["code"],
                "from_station": start["code"],
                "to_station": end["code"],
                "depart": format_time(int(service["depart_min"])),
                "arrive": format_time(int(service["arrive_min"])),
                "kind": service["kind"],
                "status": service["status"],
                "impact": assessed.get(int(service["id"])),
                "decided": int(service["id"]) in assessed,
            }
        )
    return result


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    place_kind, place = _place(store, row)
    affected = affected_services(store, row)
    announcements = store.all(
        "SELECT * FROM disruption_announcements"
        " WHERE disruption_id = ? ORDER BY announced_min, id",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "place_kind": place_kind,
        "place": place,
        "starts_on": row["starts_on"],
        "starts_at": format_time(int(row["starts_min"])),
        "expected_clear_at": (
            format_time(int(row["expected_clear_min"]))
            if row["expected_clear_min"] is not None
            else None
        ),
        "cleared_at": (
            format_time(int(row["cleared_min"]))
            if row["cleared_min"] is not None
            else None
        ),
        "status": row["status"],
        "summary": row["summary"],
        "affected_services": affected,
        "undecided": sum(1 for a in affected if not a["decided"]),
        "assessments": _assessments(store, int(row["id"])),
        "announcements": [
            {
                "announced_at": format_time(int(a["announced_min"])),
                "channel": a["channel"],
                "message": a["message"],
                "next_update_at": (
                    format_time(int(a["next_update_min"]))
                    if a["next_update_min"] is not None
                    else None
                ),
            }
            for a in announcements
        ],
    }


def declare(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    on: date,
    starts_min: int,
    summary: str,
    section_ref: str | int | None = None,
    station_ref: str | int | None = None,
    expected_clear_min: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in KINDS:
        raise ValidationError(f"disruption kind must be one of {', '.join(KINDS)}")
    if (section_ref is None) == (station_ref is None):
        raise ValidationError(
            "a disruption is declared against exactly one section or station"
        )
    require_int_range(starts_min, what="start time", low=0, high=1439)
    if expected_clear_min is not None:
        require_int_range(
            expected_clear_min, what="expected clearance", low=0, high=1439
        )
        if expected_clear_min <= starts_min:
            raise ValidationError("expected clearance is after the start")
    summary = require_text(summary, what="disruption summary", max_len=300)
    with store.write():
        section_id = station_id = None
        if section_ref is not None:
            section_id = int(get_section(store, section_ref)["id"])
        else:
            station_id = int(get_station(store, station_ref or "")["id"])
        clash = store.one(
            "SELECT code FROM disruptions WHERE starts_on = ?"
            " AND status IN ('declared', 'recovering')"
            " AND section_id IS ? AND station_id IS ?",
            (on.isoformat(), section_id, station_id),
        )
        if clash is not None:
            raise ConflictError(
                f"{clash['code']} is already live at that place on {on};"
                " work that disruption instead of declaring a second"
            )
        code = next_code(store, "disruptions", "DIS")
        disruption_id = store.execute(
            "INSERT INTO disruptions (code, kind, section_id, station_id,"
            " starts_on, starts_min, expected_clear_min, status, summary,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'declared', ?, ?)",
            (
                code,
                kind,
                section_id,
                station_id,
                on.isoformat(),
                starts_min,
                expected_clear_min,
                summary,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "disruption.declare",
            "disruption",
            disruption_id,
            {"code": code, "kind": kind, "on": on.isoformat()},
        )
        return _view(store, get_disruption(store, disruption_id))


def assess(
    store: Store,
    actor: str | None,
    disruption_ref: str | int,
    *,
    service_ref: str | int,
    impact: str,
    delay_minutes: int = 0,
    turn_station_ref: str | int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Apply one recovery decision to one affected service, once."""
    actor = require_actor(actor)
    if impact not in IMPACTS:
        raise ValidationError(f"impact must be one of {', '.join(IMPACTS)}")
    require_int_range(delay_minutes, what="delay minutes", low=0, high=600)
    if impact == "delayed" and delay_minutes == 0:
        raise ValidationError("a delayed service states its delay in minutes")
    if impact != "delayed" and delay_minutes:
        raise ValidationError("only a delayed service carries delay minutes")
    if impact == "short_turned" and turn_station_ref is None:
        raise ValidationError("a short turn names the station it turns at")
    if impact != "short_turned" and turn_station_ref is not None:
        raise ValidationError("only a short turn names a turn station")
    note = note.strip()[:300]
    with store.write():
        row = get_disruption(store, disruption_ref)
        if row["status"] not in LIVE_STATUSES:
            raise ConflictError(
                f"{row['code']} is {row['status']}; recovery decisions"
                " belong to a live disruption"
            )
        service = get_service(
            store, service_ref, on=date.fromisoformat(str(row["starts_on"]))
        )
        if service["status"] not in ("planned", "confirmed"):
            raise ConflictError(
                f"service {service['code']} is {service['status']};"
                " only a live service needs a recovery decision"
            )
        affected = affected_services(store, row)
        match = [a for a in affected if a["service"] == service["code"]]
        if not match:
            raise ConflictError(
                f"service {service['code']} does not touch the blocked"
                f" place inside the {row['code']} window"
            )
        if match[0]["decided"]:
            raise ConflictError(
                f"service {service['code']} already has a recovery"
                f" decision under {row['code']}"
            )
        turn_station_id = None
        if impact == "short_turned":
            turn = get_station(store, turn_station_ref or "")
            if not turn["has_loop"]:
                raise ConflictError(
                    f"{turn['code']} has no loop; a train cannot run" " round there"
                )
            origin = get_station(store, int(service["from_station_id"]))
            destination = get_station(store, int(service["to_station_id"]))
            low = min(int(origin["milepost_m"]), int(destination["milepost_m"]))
            high = max(int(origin["milepost_m"]), int(destination["milepost_m"]))
            if not low < int(turn["milepost_m"]) < high:
                raise ConflictError(
                    f"{turn['code']} is not short of {destination['code']}"
                    f" on service {service['code']}'s route"
                )
            turn_station_id = int(turn["id"])
        store.execute(
            "INSERT INTO disruption_services (disruption_id, service_id,"
            " impact, delay_minutes, turn_station_id, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                service["id"],
                impact,
                delay_minutes,
                turn_station_id,
                note,
                now_iso(),
            ),
        )
        if impact == "cancelled":
            store.execute(
                "UPDATE services SET status = 'cancelled' WHERE id = ?",
                (service["id"],),
            )
        if row["status"] == "declared":
            store.execute(
                "UPDATE disruptions SET status = 'recovering' WHERE id = ?",
                (row["id"],),
            )
        store.audit(
            actor,
            "disruption.assess",
            "disruption",
            int(row["id"]),
            {
                "code": row["code"],
                "service": service["code"],
                "impact": impact,
                "delay_minutes": delay_minutes,
            },
        )
        return _view(store, get_disruption(store, int(row["id"])))


def announce(
    store: Store,
    actor: str | None,
    disruption_ref: str | int,
    *,
    announced_min: int,
    channel: str,
    message: str,
    next_update_min: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if channel not in CHANNELS:
        raise ValidationError(f"channel must be one of {', '.join(CHANNELS)}")
    require_int_range(announced_min, what="announcement time", low=0, high=1439)
    if next_update_min is not None:
        require_int_range(next_update_min, what="next update", low=0, high=1439)
        if next_update_min <= announced_min:
            raise ValidationError("the next update is promised after this one")
    message = require_text(message, what="announcement message", max_len=500)
    with store.write():
        row = get_disruption(store, disruption_ref)
        if row["status"] not in LIVE_STATUSES:
            raise ConflictError(
                f"{row['code']} is {row['status']}; announcements belong"
                " to a live disruption"
            )
        if announced_min < int(row["starts_min"]):
            raise ValidationError(
                "an announcement cannot predate the disruption it describes"
            )
        last = store.one(
            "SELECT MAX(announced_min) AS latest"
            " FROM disruption_announcements WHERE disruption_id = ?",
            (row["id"],),
        )
        if last is not None and last["latest"] is not None:
            if announced_min < int(last["latest"]):
                raise ValidationError(
                    "announcements are logged in the order they were made"
                )
        store.execute(
            "INSERT INTO disruption_announcements (disruption_id,"
            " announced_min, channel, message, next_update_min, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                announced_min,
                channel,
                message,
                next_update_min,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "disruption.announce",
            "disruption",
            int(row["id"]),
            {"code": row["code"], "channel": channel},
        )
        return _view(store, get_disruption(store, int(row["id"])))


def set_status(
    store: Store,
    actor: str | None,
    disruption_ref: str | int,
    *,
    status: str,
    cleared_min: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_disruption(store, disruption_ref)
        check_transition("disruption", str(row["status"]), status, STATUSES)
        if status == "cleared":
            if cleared_min is None:
                raise ValidationError("clearing states when the line reopened")
            require_int_range(cleared_min, what="cleared time", low=0, high=1439)
            if cleared_min <= int(row["starts_min"]):
                raise ValidationError("the line clears after the disruption starts")
            undecided = [a for a in affected_services(store, row) if not a["decided"]]
            if undecided:
                codes = ", ".join(str(a["service"]) for a in undecided)
                raise ConflictError(
                    f"{row['code']} cannot clear: no recovery decision"
                    f" yet for {codes}"
                )
            store.execute(
                "UPDATE disruptions SET status = 'cleared',"
                " cleared_min = ? WHERE id = ?",
                (cleared_min, row["id"]),
            )
        elif status == "stood_down":
            if cleared_min is not None:
                raise ValidationError(
                    "a stood-down disruption was a false alarm; it has"
                    " no clearance time"
                )
            decided = store.one(
                "SELECT COUNT(*) AS n FROM disruption_services"
                " WHERE disruption_id = ? AND impact <> 'unaffected'",
                (row["id"],),
            )
            if decided is not None and int(decided["n"]):
                raise ConflictError(
                    f"{row['code']} already changed trains; clear it,"
                    " do not stand it down"
                )
            store.execute(
                "UPDATE disruptions SET status = 'stood_down' WHERE id = ?",
                (row["id"],),
            )
        else:  # recovering, explicitly, before any decision
            if cleared_min is not None:
                raise ValidationError("only clearing carries a clearance time")
            store.execute(
                "UPDATE disruptions SET status = 'recovering' WHERE id = ?",
                (row["id"],),
            )
        store.audit(
            actor,
            "disruption.status",
            "disruption",
            int(row["id"]),
            {"code": row["code"], "from": row["status"], "to": status},
        )
        return _view(store, get_disruption(store, int(row["id"])))


def show(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_disruption(store, ref))


def list_disruptions(
    store: Store,
    *,
    on: date | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"unknown disruption status: {status!r}")
    sql = "SELECT * FROM disruptions WHERE 1 = 1"
    params: list[Any] = []
    if on is not None:
        sql += " AND starts_on = ?"
        params.append(on.isoformat())
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY starts_on, starts_min, code"
    return [_view(store, r) for r in store.all(sql, tuple(params))]


def disruption_report(
    store: Store, *, from_date: date, to_date: date
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM disruptions WHERE starts_on BETWEEN ? AND ?"
        " ORDER BY starts_on, starts_min, id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_kind: dict[str, int] = {}
    by_impact: dict[str, int] = {}
    cleared_minutes: list[int] = []
    delay_total = 0
    cancelled = 0
    for row in rows:
        by_kind[str(row["kind"])] = by_kind.get(str(row["kind"]), 0) + 1
        if row["cleared_min"] is not None:
            cleared_minutes.append(int(row["cleared_min"]) - int(row["starts_min"]))
        for assessment in _assessments(store, int(row["id"])):
            impact = str(assessment["impact"])
            by_impact[impact] = by_impact.get(impact, 0) + 1
            delay_total += int(assessment["delay_minutes"])
            if impact == "cancelled":
                cancelled += 1
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "disruptions": len(rows),
        "live": sum(1 for r in rows if r["status"] in LIVE_STATUSES),
        "cleared": sum(1 for r in rows if r["status"] == "cleared"),
        "stood_down": sum(1 for r in rows if r["status"] == "stood_down"),
        "by_kind": [{"kind": k, "disruptions": n} for k, n in sorted(by_kind.items())],
        "by_impact": [
            {"impact": k, "services": n} for k, n in sorted(by_impact.items())
        ],
        "services_cancelled": cancelled,
        "delay_minutes_total": delay_total,
        "mean_clearance_minutes": (
            round(sum(cleared_minutes) / len(cleared_minutes), 1)
            if cleared_minutes
            else None
        ),
        "longest_clearance_minutes": (
            max(cleared_minutes) if cleared_minutes else None
        ),
    }
