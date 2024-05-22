"""The line itself: stations, stops and the sections between them.

Stations sit at a milepost (metres from the line's datum). A section
joins two stations and carries the facts that govern running over it:
length, single or double track, ruling gradient ("1 in N"), speed
limit and whether a token/block instrument protects it. Services,
possessions and inspections all build on these two registers, so the
cross-rules live here: a section cannot be opened while either end
station is closed, a section's length cannot be shorter than the
milepost distance between its ends, and the line summary derives the
steepest gradient and slowest section from the open sections only.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import (
    format_gradient,
    format_km,
    gradient_percent,
    normalize_code,
    require_int_range,
    require_text,
)

STATION_STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("seasonal", "closed"),
    "seasonal": ("open", "closed"),
    "closed": ("open",),
}

SECTION_STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("restricted", "closed"),
    "restricted": ("open", "closed"),
    "closed": ("open",),
}

TRACK_KINDS = ("single", "double")


def _station_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "milepost": format_km(row["milepost_m"]),
        "milepost_m": row["milepost_m"],
        "platforms": row["platforms"],
        "platform_length_m": row["platform_length_m"],
        "has_loop": bool(row["has_loop"]),
        "has_water": bool(row["has_water"]),
        "has_coal": bool(row["has_coal"]),
        "status": row["status"],
        "opened_year": row["opened_year"],
    }


def _station_codes(store: Store) -> dict[int, str]:
    """Every station id -> code in one query, for list views."""
    return {
        int(r["id"]): str(r["code"]) for r in store.all("SELECT id, code FROM stations")
    }


def _section_view(
    store: Store, row: dict[str, Any], ends: dict[int, str] | None = None
) -> dict[str, Any]:
    if ends is None:
        ends = {
            r["id"]: r["code"]
            for r in store.all(
                "SELECT id, code FROM stations WHERE id IN (?, ?)",
                (row["from_station_id"], row["to_station_id"]),
            )
        }
    minutes = row["length_m"] / 1000 / row["speed_limit_kmh"] * 60
    return {
        "id": row["id"],
        "code": row["code"],
        "from_station": ends.get(row["from_station_id"], "?"),
        "to_station": ends.get(row["to_station_id"], "?"),
        "length": format_km(row["length_m"]),
        "length_m": row["length_m"],
        "track": row["track"],
        "gradient": format_gradient(row["gradient_denominator"]),
        "gradient_percent": gradient_percent(row["gradient_denominator"]),
        "speed_limit_kmh": row["speed_limit_kmh"],
        "token_block": bool(row["token_block"]),
        "status": row["status"],
        "minutes_at_limit": round(minutes, 1),
    }


def get_station(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "stations", "code", ref, normalize=lambda s: s.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such station: {ref!r}")
    return row


def get_section(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "sections", "code", ref, normalize=lambda s: s.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such section: {ref!r}")
    return row


def add_station(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    milepost_m: int,
    platforms: int = 1,
    has_loop: bool = False,
    has_water: bool = False,
    has_coal: bool = False,
    opened_year: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="station code")
    name = require_text(name, what="station name")
    require_int_range(milepost_m, what="milepost_m", low=0, high=500_000)
    require_int_range(platforms, what="platforms", low=1, high=20)
    if opened_year is not None:
        require_int_range(opened_year, what="opened_year", low=1800, high=2100)
    with store.write():
        clash = store.one(
            "SELECT code FROM stations WHERE milepost_m = ?", (milepost_m,)
        )
        if clash is not None:
            raise ConflictError(
                f"station {clash['code']} already sits at {format_km(milepost_m)}"
            )
        try:
            station_id = store.execute(
                "INSERT INTO stations (code, name, milepost_m, platforms,"
                " has_loop, has_water, has_coal, opened_year, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    milepost_m,
                    platforms,
                    int(has_loop),
                    int(has_water),
                    int(has_coal),
                    opened_year,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"station code already exists: {code}"
            ) from exc
        store.audit(actor, "station.add", "station", station_id, {"code": code})
        return _station_view(get_station(store, station_id))


def list_stations(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in STATION_STATUSES:
        raise ValidationError(f"unknown station status: {status!r}")
    sql = "SELECT * FROM stations"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY milepost_m, code"
    return [_station_view(row) for row in store.all(sql, params)]


def show_station(store: Store, ref: str | int) -> dict[str, Any]:
    row = get_station(store, ref)
    view = _station_view(row)
    sections = store.all(
        "SELECT * FROM sections WHERE from_station_id = ?"
        " OR to_station_id = ? ORDER BY code",
        (row["id"], row["id"]),
    )
    view["sections"] = [_section_view(store, s) for s in sections]
    neighbours = store.all(
        "SELECT code, milepost_m FROM stations WHERE id <> ?"
        " ORDER BY ABS(milepost_m - ?) LIMIT 2",
        (row["id"], row["milepost_m"]),
    )
    view["nearest_stations"] = [
        {
            "code": n["code"],
            "distance": format_km(abs(n["milepost_m"] - row["milepost_m"])),
        }
        for n in neighbours
    ]
    return view


def set_station_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_station(store, ref)
        check_transition("station", row["status"], status, STATION_STATUSES)
        if status == "closed":
            open_sections = store.all(
                "SELECT code FROM sections WHERE status = 'open'"
                " AND (from_station_id = ? OR to_station_id = ?)",
                (row["id"], row["id"]),
            )
            if open_sections:
                codes = ", ".join(s["code"] for s in open_sections)
                raise ConflictError(
                    f"cannot close {row['code']}: open sections {codes}"
                    " still run into it (close or restrict them first)"
                )
        store.execute(
            "UPDATE stations SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "station.status",
            "station",
            row["id"],
            {"from": row["status"], "to": status},
        )
        return _station_view(get_station(store, row["id"]))


def add_section(
    store: Store,
    actor: str | None,
    *,
    code: str,
    from_station: str | int,
    to_station: str | int,
    length_m: int,
    track: str = "single",
    gradient_denominator: int = 0,
    speed_limit_kmh: int = 40,
    token_block: bool = True,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="section code")
    if track not in TRACK_KINDS:
        raise ValidationError(f"track must be one of {TRACK_KINDS}: {track!r}")
    require_int_range(length_m, what="length_m", low=1, high=500_000)
    if gradient_denominator != 0:
        require_int_range(
            gradient_denominator, what="gradient_denominator", low=20, high=5000
        )
    require_int_range(speed_limit_kmh, what="speed_limit_kmh", low=5, high=160)
    with store.write():
        start = get_station(store, from_station)
        end = get_station(store, to_station)
        if start["id"] == end["id"]:
            raise ValidationError("a section needs two different stations")
        span = abs(end["milepost_m"] - start["milepost_m"])
        if length_m < span:
            raise ValidationError(
                f"section length {format_km(length_m)} is shorter than the"
                f" milepost distance {format_km(span)} between"
                f" {start['code']} and {end['code']}"
            )
        duplicate = store.one(
            "SELECT code FROM sections WHERE"
            " (from_station_id = ? AND to_station_id = ?)"
            " OR (from_station_id = ? AND to_station_id = ?)",
            (start["id"], end["id"], end["id"], start["id"]),
        )
        if duplicate is not None:
            raise ConflictError(
                f"section {duplicate['code']} already joins"
                f" {start['code']} and {end['code']}"
            )
        try:
            section_id = store.execute(
                "INSERT INTO sections (code, from_station_id, to_station_id,"
                " length_m, track, gradient_denominator, speed_limit_kmh,"
                " token_block, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    start["id"],
                    end["id"],
                    length_m,
                    track,
                    gradient_denominator,
                    speed_limit_kmh,
                    int(token_block),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"section code already exists: {code}"
            ) from exc
        store.audit(actor, "section.add", "section", section_id, {"code": code})
        return _section_view(store, get_section(store, section_id))


def list_sections(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in SECTION_STATUSES:
        raise ValidationError(f"unknown section status: {status!r}")
    sql = "SELECT * FROM sections"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY code"
    ends = _station_codes(store)
    return [_section_view(store, row, ends) for row in store.all(sql, params)]


def show_section(store: Store, ref: str | int) -> dict[str, Any]:
    return _section_view(store, get_section(store, ref))


def set_section_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_section(store, ref)
        check_transition("section", row["status"], status, SECTION_STATUSES)
        if status == "open":
            closed = store.all(
                "SELECT code FROM stations WHERE status = 'closed'" " AND id IN (?, ?)",
                (row["from_station_id"], row["to_station_id"]),
            )
            if closed:
                codes = ", ".join(s["code"] for s in closed)
                raise ConflictError(
                    f"cannot open {row['code']}: station(s) {codes} are closed"
                )
        store.execute(
            "UPDATE sections SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "section.status",
            "section",
            row["id"],
            {"from": row["status"], "to": status},
        )
        return _section_view(store, get_section(store, row["id"]))


def sections_between(
    store: Store, from_station_id: int, to_station_id: int
) -> list[dict[str, Any]]:
    """Sections a train traverses between two stations, in running order.

    The line is a single chain ordered by milepost, so the route is
    every section whose endpoints both lie between the two mileposts.
    """
    start = get_station(store, from_station_id)
    end = get_station(store, to_station_id)
    low = min(start["milepost_m"], end["milepost_m"])
    high = max(start["milepost_m"], end["milepost_m"])
    rows = store.all(
        "SELECT s.* FROM sections s"
        " JOIN stations a ON a.id = s.from_station_id"
        " JOIN stations b ON b.id = s.to_station_id"
        " WHERE a.milepost_m >= ? AND a.milepost_m <= ?"
        " AND b.milepost_m >= ? AND b.milepost_m <= ?"
        " ORDER BY MIN(a.milepost_m, b.milepost_m)",
        (low, high, low, high),
    )
    if start["milepost_m"] > end["milepost_m"]:
        rows.reverse()
    return rows


def check_journey_stations(
    store: Store,
    service: dict[str, Any],
    board: dict[str, Any],
    alight: dict[str, Any],
) -> list[str]:
    """Problems with boarding/alighting stations for one service.

    Both stations must lie on the stretch the train runs (inclusive)
    and in running order: on a down train (mileposts rising) boarding
    is before alighting, on an up train the reverse. Shared by
    assistance, cycle reservations and catering pre-orders so every
    passenger-facing extra agrees where the train actually goes.
    """
    start = get_station(store, int(service["from_station_id"]))
    end = get_station(store, int(service["to_station_id"]))
    low = min(start["milepost_m"], end["milepost_m"])
    high = max(start["milepost_m"], end["milepost_m"])
    problems: list[str] = []
    for station, label in ((board, "boarding"), (alight, "alighting")):
        if not low <= station["milepost_m"] <= high:
            problems.append(
                f"{label} station {station['code']} is not on"
                f" {service['code']}'s route"
                f" {start['code']} to {end['code']}"
            )
        if station["status"] == "closed":
            problems.append(f"{label} station {station['code']} is closed")
    if board["id"] == alight["id"]:
        problems.append("boarding and alighting stations are the same")
    elif start["milepost_m"] < end["milepost_m"]:
        if board["milepost_m"] > alight["milepost_m"]:
            problems.append(
                f"{board['code']} is beyond {alight['code']}"
                f" on {service['code']}; the train runs the other way"
            )
    elif board["milepost_m"] < alight["milepost_m"]:
        problems.append(
            f"{board['code']} is beyond {alight['code']}"
            f" on {service['code']}; the train runs the other way"
        )
    return problems


def line_summary(store: Store) -> dict[str, Any]:
    stations = store.all("SELECT * FROM stations ORDER BY milepost_m")
    sections = store.all("SELECT * FROM sections ORDER BY code")
    open_sections = [s for s in sections if s["status"] == "open"]
    graded = [s for s in open_sections if s["gradient_denominator"]]
    steepest = min(graded, key=lambda s: s["gradient_denominator"], default=None)
    slowest = min(open_sections, key=lambda s: s["speed_limit_kmh"], default=None)
    return {
        "stations": len(stations),
        "stations_open": sum(1 for s in stations if s["status"] == "open"),
        "sections": len(sections),
        "sections_open": len(open_sections),
        "single_line_sections": sum(1 for s in sections if s["track"] == "single"),
        "route_length": format_km(
            (stations[-1]["milepost_m"] - stations[0]["milepost_m"])
            if len(stations) >= 2
            else 0
        ),
        "section_length_total": format_km(sum(s["length_m"] for s in sections)),
        "steepest_open_gradient": (
            f"{steepest['code']} {format_gradient(steepest['gradient_denominator'])}"
            if steepest
            else None
        ),
        "slowest_open_section": (
            f"{slowest['code']} {slowest['speed_limit_kmh']}km/h" if slowest else None
        ),
        "water_stations": [s["code"] for s in stations if s["has_water"]],
        "coal_stations": [s["code"] for s in stations if s["has_coal"]],
        "passing_loops": [s["code"] for s in stations if s["has_loop"]],
    }
