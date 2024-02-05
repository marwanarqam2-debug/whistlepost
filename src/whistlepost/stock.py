"""Rolling stock: locomotives and the vehicles they haul.

A steam locomotive needs a boiler certificate; every locomotive and
vehicle needs a periodic exam. Fitness is a derived fact, never a
stored flag: ``locomotive_fitness`` answers for a given date from the
certificate/exam dates and the status machine, so a locomotive that
was fit when a service was planned stops being fit the day its boiler
ticket expires. Setting a locomotive or vehicle ``operational`` is
refused while its papers are out of date.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from typing import Any

from .errors import FitnessError, NotFoundError, ValidationError, conflict_or_validation
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_tonnes, require_int_range, require_text

LOCO_KINDS = ("steam", "diesel")
VEHICLE_KINDS = ("carriage", "brake_van", "wagon", "van")
BRAKE_TYPES = ("vacuum", "air", "hand", "none")

STOCK_STATUSES: dict[str, tuple[str, ...]] = {
    "stored": ("operational", "maintenance", "withdrawn"),
    "operational": ("maintenance", "stored", "withdrawn"),
    "maintenance": ("operational", "stored", "withdrawn"),
    "withdrawn": ("stored",),
}

_WHEEL_RE = re.compile(r"^\d{1,2}(-\d{1,2}){1,3}$|^[A-D]$|^\d{1,2}w$")


def _home_code(store: Store, station_id: int | None) -> str | None:
    if station_id is None:
        return None
    row = store.one("SELECT code FROM stations WHERE id = ?", (station_id,))
    return row["code"] if row else None


def locomotive_fitness(row: dict[str, Any], on: date) -> list[str]:
    """Reasons this locomotive may not run on ``on`` (empty = fit)."""
    reasons: list[str] = []
    if row["status"] != "operational":
        reasons.append(f"status is {row['status']}, not operational")
    if row["kind"] == "steam":
        cert = row["boiler_cert_expires"]
        if cert is None:
            reasons.append("no boiler certificate recorded")
        elif date.fromisoformat(cert) < on:
            reasons.append(f"boiler certificate expired {cert}")
    if date.fromisoformat(row["exam_due"]) < on:
        reasons.append(f"exam overdue since {row['exam_due']}")
    return reasons


def vehicle_fitness(row: dict[str, Any], on: date) -> list[str]:
    reasons: list[str] = []
    if row["status"] != "operational":
        reasons.append(f"status is {row['status']}, not operational")
    if date.fromisoformat(row["exam_due"]) < on:
        reasons.append(f"exam overdue since {row['exam_due']}")
    return reasons


def _loco_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    reasons = locomotive_fitness(row, on)
    return {
        "id": row["id"],
        "number": row["number"],
        "name": row["name"],
        "kind": row["kind"],
        "wheel_arrangement": row["wheel_arrangement"],
        "built_year": row["built_year"],
        "weight": format_tonnes(row["weight_kg"]),
        "weight_kg": row["weight_kg"],
        "max_trailing": format_tonnes(row["max_trailing_kg"]),
        "max_trailing_kg": row["max_trailing_kg"],
        "max_speed_kmh": row["max_speed_kmh"],
        "length_m": row["length_m"],
        "tractive_effort_kn": row["tractive_effort_deci_kn"] / 10,
        "boiler_cert_expires": row["boiler_cert_expires"],
        "exam_due": row["exam_due"],
        "home_station": _home_code(store, row["home_station_id"]),
        "status": row["status"],
        "fit": not reasons,
        "unfit_reasons": reasons,
    }


def _vehicle_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    reasons = vehicle_fitness(row, on)
    return {
        "id": row["id"],
        "number": row["number"],
        "kind": row["kind"],
        "seats": row["seats"],
        "payload_kg": row["payload_kg"],
        "weight": format_tonnes(row["weight_kg"]),
        "weight_kg": row["weight_kg"],
        "length_m": row["length_m"],
        "brake_type": row["brake_type"],
        "exam_due": row["exam_due"],
        "home_station": _home_code(store, row["home_station_id"]),
        "status": row["status"],
        "fit": not reasons,
        "unfit_reasons": reasons,
    }


def get_locomotive(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "locomotives", "number", ref)
    if row is None:
        raise NotFoundError(f"no such locomotive: {ref!r}")
    return row


def get_vehicle(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "vehicles", "number", ref)
    if row is None:
        raise NotFoundError(f"no such vehicle: {ref!r}")
    return row


def _validate_number(number: str, what: str) -> str:
    value = require_text(number, what=f"{what} number", max_len=20)
    if any(ch.isspace() for ch in value):
        raise ValidationError(f"{what} number must not contain spaces: {number!r}")
    return value


def add_locomotive(
    store: Store,
    actor: str | None,
    *,
    number: str,
    kind: str,
    wheel_arrangement: str,
    weight_kg: int,
    max_trailing_kg: int,
    max_speed_kmh: int,
    tractive_effort_deci_kn: int,
    exam_due: date,
    name: str | None = None,
    built_year: int | None = None,
    boiler_cert_expires: date | None = None,
    home_station: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    number = _validate_number(number, "locomotive")
    if kind not in LOCO_KINDS:
        raise ValidationError(f"kind must be one of {LOCO_KINDS}: {kind!r}")
    if not _WHEEL_RE.match(wheel_arrangement.strip()):
        raise ValidationError(
            f"invalid wheel arrangement: {wheel_arrangement!r} (e.g. 2-6-2, 0-6-0, B)"
        )
    if kind == "steam" and boiler_cert_expires is None:
        raise ValidationError("a steam locomotive needs a boiler certificate expiry")
    if kind == "diesel" and boiler_cert_expires is not None:
        raise ValidationError("a diesel locomotive has no boiler certificate")
    require_int_range(weight_kg, what="weight_kg", low=1000, high=300_000)
    require_int_range(max_trailing_kg, what="max_trailing_kg", low=1000, high=2_000_000)
    require_int_range(max_speed_kmh, what="max_speed_kmh", low=5, high=160)
    require_int_range(tractive_effort_deci_kn, what="tractive_effort", low=1, high=5000)
    if built_year is not None:
        require_int_range(built_year, what="built_year", low=1800, high=2100)
    with store.write():
        home_id = (
            get_station(store, home_station)["id"] if home_station is not None else None
        )
        try:
            loco_id = store.execute(
                "INSERT INTO locomotives (number, name, kind, wheel_arrangement,"
                " built_year, weight_kg, max_trailing_kg, max_speed_kmh,"
                " tractive_effort_deci_kn, boiler_cert_expires, exam_due,"
                " home_station_id, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    number,
                    name.strip() if name else None,
                    kind,
                    wheel_arrangement.strip(),
                    built_year,
                    weight_kg,
                    max_trailing_kg,
                    max_speed_kmh,
                    tractive_effort_deci_kn,
                    boiler_cert_expires.isoformat() if boiler_cert_expires else None,
                    exam_due.isoformat(),
                    home_id,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"locomotive number already exists: {number}"
            ) from exc
        store.audit(actor, "locomotive.add", "locomotive", loco_id, {"number": number})
        return _loco_view(store, get_locomotive(store, loco_id), date.today())


def list_locomotives(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in STOCK_STATUSES:
        raise ValidationError(f"unknown stock status: {status!r}")
    sql = "SELECT * FROM locomotives"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY number"
    return [_loco_view(store, r, on or date.today()) for r in store.all(sql, params)]


def show_locomotive(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _loco_view(store, get_locomotive(store, ref), on or date.today())


def open_blocking_defects(
    store: Store, kind: str, asset_id: int
) -> list[dict[str, Any]]:
    """Open major/safety defects that stop this asset running.

    The one definition of "blocking": stock status changes, formation
    fitness and steamings all ask here, so the rule cannot drift.
    ``kind`` is ``locomotive`` or ``vehicle``; the column name is a
    closed literal chosen from those two, never caller text.
    """
    column = "locomotive_id" if kind == "locomotive" else "vehicle_id"
    return store.all(
        f"SELECT * FROM defects WHERE {column} = ?"  # noqa: S608
        " AND status IN ('open', 'in_progress')"
        " AND severity IN ('major', 'safety') ORDER BY id",
        (asset_id,),
    )


def _blocking_defect_reasons(store: Store, kind: str, asset_id: int) -> list[str]:
    return [
        f"open {r['severity']} defect: {r['title']}"
        for r in open_blocking_defects(store, kind, asset_id)
    ]


def set_locomotive_status(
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
        row = get_locomotive(store, ref)
        check_transition("locomotive", row["status"], status, STOCK_STATUSES)
        if status == "operational":
            probe = {**row, "status": "operational"}
            reasons = locomotive_fitness(probe, on)
            reasons += _blocking_defect_reasons(store, "locomotive", int(row["id"]))
            if reasons:
                raise FitnessError(
                    f"locomotive {row['number']} cannot enter service: "
                    + "; ".join(reasons)
                )
        store.execute(
            "UPDATE locomotives SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "locomotive.status",
            "locomotive",
            row["id"],
            {"from": row["status"], "to": status},
        )
        return _loco_view(store, get_locomotive(store, row["id"]), on)


def renew_locomotive_papers(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    exam_due: date | None = None,
    boiler_cert_expires: date | None = None,
) -> dict[str, Any]:
    """Record a fresh exam and/or boiler certificate (never backwards)."""
    actor = require_actor(actor)
    if exam_due is None and boiler_cert_expires is None:
        raise ValidationError("nothing to renew: give --exam-due and/or --boiler-cert")
    with store.write():
        row = get_locomotive(store, ref)
        if boiler_cert_expires is not None:
            if row["kind"] != "steam":
                raise ValidationError("only steam locomotives carry a boiler cert")
            if boiler_cert_expires.isoformat() <= (row["boiler_cert_expires"] or ""):
                raise ValidationError(
                    "new boiler certificate does not extend the current one"
                )
            store.execute(
                "UPDATE locomotives SET boiler_cert_expires = ? WHERE id = ?",
                (boiler_cert_expires.isoformat(), row["id"]),
            )
        if exam_due is not None:
            if exam_due.isoformat() <= row["exam_due"]:
                raise ValidationError("new exam date does not extend the current one")
            store.execute(
                "UPDATE locomotives SET exam_due = ? WHERE id = ?",
                (exam_due.isoformat(), row["id"]),
            )
        store.audit(
            actor,
            "locomotive.papers",
            "locomotive",
            row["id"],
            {
                "exam_due": exam_due.isoformat() if exam_due else None,
                "boiler_cert_expires": (
                    boiler_cert_expires.isoformat() if boiler_cert_expires else None
                ),
            },
        )
        return _loco_view(store, get_locomotive(store, row["id"]), date.today())


def add_vehicle(
    store: Store,
    actor: str | None,
    *,
    number: str,
    kind: str,
    weight_kg: int,
    length_m: int,
    brake_type: str,
    exam_due: date,
    seats: int = 0,
    payload_kg: int = 0,
    home_station: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    number = _validate_number(number, "vehicle")
    if kind not in VEHICLE_KINDS:
        raise ValidationError(f"kind must be one of {VEHICLE_KINDS}: {kind!r}")
    if brake_type not in BRAKE_TYPES:
        raise ValidationError(
            f"brake_type must be one of {BRAKE_TYPES}: {brake_type!r}"
        )
    if kind == "carriage" and seats <= 0:
        raise ValidationError("a carriage needs a seat count")
    if kind != "carriage" and seats:
        raise ValidationError(f"a {kind} carries no seated passengers")
    if kind == "brake_van" and brake_type == "none":
        raise ValidationError("a brake van must have a brake")
    require_int_range(weight_kg, what="weight_kg", low=500, high=120_000)
    require_int_range(length_m, what="length_m", low=2, high=40)
    require_int_range(seats, what="seats", low=0, high=200)
    require_int_range(payload_kg, what="payload_kg", low=0, high=120_000)
    with store.write():
        home_id = (
            get_station(store, home_station)["id"] if home_station is not None else None
        )
        try:
            vehicle_id = store.execute(
                "INSERT INTO vehicles (number, kind, seats, payload_kg, weight_kg,"
                " length_m, brake_type, exam_due, home_station_id, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    number,
                    kind,
                    seats,
                    payload_kg,
                    weight_kg,
                    length_m,
                    brake_type,
                    exam_due.isoformat(),
                    home_id,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"vehicle number already exists: {number}"
            ) from exc
        store.audit(actor, "vehicle.add", "vehicle", vehicle_id, {"number": number})
        return _vehicle_view(store, get_vehicle(store, vehicle_id), date.today())


def list_vehicles(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in STOCK_STATUSES:
        raise ValidationError(f"unknown stock status: {status!r}")
    sql = "SELECT * FROM vehicles"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY number"
    return [_vehicle_view(store, r, on or date.today()) for r in store.all(sql, params)]


def show_vehicle(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _vehicle_view(store, get_vehicle(store, ref), on or date.today())


def set_vehicle_status(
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
        row = get_vehicle(store, ref)
        check_transition("vehicle", row["status"], status, STOCK_STATUSES)
        if status == "operational":
            reasons = vehicle_fitness({**row, "status": "operational"}, on)
            reasons += _blocking_defect_reasons(store, "vehicle", int(row["id"]))
            if reasons:
                raise FitnessError(
                    f"vehicle {row['number']} cannot enter service: "
                    + "; ".join(reasons)
                )
        store.execute(
            "UPDATE vehicles SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "vehicle.status",
            "vehicle",
            row["id"],
            {"from": row["status"], "to": status},
        )
        return _vehicle_view(store, get_vehicle(store, row["id"]), on)


def renew_vehicle_exam(
    store: Store, actor: str | None, ref: str | int, *, exam_due: date
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_vehicle(store, ref)
        if exam_due.isoformat() <= row["exam_due"]:
            raise ValidationError("new exam date does not extend the current one")
        store.execute(
            "UPDATE vehicles SET exam_due = ? WHERE id = ?",
            (exam_due.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "vehicle.exam",
            "vehicle",
            row["id"],
            {"exam_due": exam_due.isoformat()},
        )
        return _vehicle_view(store, get_vehicle(store, row["id"]), date.today())


def expiring_papers(
    store: Store, *, within_days: int = 90, on: date | None = None
) -> dict[str, Any]:
    """Certificates and exams expiring soon (or already expired)."""
    require_int_range(within_days, what="within_days", low=0, high=3650)
    on = on or date.today()
    items: list[dict[str, Any]] = []

    def consider(entity: str, number: str, what: str, expires: str | None) -> None:
        if expires is None:
            return
        days = (date.fromisoformat(expires) - on).days
        if days <= within_days:
            items.append(
                {
                    "entity": entity,
                    "number": number,
                    "paper": what,
                    "expires": expires,
                    "days_left": days,
                    "overdue": days < 0,
                }
            )

    for row in store.all("SELECT * FROM locomotives WHERE status <> 'withdrawn'"):
        consider("locomotive", row["number"], "boiler_cert", row["boiler_cert_expires"])
        consider("locomotive", row["number"], "exam", row["exam_due"])
    for row in store.all("SELECT * FROM vehicles WHERE status <> 'withdrawn'"):
        consider("vehicle", row["number"], "exam", row["exam_due"])
    items.sort(key=lambda i: (i["days_left"], i["entity"], i["number"]))
    return {"on": on.isoformat(), "within_days": within_days, "expiring": items}
