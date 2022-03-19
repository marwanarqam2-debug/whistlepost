"""Formations and services: putting a train on the line.

A formation is a locomotive plus an ordered rake of vehicles. It can
only become ``ready`` when the whole train is fit for the date:
locomotive and vehicle papers in order, trailing weight within the
locomotive's haulage limit, enough braked weight, and the right shape
for its purpose (a passenger train needs carriages; a freight needs a
brake van at the rear). A vehicle or locomotive can only be in one
live formation at a time.

A service runs a ready formation between two stations on a date.
Planning checks the route is continuous over open sections, the
scheduled time is achievable at section speed limits (and the
locomotive's), the train fits the platforms, and — the heritage-line
classic — no other planned/confirmed train occupies the same
single-line section at an overlapping time, nor the same formation.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_station, sections_between
from .maintenance import open_blocking_defects
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle, locomotive_fitness, vehicle_fitness
from .store import Store, lookup_code_or_id, now_iso
from .values import format_time, format_tonnes, normalize_code
from .weather import route_caps

PURPOSES = ("passenger", "freight", "mixed")
SERVICE_KINDS = ("timetabled", "special", "charter", "empty")

FORMATION_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("ready", "disbanded"),
    "ready": ("draft", "disbanded"),
    "disbanded": (),
}

SERVICE_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "cancelled": (),
    "completed": (),
}

# Fraction of a vehicle's weight that counts as braked, by brake type.
_BRAKE_FACTOR = {"vacuum": 1.0, "air": 1.0, "hand": 0.5, "none": 0.0}
MIN_BRAKED_RATIO = 0.5


def get_formation(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "formations", "code", ref, normalize=lambda s: s.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such formation: {ref!r}")
    return row


def formation_vehicles(store: Store, formation_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT v.*, fv.position FROM formation_vehicles fv"
        " JOIN vehicles v ON v.id = fv.vehicle_id"
        " WHERE fv.formation_id = ? ORDER BY fv.position",
        (formation_id,),
    )


def formation_problems(store: Store, formation: dict[str, Any], on: date) -> list[str]:
    """Every reason this formation may not run on ``on``."""
    problems: list[str] = []
    loco = get_locomotive(store, formation["locomotive_id"])
    for reason in locomotive_fitness(loco, on):
        problems.append(f"locomotive {loco['number']}: {reason}")
    for defect in open_blocking_defects(store, "locomotive", loco["id"]):
        problems.append(
            f"locomotive {loco['number']}: open {defect['severity']}"
            f" defect: {defect['title']}"
        )
    vehicles = formation_vehicles(store, formation["id"])
    if not vehicles:
        problems.append("formation has no vehicles")
        return problems
    for vehicle in vehicles:
        for reason in vehicle_fitness(vehicle, on):
            problems.append(f"vehicle {vehicle['number']}: {reason}")
        for defect in open_blocking_defects(store, "vehicle", vehicle["id"]):
            problems.append(
                f"vehicle {vehicle['number']}: open {defect['severity']}"
                f" defect: {defect['title']}"
            )
    trailing_kg = sum(v["weight_kg"] for v in vehicles)
    if trailing_kg > loco["max_trailing_kg"]:
        problems.append(
            f"trailing weight {format_tonnes(trailing_kg)} exceeds haulage"
            f" limit {format_tonnes(loco['max_trailing_kg'])}"
            f" of locomotive {loco['number']}"
        )
    braked_kg = sum(v["weight_kg"] * _BRAKE_FACTOR[v["brake_type"]] for v in vehicles)
    ratio = braked_kg / trailing_kg if trailing_kg else 0.0
    if ratio < MIN_BRAKED_RATIO:
        problems.append(
            f"braked weight ratio {ratio:.0%} is below the"
            f" {MIN_BRAKED_RATIO:.0%} minimum"
        )
    kinds = [v["kind"] for v in vehicles]
    if formation["purpose"] in ("passenger", "mixed") and "carriage" not in kinds:
        problems.append(f"a {formation['purpose']} formation needs a carriage")
    if formation["purpose"] == "freight" and "carriage" in kinds:
        problems.append("a freight formation must not include carriages")
    if formation["purpose"] in ("freight", "mixed"):
        if vehicles[-1]["kind"] != "brake_van":
            problems.append(
                f"a {formation['purpose']} formation needs a brake van at the rear"
            )
    return problems


def _formation_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    loco = get_locomotive(store, row["locomotive_id"])
    vehicles = formation_vehicles(store, row["id"])
    problems = formation_problems(store, row, on)
    return {
        "id": row["id"],
        "code": row["code"],
        "purpose": row["purpose"],
        "status": row["status"],
        "locomotive": loco["number"],
        "vehicles": [v["number"] for v in vehicles],
        "seats": sum(v["seats"] for v in vehicles),
        "trailing_weight": format_tonnes(sum(v["weight_kg"] for v in vehicles)),
        "trailing_kg": sum(v["weight_kg"] for v in vehicles),
        "length_m": loco["length_m"] + sum(v["length_m"] for v in vehicles),
        "fit": not problems,
        "problems": problems,
    }


def create_formation(
    store: Store,
    actor: str | None,
    *,
    code: str,
    purpose: str,
    locomotive: str | int,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="formation code")
    if purpose not in PURPOSES:
        raise ValidationError(f"purpose must be one of {PURPOSES}: {purpose!r}")
    with store.write():
        loco = get_locomotive(store, locomotive)
        busy = store.one(
            "SELECT code FROM formations WHERE locomotive_id = ?"
            " AND status <> 'disbanded'",
            (loco["id"],),
        )
        if busy is not None:
            raise ConflictError(
                f"locomotive {loco['number']} is already in formation {busy['code']}"
            )
        try:
            formation_id = store.execute(
                "INSERT INTO formations (code, purpose, locomotive_id, created_at)"
                " VALUES (?, ?, ?, ?)",
                (code, purpose, loco["id"], now_iso()),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"formation code already exists: {code}"
            ) from exc
        store.audit(
            actor, "formation.create", "formation", formation_id, {"code": code}
        )
        return _formation_view(store, get_formation(store, formation_id), date.today())


def add_vehicle_to_formation(
    store: Store,
    actor: str | None,
    formation_ref: str | int,
    vehicle_ref: str | int,
    *,
    position: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        formation = get_formation(store, formation_ref)
        if formation["status"] != "draft":
            raise ConflictError(
                f"formation {formation['code']} is {formation['status']};"
                " only draft formations can be changed"
            )
        vehicle = get_vehicle(store, vehicle_ref)
        busy = store.one(
            "SELECT f.code AS code FROM formation_vehicles fv"
            " JOIN formations f ON f.id = fv.formation_id"
            " WHERE fv.vehicle_id = ? AND f.status <> 'disbanded'",
            (vehicle["id"],),
        )
        if busy is not None:
            raise ConflictError(
                f"vehicle {vehicle['number']} is already in formation {busy['code']}"
            )
        current = formation_vehicles(store, formation["id"])
        if position is None:
            position = len(current) + 1
        if not 1 <= position <= len(current) + 1:
            raise ValidationError(
                f"position must be between 1 and {len(current) + 1}: {position}"
            )
        # Shift the tail up to make room, highest first to dodge the
        # UNIQUE(formation_id, position) constraint.
        for existing in reversed(current):
            if existing["position"] >= position:
                store.execute(
                    "UPDATE formation_vehicles SET position = position + 1"
                    " WHERE formation_id = ? AND vehicle_id = ?",
                    (formation["id"], existing["id"]),
                )
        store.execute(
            "INSERT INTO formation_vehicles (formation_id, vehicle_id, position)"
            " VALUES (?, ?, ?)",
            (formation["id"], vehicle["id"], position),
        )
        store.audit(
            actor,
            "formation.add_vehicle",
            "formation",
            formation["id"],
            {"vehicle": vehicle["number"], "position": position},
        )
        return _formation_view(store, formation, date.today())


def remove_vehicle_from_formation(
    store: Store, actor: str | None, formation_ref: str | int, vehicle_ref: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        formation = get_formation(store, formation_ref)
        if formation["status"] != "draft":
            raise ConflictError(
                f"formation {formation['code']} is {formation['status']};"
                " only draft formations can be changed"
            )
        vehicle = get_vehicle(store, vehicle_ref)
        member = store.one(
            "SELECT position FROM formation_vehicles"
            " WHERE formation_id = ? AND vehicle_id = ?",
            (formation["id"], vehicle["id"]),
        )
        if member is None:
            raise NotFoundError(
                f"vehicle {vehicle['number']} is not in formation {formation['code']}"
            )
        store.execute(
            "DELETE FROM formation_vehicles WHERE formation_id = ? AND vehicle_id = ?",
            (formation["id"], vehicle["id"]),
        )
        for existing in formation_vehicles(store, formation["id"]):
            if existing["position"] > member["position"]:
                store.execute(
                    "UPDATE formation_vehicles SET position = position - 1"
                    " WHERE formation_id = ? AND vehicle_id = ?",
                    (formation["id"], existing["id"]),
                )
        store.audit(
            actor,
            "formation.remove_vehicle",
            "formation",
            formation["id"],
            {"vehicle": vehicle["number"]},
        )
        return _formation_view(store, formation, date.today())


def set_formation_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        formation = get_formation(store, ref)
        check_transition("formation", formation["status"], status, FORMATION_STATUSES)
        if status == "ready":
            problems = formation_problems(store, formation, on)
            if problems:
                raise FitnessError(
                    f"formation {formation['code']} is not ready: "
                    + "; ".join(problems)
                )
        if status == "disbanded":
            live = store.all(
                "SELECT code FROM services WHERE formation_id = ?"
                " AND status IN ('planned', 'confirmed')",
                (formation["id"],),
            )
            if live:
                codes = ", ".join(s["code"] for s in live)
                raise ConflictError(
                    f"formation {formation['code']} still has live"
                    f" services: {codes}"
                )
        store.execute(
            "UPDATE formations SET status = ? WHERE id = ?", (status, formation["id"])
        )
        store.audit(
            actor,
            "formation.status",
            "formation",
            formation["id"],
            {"from": formation["status"], "to": status},
        )
        return _formation_view(store, get_formation(store, formation["id"]), on)


def list_formations(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in FORMATION_STATUSES:
        raise ValidationError(f"unknown formation status: {status!r}")
    sql = "SELECT * FROM formations"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY code"
    return [
        _formation_view(store, r, on or date.today()) for r in store.all(sql, params)
    ]


def show_formation(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _formation_view(store, get_formation(store, ref), on or date.today())


def _route_problems(
    store: Store, from_station: dict[str, Any], to_station: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Sections traversed and any reason the route cannot be run."""
    sections = sections_between(store, from_station["id"], to_station["id"])
    problems: list[str] = []
    for station in (from_station, to_station):
        if station["status"] == "closed":
            problems.append(f"station {station['code']} is closed")
    if not sections:
        problems.append(
            f"no sections join {from_station['code']} and {to_station['code']}"
        )
        return sections, problems
    # Continuity: walking from the origin milepost, each section must
    # start where the previous ended, finishing at the destination.
    cursor = from_station["milepost_m"]
    stations = {s["id"]: s for s in store.all("SELECT * FROM stations")}
    for section in sections:
        ends = (
            stations[section["from_station_id"]]["milepost_m"],
            stations[section["to_station_id"]]["milepost_m"],
        )
        if cursor not in ends:
            problems.append(
                f"route is broken before section {section['code']}:"
                " no section reaches it from the origin"
            )
            break
        cursor = ends[1] if ends[0] == cursor else ends[0]
        if section["status"] == "closed":
            problems.append(f"section {section['code']} is closed")
    else:
        if cursor != to_station["milepost_m"]:
            problems.append(
                f"route does not reach {to_station['code']}:"
                " sections stop short of it"
            )
    return sections, problems


def _minimum_minutes(
    sections: list[dict[str, Any]],
    loco_max_speed_kmh: int,
    caps: dict[int, int] | None = None,
) -> float:
    total = 0.0
    for section in sections:
        speed = min(section["speed_limit_kmh"], loco_max_speed_kmh)
        if section["status"] == "restricted":
            speed = min(speed, 15)
        cap = (caps or {}).get(int(section["id"]))
        if cap:
            speed = min(speed, cap)
        total += section["length_m"] / 1000 / speed * 60
    return total


def _weather_problems(
    store: Store,
    sections: list[dict[str, Any]],
    *,
    on: date,
    depart_min: int,
    arrive_min: int,
) -> tuple[dict[int, int], list[str]]:
    """Weather caps over the window; a closure is a planning problem."""
    caps = route_caps(
        store, sections, on=on, depart_min=depart_min, arrive_min=arrive_min
    )
    problems = [
        f"section {section['code']} is closed by a weather restriction"
        for section in sections
        if caps.get(int(section["id"])) == 0
    ]
    return caps, problems


def service_conflicts(
    store: Store,
    *,
    service_date: date,
    formation_id: int,
    sections: list[dict[str, Any]],
    depart_min: int,
    arrive_min: int,
    exclude_service_id: int | None = None,
) -> list[str]:
    """Clashes with other live services on the same date."""
    conflicts: list[str] = []
    single_ids = {s["id"] for s in sections if s["track"] == "single"}
    others = store.all(
        "SELECT * FROM services WHERE service_date = ?"
        " AND status IN ('planned', 'confirmed')"
        " AND depart_min < ? AND ? < arrive_min",
        (service_date.isoformat(), arrive_min, depart_min),
    )
    for other in others:
        if exclude_service_id is not None and other["id"] == exclude_service_id:
            continue
        window = (
            f"{format_time(other['depart_min'])}" f"-{format_time(other['arrive_min'])}"
        )
        if other["formation_id"] == formation_id:
            conflicts.append(
                f"formation is already booked on service {other['code']} {window}"
            )
            continue
        if not single_ids:
            continue
        other_sections = sections_between(
            store, other["from_station_id"], other["to_station_id"]
        )
        shared = [
            s["code"]
            for s in other_sections
            if s["id"] in single_ids and s["track"] == "single"
        ]
        if shared:
            conflicts.append(
                f"single-line section(s) {', '.join(shared)} occupied by"
                f" service {other['code']} {window}"
            )
    return conflicts


def _service_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    formation = get_formation(store, row["formation_id"])
    start = get_station(store, row["from_station_id"])
    end = get_station(store, row["to_station_id"])
    sections = sections_between(store, start["id"], end["id"])
    return {
        "id": row["id"],
        "code": row["code"],
        "service_date": row["service_date"],
        "formation": formation["code"],
        "from_station": start["code"],
        "to_station": end["code"],
        "depart": format_time(row["depart_min"]),
        "arrive": format_time(row["arrive_min"]),
        "duration_min": row["arrive_min"] - row["depart_min"],
        "kind": row["kind"],
        "status": row["status"],
        "sections": [s["code"] for s in sections],
    }


def get_service(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    if isinstance(ref, int) or str(ref).isdigit():
        row = store.one("SELECT * FROM services WHERE id = ?", (int(ref),))
        if row is not None:
            return row
    code = normalize_code(str(ref), what="service code")
    if on is not None:
        row = store.one(
            "SELECT * FROM services WHERE code = ? AND service_date = ?",
            (code, on.isoformat()),
        )
    else:
        rows = store.all(
            "SELECT * FROM services WHERE code = ? ORDER BY service_date", (code,)
        )
        if len(rows) > 1:
            raise ValidationError(
                f"service {code} runs on several dates; give --on to pick one"
            )
        row = rows[0] if rows else None
    if row is None:
        raise NotFoundError(f"no such service: {ref!r}")
    return row


def plan_service(
    store: Store,
    actor: str | None,
    *,
    code: str,
    service_date: date,
    formation_ref: str | int,
    from_station: str | int,
    to_station: str | int,
    depart_min: int,
    arrive_min: int,
    kind: str = "timetabled",
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="service code")
    if kind not in SERVICE_KINDS:
        raise ValidationError(f"kind must be one of {SERVICE_KINDS}: {kind!r}")
    if arrive_min <= depart_min:
        raise ValidationError("arrival must be after departure")
    with store.write():
        formation = get_formation(store, formation_ref)
        if formation["status"] != "ready":
            raise FitnessError(
                f"formation {formation['code']} is {formation['status']}," " not ready"
            )
        start = get_station(store, from_station)
        end = get_station(store, to_station)
        if start["id"] == end["id"]:
            raise ValidationError("a service needs two different stations")
        problems = formation_problems(store, formation, service_date)
        sections, route_problems = _route_problems(store, start, end)
        problems.extend(route_problems)
        loco = get_locomotive(store, formation["locomotive_id"])
        if sections:
            caps, weather_problems = _weather_problems(
                store,
                sections,
                on=service_date,
                depart_min=depart_min,
                arrive_min=arrive_min,
            )
            problems.extend(weather_problems)
            minimum = _minimum_minutes(sections, loco["max_speed_kmh"], caps)
            if arrive_min - depart_min < minimum:
                problems.append(
                    f"scheduled {arrive_min - depart_min}min is faster than"
                    f" the {minimum:.0f}min minimum at line speed"
                )
        train_length = _formation_view(store, formation, service_date)["length_m"]
        for station in (start, end):
            if train_length > station["platform_length_m"]:
                problems.append(
                    f"train is {train_length}m but {station['code']}"
                    f" platform is {station['platform_length_m']}m"
                )
        conflicts = service_conflicts(
            store,
            service_date=service_date,
            formation_id=formation["id"],
            sections=sections,
            depart_min=depart_min,
            arrive_min=arrive_min,
        )
        problems.extend(conflicts)
        if problems:
            raise FitnessError(
                f"service {code} cannot be planned: " + "; ".join(problems)
            )
        try:
            service_id = store.execute(
                "INSERT INTO services (code, service_date, formation_id,"
                " from_station_id, to_station_id, depart_min, arrive_min,"
                " kind, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    service_date.isoformat(),
                    formation["id"],
                    start["id"],
                    end["id"],
                    depart_min,
                    arrive_min,
                    kind,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"service {code} already exists on {service_date}"
            ) from exc
        store.audit(actor, "service.plan", "service", service_id, {"code": code})
        return _service_view(store, get_service(store, service_id))


def list_services(
    store: Store,
    *,
    on: date | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in SERVICE_STATUSES:
        raise ValidationError(f"unknown service status: {status!r}")
    sql = "SELECT * FROM services WHERE 1 = 1"
    params: list[Any] = []
    if on is not None:
        sql += " AND service_date = ?"
        params.append(on.isoformat())
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY service_date, depart_min, code"
    return [_service_view(store, r) for r in store.all(sql, tuple(params))]


def show_service(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _service_view(store, get_service(store, ref, on=on))


def set_service_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_service(store, ref, on=on)
        check_transition("service", row["status"], status, SERVICE_STATUSES)
        if status == "confirmed":
            # Re-validate at confirmation: papers may have expired or a
            # section closed since the service was planned.
            formation = get_formation(store, row["formation_id"])
            service_date = date.fromisoformat(row["service_date"])
            problems = formation_problems(store, formation, service_date)
            start = get_station(store, row["from_station_id"])
            end = get_station(store, row["to_station_id"])
            sections, route_problems = _route_problems(store, start, end)
            problems.extend(route_problems)
            caps, weather_problems = _weather_problems(
                store,
                sections,
                on=service_date,
                depart_min=row["depart_min"],
                arrive_min=row["arrive_min"],
            )
            problems.extend(weather_problems)
            loco = get_locomotive(store, formation["locomotive_id"])
            minimum = _minimum_minutes(sections, loco["max_speed_kmh"], caps)
            if row["arrive_min"] - row["depart_min"] < minimum:
                problems.append(
                    f"scheduled {row['arrive_min'] - row['depart_min']}min is"
                    f" faster than the {minimum:.0f}min minimum under the"
                    " weather restrictions in force"
                )
            problems.extend(
                service_conflicts(
                    store,
                    service_date=service_date,
                    formation_id=formation["id"],
                    sections=sections,
                    depart_min=row["depart_min"],
                    arrive_min=row["arrive_min"],
                    exclude_service_id=row["id"],
                )
            )
            if problems:
                raise FitnessError(
                    f"service {row['code']} cannot be confirmed: " + "; ".join(problems)
                )
        store.execute(
            "UPDATE services SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "service.status",
            "service",
            row["id"],
            {"from": row["status"], "to": status},
        )
        return _service_view(store, get_service(store, row["id"]))
