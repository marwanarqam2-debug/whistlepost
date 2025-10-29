"""Block register: the signalman's train register book.

On a single line worked by token block, the register is the safety
case: a train is offered, accepted, enters the section, and clears
it, and no second train is accepted into that section until the
first is out and the token is back.  This module is that book.  A
movement is accepted by a named signalman holding the competency in
date, for a service that really traverses the section in the
direction claimed, on a section that is open and token-worked.

The interlocking is a partial unique index: one live movement per
section, whatever the application code believes.  Occupation is
timed against what the section should take at its speed limit, so a
train that takes three times as long as it should is flagged in the
report as the irregularity it is, with the signalman who booked it.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station, sections_between
from .lookups import rows_by_id
from .mutations import require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .trains import get_service
from .values import format_time, require_int_range, require_text

STATUSES = ("accepted", "entered", "cleared", "cancelled")
LIVE_STATUSES = ("accepted", "entered")
DIRECTIONS = ("down", "up")
# Occupation beyond this multiple of the speed-limit time is flagged.
OVERLONG_MULTIPLE = 3


def get_movement(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "block_movements",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such block movement: {ref!r}")
    return row


def expected_minutes(section: dict[str, Any]) -> int:
    """Minutes the section should take at its speed limit, rounded up."""
    metres_per_minute = int(section["speed_limit_kmh"]) * 1000 / 60
    return max(1, -(-int(section["length_m"]) // int(metres_per_minute)))


def _occupation(row: dict[str, Any]) -> int | None:
    if row["entered_min"] is None or row["cleared_min"] is None:
        return None
    return int(row["cleared_min"]) - int(row["entered_min"])


def _view_from(
    row: dict[str, Any],
    section: dict[str, Any],
    service: dict[str, Any],
    signalman: dict[str, Any],
) -> dict[str, Any]:
    occupation = _occupation(row)
    expected = expected_minutes(section)
    return {
        "id": row["id"],
        "code": row["code"],
        "section": section["code"],
        "service": service["code"],
        "service_date": service["service_date"],
        "signalman": signalman["code"],
        "signalman_name": signalman["name"],
        "direction": row["direction"],
        "status": row["status"],
        "operating_date": row["operating_date"],
        "accepted": format_time(int(row["accepted_min"])),
        "entered": format_time(int(row["entered_min"]))
        if row["entered_min"] is not None
        else None,
        "cleared": format_time(int(row["cleared_min"]))
        if row["cleared_min"] is not None
        else None,
        "occupation_min": occupation,
        "expected_min": expected,
        "overlong": occupation is not None
        and occupation > OVERLONG_MULTIPLE * expected,
        "cancel_reason": row["cancel_reason"] or None,
    }


def _views(store: Store, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Views for many movements with one query per referenced table.

    The register list and the period report used to resolve the
    section, service and signalman of every row separately -- three
    queries per movement.  Batching keeps the payload identical at
    a constant four queries however long the register is.
    """
    sections = rows_by_id(store, "sections", [int(r["section_id"]) for r in rows])
    services = rows_by_id(store, "services", [int(r["service_id"]) for r in rows])
    people = rows_by_id(store, "people", [int(r["signalman_id"]) for r in rows])
    return [
        _view_from(
            row,
            sections[int(row["section_id"])],
            services[int(row["service_id"])],
            people[int(row["signalman_id"])],
        )
        for row in rows
    ]


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return _views(store, [row])[0]


def _live_movement(store: Store, section_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM block_movements WHERE section_id = ?"
        " AND status IN ('accepted', 'entered')",
        (section_id,),
    )


def _check_signalman(store: Store, person: dict[str, Any], on: date) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['name']} is {person['status']};"
            " the box is worked by active signalmen"
        )
    row = store.one(
        "SELECT expires_on FROM competencies"
        " WHERE person_id = ? AND role = 'signalman'",
        (person["id"],),
    )
    if row is None:
        raise ConflictError(
            f"{person['name']} holds no signalman competency;"
            " the register is not theirs to write"
        )
    if str(row["expires_on"]) < on.isoformat():
        raise ConflictError(
            f"{person['name']}'s signalman competency expired"
            f" {row['expires_on']}; renewal comes before the box"
        )


def _service_direction(
    store: Store, service: dict[str, Any], section: dict[str, Any]
) -> str:
    start = get_station(store, int(service["from_station_id"]))
    end = get_station(store, int(service["to_station_id"]))
    return "down" if start["milepost_m"] < end["milepost_m"] else "up"


def accept_train(
    store: Store,
    actor: str | None,
    *,
    section_ref: str | int,
    service_ref: str | int,
    signalman_ref: str | int,
    accepted_min: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(accepted_min, what="accepted_min", low=0, high=1439)
    with store.write():
        section = get_section(store, section_ref)
        service = get_service(store, service_ref, on=on)
        signalman = get_person(store, signalman_ref)
        _check_signalman(store, signalman, on)
        if not section["token_block"]:
            raise ConflictError(
                f"section {section['code']} is not token-worked;"
                " it has no block register"
            )
        if section["status"] == "closed":
            raise ConflictError(
                f"section {section['code']} is closed;" " no train is accepted into it"
            )
        if service["status"] in ("cancelled", "completed"):
            raise ConflictError(
                f"service {service['code']} is {service['status']};"
                " it cannot be accepted into a section"
            )
        traversed = sections_between(
            store,
            int(service["from_station_id"]),
            int(service["to_station_id"]),
        )
        if int(section["id"]) not in {int(s["id"]) for s in traversed}:
            raise ConflictError(
                f"service {service['code']} does not traverse section"
                f" {section['code']}; the register records real trains"
            )
        live = _live_movement(store, int(section["id"]))
        if live is not None:
            holder = get_service(store, int(live["service_id"]))
            raise ConflictError(
                f"section {section['code']} is occupied by"
                f" {holder['code']} ({live['status']}, movement"
                f" {live['code']}); the token is out"
            )
        code = next_code(store, "block_movements", "BLK")
        try:
            movement_id = store.execute(
                "INSERT INTO block_movements (code, section_id, service_id,"
                " signalman_id, direction, operating_date, accepted_min,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    section["id"],
                    service["id"],
                    signalman["id"],
                    _service_direction(store, service, section),
                    service["service_date"],
                    accepted_min,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"section {section['code']} was just accepted for"
                " another train; the token is out"
            ) from exc
        store.audit(
            actor,
            "block.accept",
            "block_movement",
            movement_id,
            {
                "code": code,
                "section": section["code"],
                "service": service["code"],
                "signalman": signalman["code"],
            },
        )
        return _view(store, get_movement(store, movement_id))


def _advance(
    store: Store,
    actor: str | None,
    movement_ref: str | int,
    *,
    from_status: str,
    to_status: str,
    minute: int,
    minute_column: str,
    previous_column: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(minute, what=minute_column, low=0, high=1439)
    with store.write():
        movement = get_movement(store, movement_ref)
        if movement["status"] != from_status:
            raise ConflictError(
                f"movement {movement['code']} is {movement['status']};"
                f" only an {from_status} train can become {to_status}"
            )
        previous = int(movement[previous_column])
        if minute < previous:
            raise ValidationError(
                f"{to_status} at {format_time(minute)} is before"
                f" {from_status} at {format_time(previous)};"
                " the register runs forwards"
            )
        store.execute(
            f"UPDATE block_movements SET status = ?, {minute_column} = ?"  # noqa: S608
            " WHERE id = ?",
            (to_status, minute, movement["id"]),
        )
        store.audit(
            actor,
            f"block.{to_status}",
            "block_movement",
            int(movement["id"]),
            {"code": movement["code"]},
        )
        return _view(store, get_movement(store, int(movement["id"])))


def enter_section(
    store: Store,
    actor: str | None,
    *,
    movement_ref: str | int,
    entered_min: int,
) -> dict[str, Any]:
    return _advance(
        store,
        actor,
        movement_ref,
        from_status="accepted",
        to_status="entered",
        minute=entered_min,
        minute_column="entered_min",
        previous_column="accepted_min",
    )


def clear_section(
    store: Store,
    actor: str | None,
    *,
    movement_ref: str | int,
    cleared_min: int,
) -> dict[str, Any]:
    return _advance(
        store,
        actor,
        movement_ref,
        from_status="entered",
        to_status="cleared",
        minute=cleared_min,
        minute_column="cleared_min",
        previous_column="entered_min",
    )


def cancel_movement(
    store: Store,
    actor: str | None,
    *,
    movement_ref: str | int,
    reason: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancellation reason")
    with store.write():
        movement = get_movement(store, movement_ref)
        if movement["status"] not in LIVE_STATUSES:
            raise ConflictError(
                f"movement {movement['code']} is {movement['status']};"
                " it cannot be cancelled"
            )
        if movement["status"] == "entered":
            raise ConflictError(
                f"movement {movement['code']} has entered the section;"
                " a train in section clears or is rescued, never"
                " cancelled on paper"
            )
        store.execute(
            "UPDATE block_movements SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, movement["id"]),
        )
        store.audit(
            actor,
            "block.cancel",
            "block_movement",
            int(movement["id"]),
            {
                "code": movement["code"],
                "reason": reason,
            },
        )
        return _view(store, get_movement(store, int(movement["id"])))


def section_state(store: Store, section_ref: str | int) -> dict[str, Any]:
    section = get_section(store, section_ref)
    live = _live_movement(store, int(section["id"]))
    last = store.one(
        "SELECT * FROM block_movements WHERE section_id = ?"
        " AND status = 'cleared' ORDER BY operating_date DESC, id DESC",
        (section["id"],),
    )
    return {
        "section": section["code"],
        "token_block": bool(section["token_block"]),
        "section_status": section["status"],
        "occupied": live is not None,
        "live_movement": _view(store, live) if live else None,
        "last_cleared": _view(store, last) if last else None,
        "expected_min": expected_minutes(section),
    }


def list_movements(
    store: Store,
    *,
    on: date | None = None,
    section_ref: str | int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    sql = "SELECT * FROM block_movements WHERE 1 = 1"
    params: list[Any] = []
    if on is not None:
        sql += " AND operating_date = ?"
        params.append(on.isoformat())
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY operating_date, accepted_min, id"
    return _views(store, store.all(sql, tuple(params)))


def block_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM block_movements"
        " WHERE operating_date BETWEEN ? AND ? ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_section: dict[str, dict[str, Any]] = {}
    by_signalman: dict[str, dict[str, Any]] = {}
    irregularities: list[dict[str, Any]] = []
    occupations: list[int] = []
    for row, view in zip(rows, _views(store, rows), strict=True):
        bucket = by_section.setdefault(
            view["section"],
            {
                "section": view["section"],
                "movements": 0,
                "cleared": 0,
                "occupation_min": 0,
                "overlong": 0,
            },
        )
        bucket["movements"] += 1
        if row["status"] == "cleared":
            bucket["cleared"] += 1
            occupation = _occupation(row) or 0
            bucket["occupation_min"] += occupation
            occupations.append(occupation)
        if view["overlong"]:
            bucket["overlong"] += 1
            irregularities.append(view)
        person = by_signalman.setdefault(
            view["signalman"],
            {
                "signalman": view["signalman"],
                "movements": 0,
                "cancelled": 0,
            },
        )
        person["movements"] += 1
        if row["status"] == "cancelled":
            person["cancelled"] += 1
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "movements": len(rows),
        "cleared": sum(1 for r in rows if r["status"] == "cleared"),
        "cancelled": sum(1 for r in rows if r["status"] == "cancelled"),
        "still_live": sum(1 for r in rows if r["status"] in LIVE_STATUSES),
        "average_occupation_min": (
            round(sum(occupations) / len(occupations), 2) if occupations else None
        ),
        "longest_occupation_min": max(occupations) if occupations else None,
        "by_section": sorted(by_section.values(), key=lambda b: b["section"]),
        "by_signalman": sorted(by_signalman.values(), key=lambda b: b["signalman"]),
        "irregularities": irregularities,
    }
