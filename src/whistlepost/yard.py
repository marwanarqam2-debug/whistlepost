"""Yard and shunting: where every vehicle actually stands.

A heritage yard is a puzzle of finite siding lengths.  Each siding
belongs to a station, has a kind (carriage, wagon, locomotive, mixed
or headshunt), a capacity in metres and an inspection book: points
and track are examined at least every ninety days, and a failed
examination blocks the road until a pass clears it.  A vehicle or
locomotive stands in exactly one siding, in a numbered position from
the buffer stops, or nowhere on the book at all; occupancy is the
sum of the lengths standing there, never a hand-typed figure.

Stock does not teleport.  The first placement is recorded with who
put it there, and every later movement is a planned shunt: a named
shunter holding the competency in date on the day, a destination
whose kind suits the vehicle and whose projected occupancy --
counting other planned moves in and out -- still fits.  Completing
the move re-checks the road as it then stands (inspection current,
capacity real, vehicle still where the plan left it) and needs a
passed brake test for braked stock; a failed test fails the move
rather than quietly parking a vehicle nobody can stop.  Stock in a
ready formation is not shunted out from under its train.

The due list is the yard foreman's page: roads blocked or awaiting
inspection, roads nearly full, planned moves gone stale, and
operational stock standing nowhere on the book.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, lookup_code_or_id, now_iso
from .values import format_time, normalize_code, require_int_range, require_text

SIDING_KINDS = ("carriage", "wagon", "locomotive", "mixed", "headshunt")
SIDING_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("blocked", "closed"),
    "blocked": ("active", "closed"),
    "closed": (),
}
MOVE_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "cancelled", "failed"),
    "completed": (),
    "cancelled": (),
    "failed": (),
}
INSPECTION_DAYS = 90
NEARLY_FULL_PERCENT = 85
# Which vehicle kinds each siding kind will accept; locomotives are
# accepted by locomotive, mixed and headshunt roads only.
_VEHICLE_KINDS: dict[str, tuple[str, ...]] = {
    "carriage": ("carriage", "brake_van"),
    "wagon": ("wagon", "van", "brake_van"),
    "locomotive": (),
    "mixed": ("carriage", "brake_van", "wagon", "van"),
    "headshunt": ("carriage", "brake_van", "wagon", "van"),
}
_LOCO_SIDINGS = ("locomotive", "mixed", "headshunt")


def get_siding(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "sidings", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such siding: {ref!r}")
    return row


def get_move(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "shunt_moves", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such shunt move: {ref!r}")
    return row


def _asset(
    store: Store,
    *,
    vehicle_ref: str | int | None,
    locomotive_ref: str | int | None,
) -> tuple[str, dict[str, Any]]:
    if (vehicle_ref is None) == (locomotive_ref is None):
        raise ValidationError("name exactly one of a vehicle or a locomotive")
    if vehicle_ref is not None:
        return "vehicle", get_vehicle(store, vehicle_ref)
    if locomotive_ref is None:  # pragma: no cover - guarded above
        raise ValidationError("name exactly one of a vehicle or a locomotive")
    return "locomotive", get_locomotive(store, locomotive_ref)


def _asset_label(kind: str, row: dict[str, Any]) -> str:
    return f"{kind} {row['number']}"


def _placement(store: Store, kind: str, asset_id: int) -> dict[str, Any] | None:
    column = "vehicle_id" if kind == "vehicle" else "locomotive_id"
    return store.one(
        f"SELECT * FROM siding_placements WHERE {column} = ?"  # noqa: S608
        " AND status = 'placed'",
        (asset_id,),
    )


def _placements(store: Store, siding_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT p.*, v.number AS vehicle_number, v.kind AS vehicle_kind,"
        " v.length_m AS vehicle_length, l.number AS locomotive_number,"
        " l.length_m AS locomotive_length"
        " FROM siding_placements p"
        " LEFT JOIN vehicles v ON v.id = p.vehicle_id"
        " LEFT JOIN locomotives l ON l.id = p.locomotive_id"
        " WHERE p.siding_id = ? AND p.status = 'placed'"
        " ORDER BY p.position",
        (siding_id,),
    )


def _occupied_m(store: Store, siding_id: int) -> int:
    total = 0
    for row in _placements(store, siding_id):
        total += int(row["vehicle_length"] or row["locomotive_length"] or 0)
    return total


def _last_inspection(store: Store, siding_id: int, on: date) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM siding_inspections WHERE siding_id = ?"
        " AND on_date <= ? ORDER BY on_date DESC, id DESC",
        (siding_id, on.isoformat()),
    )


def _inspection_state(store: Store, siding: dict[str, Any], on: date) -> dict[str, Any]:
    last = _last_inspection(store, int(siding["id"]), on)
    if last is None:
        return {
            "last_inspection_on": None,
            "last_inspection_passed": None,
            "inspection_due_on": None,
            "inspection_overdue": True,
        }
    due = date.fromisoformat(str(last["on_date"])) + timedelta(days=INSPECTION_DAYS)
    return {
        "last_inspection_on": last["on_date"],
        "last_inspection_passed": bool(last["passed"]),
        "inspection_due_on": due.isoformat(),
        "inspection_overdue": due < on,
    }


def _siding_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    station = get_station(store, int(row["station_id"]))
    placements = _placements(store, int(row["id"]))
    occupied = sum(
        int(p["vehicle_length"] or p["locomotive_length"] or 0) for p in placements
    )
    capacity = int(row["capacity_m"])
    planned = store.all(
        "SELECT code, status FROM shunt_moves WHERE status = 'planned'"
        " AND (from_siding_id = ? OR to_siding_id = ?) ORDER BY code",
        (row["id"], row["id"]),
    )
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "station": station["code"],
        "kind": row["kind"],
        "status": row["status"],
        "capacity_m": capacity,
        "occupied_m": occupied,
        "free_m": capacity - occupied,
        "utilisation_percent": round(100 * occupied / capacity) if capacity else 0,
        "placements": [
            {
                "position": p["position"],
                "asset": p["vehicle_number"] or p["locomotive_number"],
                "asset_kind": "vehicle" if p["vehicle_id"] else "locomotive",
                "vehicle_kind": p["vehicle_kind"],
                "length_m": p["vehicle_length"] or p["locomotive_length"],
                "placed_on": p["placed_on"],
            }
            for p in placements
        ],
        "planned_moves": [str(m["code"]) for m in planned],
    }
    view.update(_inspection_state(store, row, on))
    return view


def _require_shunter(store: Store, person: dict[str, Any], on: date) -> None:
    if person["status"] != "active":
        raise ConflictError(f"{person['code']} is {person['status']}, not active")
    row = store.one(
        "SELECT expires_on FROM competencies"
        " WHERE person_id = ? AND role = 'shunter'",
        (person["id"],),
    )
    if row is None:
        raise ConflictError(f"{person['code']} holds no shunter competency")
    if str(row["expires_on"]) < on.isoformat():
        raise ConflictError(
            f"{person['code']}'s shunter competency expired {row['expires_on']}"
        )


def _require_road_open(
    store: Store, siding: dict[str, Any], on: date, *, verb: str
) -> None:
    if siding["status"] != "active":
        raise ConflictError(
            f"siding {siding['code']} is {siding['status']}; cannot {verb}"
        )
    state = _inspection_state(store, siding, on)
    if state["last_inspection_on"] is None:
        raise ConflictError(
            f"siding {siding['code']} has no inspection on the book;"
            f" inspect it before stock is {verb}"
        )
    if state["inspection_overdue"]:
        raise ConflictError(
            f"siding {siding['code']} inspection was due"
            f" {state['inspection_due_on']}; inspect it before stock is {verb}"
        )
    if not state["last_inspection_passed"]:
        raise ConflictError(
            f"siding {siding['code']} last inspection failed;"
            f" a pass is needed before stock is {verb}"
        )


def _require_suits(siding: dict[str, Any], kind: str, asset: dict[str, Any]) -> None:
    if kind == "locomotive":
        if siding["kind"] not in _LOCO_SIDINGS:
            raise ConflictError(
                f"a locomotive does not belong in a {siding['kind']} siding"
                f" ({siding['code']})"
            )
        return
    if asset["kind"] not in _VEHICLE_KINDS[str(siding["kind"])]:
        raise ConflictError(
            f"a {asset['kind']} does not belong in a {siding['kind']} siding"
            f" ({siding['code']})"
        )


def _require_not_in_ready_formation(
    store: Store, kind: str, asset: dict[str, Any]
) -> None:
    if kind == "vehicle":
        row = store.one(
            "SELECT f.code AS code FROM formation_vehicles fv"
            " JOIN formations f ON f.id = fv.formation_id"
            " WHERE fv.vehicle_id = ? AND f.status = 'ready'",
            (asset["id"],),
        )
    else:
        row = store.one(
            "SELECT code FROM formations WHERE locomotive_id = ?"
            " AND status = 'ready'",
            (asset["id"],),
        )
    if row is not None:
        raise ConflictError(
            f"{_asset_label(kind, asset)} is in ready formation {row['code']};"
            " stand the formation down before shunting it"
        )


def _projected_occupied_m(
    store: Store, siding_id: int, *, exclude_move_id: int | None = None
) -> int:
    """Occupancy once every other planned move has happened."""
    occupied = _occupied_m(store, siding_id)
    rows = store.all(
        "SELECT m.*, v.length_m AS vehicle_length,"
        " l.length_m AS locomotive_length FROM shunt_moves m"
        " LEFT JOIN vehicles v ON v.id = m.vehicle_id"
        " LEFT JOIN locomotives l ON l.id = m.locomotive_id"
        " WHERE m.status = 'planned'"
        " AND (m.from_siding_id = ? OR m.to_siding_id = ?)",
        (siding_id, siding_id),
    )
    for row in rows:
        if exclude_move_id is not None and int(row["id"]) == exclude_move_id:
            continue
        length = int(row["vehicle_length"] or row["locomotive_length"] or 0)
        if row["to_siding_id"] == siding_id:
            occupied += length
        if row["from_siding_id"] == siding_id:
            occupied -= length
    return occupied


def _renumber(store: Store, siding_id: int) -> None:
    rows = store.all(
        "SELECT id FROM siding_placements WHERE siding_id = ?"
        " AND status = 'placed' ORDER BY position, id",
        (siding_id,),
    )
    # Two passes via negative positions keep the partial unique
    # index on (siding, position) happy while rows swap numbers.
    for index, row in enumerate(rows, start=1):
        store.execute(
            "UPDATE siding_placements SET position = ? WHERE id = ?",
            (-index, row["id"]),
        )
    for index, row in enumerate(rows, start=1):
        store.execute(
            "UPDATE siding_placements SET position = ? WHERE id = ?",
            (index, row["id"]),
        )


def add_siding(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    station_ref: str | int,
    kind: str,
    capacity_m: int,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="siding code")
    name = require_text(name, what="siding name", max_len=120)
    if kind not in SIDING_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(SIDING_KINDS)}")
    require_int_range(capacity_m, what="capacity metres", low=10, high=2000)
    with store.write():
        if store.one("SELECT id FROM sidings WHERE code = ?", (code,)):
            raise ConflictError(f"siding {code} already exists")
        station = get_station(store, station_ref)
        if station["status"] == "closed":
            raise ConflictError(f"station {station['code']} is closed")
        siding_id = store.execute(
            "INSERT INTO sidings (code, name, station_id, kind,"
            " capacity_m, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'active', ?)",
            (code, name, station["id"], kind, capacity_m, now_iso()),
        )
        store.audit(
            actor,
            "yard.siding_add",
            "siding",
            siding_id,
            {"code": code, "kind": kind, "station": station["code"]},
        )
        return _siding_view(store, get_siding(store, siding_id))


def inspect_siding(
    store: Store,
    actor: str | None,
    siding_ref: str | int,
    *,
    inspector_ref: str | int,
    passed: bool,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Examine the road; a fail blocks it, a pass can clear a block."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        siding = get_siding(store, siding_ref)
        if siding["status"] == "closed":
            raise ConflictError(f"siding {siding['code']} is closed")
        inspector = get_person(store, inspector_ref)
        if inspector["status"] != "active":
            raise ConflictError(f"inspector {inspector['code']} is not active")
        store.execute(
            "INSERT INTO siding_inspections (siding_id, inspector_id,"
            " on_date, passed, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                siding["id"],
                inspector["id"],
                on.isoformat(),
                1 if passed else 0,
                note.strip()[:300],
                now_iso(),
            ),
        )
        if not passed and siding["status"] == "active":
            store.execute(
                "UPDATE sidings SET status = 'blocked' WHERE id = ?",
                (siding["id"],),
            )
            store.execute(
                "INSERT INTO siding_blocks (siding_id, blocked_on, reason,"
                " created_at) VALUES (?, ?, ?, ?)",
                (
                    siding["id"],
                    on.isoformat(),
                    note.strip()[:300] or "failed inspection",
                    now_iso(),
                ),
            )
        elif passed and siding["status"] == "blocked":
            # A pass clears only a block raised by a failed
            # inspection, never one placed by hand for other work.
            block = store.one(
                "SELECT * FROM siding_blocks WHERE siding_id = ?"
                " AND cleared_on IS NULL ORDER BY id DESC",
                (siding["id"],),
            )
            if block is not None and str(block["reason"]).startswith(
                "failed inspection"
            ):
                store.execute(
                    "UPDATE siding_blocks SET cleared_on = ?,"
                    " cleared_by_id = ? WHERE id = ?",
                    (on.isoformat(), inspector["id"], block["id"]),
                )
                store.execute(
                    "UPDATE sidings SET status = 'active' WHERE id = ?",
                    (siding["id"],),
                )
        store.audit(
            actor,
            "yard.siding_inspect",
            "siding",
            int(siding["id"]),
            {"code": siding["code"], "passed": passed},
        )
        return _siding_view(store, get_siding(store, int(siding["id"])), on)


def block_siding(
    store: Store,
    actor: str | None,
    siding_ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="block reason", max_len=300)
    on = on or date.today()
    with store.write():
        siding = get_siding(store, siding_ref)
        check_transition("siding", str(siding["status"]), "blocked", SIDING_STATUSES)
        inbound = store.one(
            "SELECT code FROM shunt_moves WHERE to_siding_id = ?"
            " AND status = 'planned' ORDER BY code",
            (siding["id"],),
        )
        if inbound is not None:
            raise ConflictError(
                f"move {inbound['code']} is planned into {siding['code']};"
                " cancel it before blocking the road"
            )
        store.execute(
            "UPDATE sidings SET status = 'blocked' WHERE id = ?", (siding["id"],)
        )
        store.execute(
            "INSERT INTO siding_blocks (siding_id, blocked_on, reason,"
            " created_at) VALUES (?, ?, ?, ?)",
            (siding["id"], on.isoformat(), reason, now_iso()),
        )
        store.audit(
            actor,
            "yard.siding_block",
            "siding",
            int(siding["id"]),
            {"code": siding["code"], "reason": reason},
        )
        return _siding_view(store, get_siding(store, int(siding["id"])), on)


def unblock_siding(
    store: Store,
    actor: str | None,
    siding_ref: str | int,
    *,
    cleared_by_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        siding = get_siding(store, siding_ref)
        check_transition("siding", str(siding["status"]), "active", SIDING_STATUSES)
        cleared_by = get_person(store, cleared_by_ref)
        if cleared_by["status"] != "active":
            raise ConflictError(f"{cleared_by['code']} is not active")
        state = _inspection_state(store, siding, on)
        if (
            state["last_inspection_on"] is not None
            and not state["last_inspection_passed"]
        ):
            raise ConflictError(
                f"siding {siding['code']} last inspection failed;"
                " pass an inspection to reopen it"
            )
        store.execute(
            "UPDATE siding_blocks SET cleared_on = ?, cleared_by_id = ?"
            " WHERE siding_id = ? AND cleared_on IS NULL",
            (on.isoformat(), cleared_by["id"], siding["id"]),
        )
        store.execute(
            "UPDATE sidings SET status = 'active' WHERE id = ?", (siding["id"],)
        )
        store.audit(
            actor,
            "yard.siding_unblock",
            "siding",
            int(siding["id"]),
            {"code": siding["code"], "cleared_by": cleared_by["code"]},
        )
        return _siding_view(store, get_siding(store, int(siding["id"])), on)


def close_siding(
    store: Store, actor: str | None, siding_ref: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        siding = get_siding(store, siding_ref)
        check_transition("siding", str(siding["status"]), "closed", SIDING_STATUSES)
        standing = _placements(store, int(siding["id"]))
        if standing:
            raise ConflictError(
                f"{len(standing)} vehicle(s) still stand in {siding['code']};"
                " shunt them out before closing it"
            )
        planned = store.one(
            "SELECT code FROM shunt_moves WHERE status = 'planned'"
            " AND (from_siding_id = ? OR to_siding_id = ?) ORDER BY code",
            (siding["id"], siding["id"]),
        )
        if planned is not None:
            raise ConflictError(
                f"move {planned['code']} still touches {siding['code']}"
            )
        store.execute(
            "UPDATE sidings SET status = 'closed' WHERE id = ?", (siding["id"],)
        )
        store.audit(
            actor,
            "yard.siding_close",
            "siding",
            int(siding["id"]),
            {"code": siding["code"]},
        )
        return _siding_view(store, get_siding(store, int(siding["id"])))


def place_stock(
    store: Store,
    actor: str | None,
    siding_ref: str | int,
    *,
    vehicle_ref: str | int | None = None,
    locomotive_ref: str | int | None = None,
    placed_by_ref: str | int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Record stock standing in a siding for the first time."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        siding = get_siding(store, siding_ref)
        kind, asset = _asset(
            store, vehicle_ref=vehicle_ref, locomotive_ref=locomotive_ref
        )
        _require_road_open(store, siding, on, verb="placed")
        _require_suits(siding, kind, asset)
        if asset["status"] == "withdrawn":
            raise ConflictError(
                f"{_asset_label(kind, asset)} is withdrawn; it stands nowhere"
            )
        existing = _placement(store, kind, int(asset["id"]))
        if existing is not None:
            where = get_siding(store, int(existing["siding_id"]))
            raise ConflictError(
                f"{_asset_label(kind, asset)} already stands in {where['code']};"
                " plan a shunt move instead"
            )
        _require_not_in_ready_formation(store, kind, asset)
        placed_by = get_person(store, placed_by_ref)
        _require_shunter(store, placed_by, on)
        occupied = _occupied_m(store, int(siding["id"]))
        if occupied + int(asset["length_m"]) > int(siding["capacity_m"]):
            raise ConflictError(
                f"{siding['code']} has {int(siding['capacity_m']) - occupied}m"
                f" free; {_asset_label(kind, asset)} needs"
                f" {asset['length_m']}m"
            )
        position = len(_placements(store, int(siding["id"]))) + 1
        store.execute(
            "INSERT INTO siding_placements (siding_id, vehicle_id,"
            " locomotive_id, position, status, placed_on, placed_by_id,"
            " note, created_at) VALUES (?, ?, ?, ?, 'placed', ?, ?, ?, ?)",
            (
                siding["id"],
                asset["id"] if kind == "vehicle" else None,
                asset["id"] if kind == "locomotive" else None,
                position,
                on.isoformat(),
                placed_by["id"],
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "yard.place",
            "siding",
            int(siding["id"]),
            {"siding": siding["code"], "asset": asset["number"]},
        )
        return _siding_view(store, get_siding(store, int(siding["id"])), on)


def plan_move(
    store: Store,
    actor: str | None,
    *,
    vehicle_ref: str | int | None = None,
    locomotive_ref: str | int | None = None,
    to_siding_ref: str | int | None = None,
    shunter_ref: str | int,
    planned_on: date,
    planned_min: int = 9 * 60,
    reason: str = "",
) -> dict[str, Any]:
    """Plan a shunt; ``to_siding_ref=None`` takes stock off the book."""
    actor = require_actor(actor)
    require_int_range(planned_min, what="planned minute", low=0, high=1439)
    with store.write():
        kind, asset = _asset(
            store, vehicle_ref=vehicle_ref, locomotive_ref=locomotive_ref
        )
        if asset["status"] == "withdrawn":
            raise ConflictError(f"{_asset_label(kind, asset)} is withdrawn")
        _require_not_in_ready_formation(store, kind, asset)
        shunter = get_person(store, shunter_ref)
        _require_shunter(store, shunter, planned_on)
        current = _placement(store, kind, int(asset["id"]))
        if current is None and to_siding_ref is None:
            raise ConflictError(
                f"{_asset_label(kind, asset)} stands nowhere on the book;"
                " there is nothing to take out"
            )
        destination = None
        if to_siding_ref is not None:
            destination = get_siding(store, to_siding_ref)
            if current is not None and int(current["siding_id"]) == int(
                destination["id"]
            ):
                raise ConflictError(
                    f"{_asset_label(kind, asset)} already stands in"
                    f" {destination['code']}"
                )
            _require_road_open(store, destination, planned_on, verb="moved in")
            _require_suits(destination, kind, asset)
            projected = _projected_occupied_m(store, int(destination["id"]))
            if projected + int(asset["length_m"]) > int(destination["capacity_m"]):
                raise ConflictError(
                    f"{destination['code']} will have"
                    f" {int(destination['capacity_m']) - projected}m free once"
                    f" planned moves land; {_asset_label(kind, asset)} needs"
                    f" {asset['length_m']}m"
                )
        busy = store.one(
            "SELECT code FROM shunt_moves WHERE status = 'planned'"
            " AND ((? = 'vehicle' AND vehicle_id = ?)"
            " OR (? = 'locomotive' AND locomotive_id = ?))",
            (kind, asset["id"], kind, asset["id"]),
        )
        if busy is not None:
            raise ConflictError(
                f"{_asset_label(kind, asset)} already has planned move"
                f" {busy['code']}"
            )
        code = next_code(store, "shunt_moves", "SHN")
        move_id = store.execute(
            "INSERT INTO shunt_moves (code, vehicle_id, locomotive_id,"
            " from_siding_id, to_siding_id, shunter_id, planned_on,"
            " planned_min, status, reason, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)",
            (
                code,
                asset["id"] if kind == "vehicle" else None,
                asset["id"] if kind == "locomotive" else None,
                current["siding_id"] if current else None,
                destination["id"] if destination else None,
                shunter["id"],
                planned_on.isoformat(),
                planned_min,
                reason.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "yard.move_plan",
            "shunt_move",
            move_id,
            {"code": code, "asset": asset["number"]},
        )
        return _move_view(store, get_move(store, move_id))


def _move_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    if row["vehicle_id"]:
        asset = get_vehicle(store, int(row["vehicle_id"]))
        asset_kind = "vehicle"
    else:
        asset = get_locomotive(store, int(row["locomotive_id"]))
        asset_kind = "locomotive"
    shunter = get_person(store, int(row["shunter_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "asset": asset["number"],
        "asset_kind": asset_kind,
        "from_siding": (
            get_siding(store, int(row["from_siding_id"]))["code"]
            if row["from_siding_id"]
            else None
        ),
        "to_siding": (
            get_siding(store, int(row["to_siding_id"]))["code"]
            if row["to_siding_id"]
            else None
        ),
        "shunter": shunter["code"],
        "planned_on": row["planned_on"],
        "planned_at": format_time(int(row["planned_min"])),
        "status": row["status"],
        "completed_on": row["completed_on"],
        "brake_test_passed": (
            None if row["brake_test_passed"] is None else bool(row["brake_test_passed"])
        ),
        "reason": row["reason"],
        "outcome_note": row["outcome_note"],
    }


def complete_move(
    store: Store,
    actor: str | None,
    move_ref: str | int,
    *,
    brake_test_passed: bool | None = None,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        move = get_move(store, move_ref)
        check_transition("shunt move", str(move["status"]), "completed", MOVE_STATUSES)
        if on < date.fromisoformat(str(move["planned_on"])):
            raise ValidationError("a shunt cannot be completed before its planned day")
        kind = "vehicle" if move["vehicle_id"] else "locomotive"
        asset = (
            get_vehicle(store, int(move["vehicle_id"]))
            if kind == "vehicle"
            else get_locomotive(store, int(move["locomotive_id"]))
        )
        _require_not_in_ready_formation(store, kind, asset)
        shunter = get_person(store, int(move["shunter_id"]))
        _require_shunter(store, shunter, on)
        braked = kind == "locomotive" or asset["brake_type"] != "none"
        if braked and brake_test_passed is not True:
            raise ConflictError(
                f"{_asset_label(kind, asset)} is braked stock;"
                " a passed brake test is needed to complete the move"
                " (record a failed test with fail instead)"
            )
        current = _placement(store, kind, int(asset["id"]))
        current_siding = int(current["siding_id"]) if current else None
        planned_from = int(move["from_siding_id"]) if move["from_siding_id"] else None
        if current_siding != planned_from:
            raise ConflictError(
                f"{_asset_label(kind, asset)} is no longer where move"
                f" {move['code']} left it; replan the shunt"
            )
        destination = None
        if move["to_siding_id"]:
            destination = get_siding(store, int(move["to_siding_id"]))
            _require_road_open(store, destination, on, verb="moved in")
            _require_suits(destination, kind, asset)
            occupied = _occupied_m(store, int(destination["id"]))
            if occupied + int(asset["length_m"]) > int(destination["capacity_m"]):
                raise ConflictError(
                    f"{destination['code']} now has"
                    f" {int(destination['capacity_m']) - occupied}m free;"
                    f" {_asset_label(kind, asset)} needs {asset['length_m']}m"
                )
        if current is not None:
            store.execute(
                "UPDATE siding_placements SET status = 'removed',"
                " removed_on = ? WHERE id = ?",
                (on.isoformat(), current["id"]),
            )
            _renumber(store, int(current["siding_id"]))
        if destination is not None:
            position = len(_placements(store, int(destination["id"]))) + 1
            store.execute(
                "INSERT INTO siding_placements (siding_id, vehicle_id,"
                " locomotive_id, position, status, placed_on,"
                " placed_by_id, note, created_at)"
                " VALUES (?, ?, ?, ?, 'placed', ?, ?, ?, ?)",
                (
                    destination["id"],
                    asset["id"] if kind == "vehicle" else None,
                    asset["id"] if kind == "locomotive" else None,
                    position,
                    on.isoformat(),
                    shunter["id"],
                    note.strip()[:300],
                    now_iso(),
                ),
            )
        store.execute(
            "UPDATE shunt_moves SET status = 'completed',"
            " completed_on = ?, brake_test_passed = ?, outcome_note = ?"
            " WHERE id = ?",
            (
                on.isoformat(),
                None if brake_test_passed is None else (1 if brake_test_passed else 0),
                note.strip()[:300],
                move["id"],
            ),
        )
        store.audit(
            actor,
            "yard.move_complete",
            "shunt_move",
            int(move["id"]),
            {"code": move["code"], "asset": asset["number"]},
        )
        return _move_view(store, get_move(store, int(move["id"])))


def _close_move(
    store: Store,
    actor: str | None,
    move_ref: str | int,
    *,
    target: str,
    note: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what=f"{target} note", max_len=300)
    with store.write():
        move = get_move(store, move_ref)
        check_transition("shunt move", str(move["status"]), target, MOVE_STATUSES)
        brake = 0 if target == "failed" else None
        store.execute(
            "UPDATE shunt_moves SET status = ?, outcome_note = ?,"
            " brake_test_passed = COALESCE(?, brake_test_passed) WHERE id = ?",
            (target, note, brake, move["id"]),
        )
        store.audit(
            actor,
            f"yard.move_{target}",
            "shunt_move",
            int(move["id"]),
            {"code": move["code"], "note": note},
        )
        return _move_view(store, get_move(store, int(move["id"])))


def cancel_move(
    store: Store, actor: str | None, move_ref: str | int, *, note: str
) -> dict[str, Any]:
    return _close_move(store, actor, move_ref, target="cancelled", note=note)


def fail_move(
    store: Store, actor: str | None, move_ref: str | int, *, note: str
) -> dict[str, Any]:
    """Record a shunt abandoned, e.g. on a failed brake test."""
    return _close_move(store, actor, move_ref, target="failed", note=note)


def list_sidings(
    store: Store,
    *,
    station_ref: str | int | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in SIDING_STATUSES:
        raise ValidationError(
            f"status must be one of {', '.join(sorted(SIDING_STATUSES))}"
        )
    sql = "SELECT * FROM sidings WHERE 1 = 1"
    params: list[Any] = []
    if station_ref is not None:
        sql += " AND station_id = ?"
        params.append(get_station(store, station_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY code"
    return [_siding_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_siding(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _siding_view(store, get_siding(store, ref), on)


def list_moves(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in MOVE_STATUSES:
        raise ValidationError(
            f"status must be one of {', '.join(sorted(MOVE_STATUSES))}"
        )
    sql = "SELECT * FROM shunt_moves WHERE 1 = 1"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " AND status = ?"
        params = (status,)
    sql += " ORDER BY planned_on, planned_min, code"
    return [_move_view(store, r) for r in store.all(sql, params)]


def show_move(store: Store, ref: str | int) -> dict[str, Any]:
    return _move_view(store, get_move(store, ref))


def where_is(
    store: Store,
    *,
    vehicle_ref: str | int | None = None,
    locomotive_ref: str | int | None = None,
) -> dict[str, Any]:
    kind, asset = _asset(store, vehicle_ref=vehicle_ref, locomotive_ref=locomotive_ref)
    placement = _placement(store, kind, int(asset["id"]))
    planned = store.one(
        "SELECT code FROM shunt_moves WHERE status = 'planned'"
        " AND ((? = 'vehicle' AND vehicle_id = ?)"
        " OR (? = 'locomotive' AND locomotive_id = ?))",
        (kind, asset["id"], kind, asset["id"]),
    )
    return {
        "asset": asset["number"],
        "asset_kind": kind,
        "status": asset["status"],
        "siding": (
            get_siding(store, int(placement["siding_id"]))["code"]
            if placement
            else None
        ),
        "position": placement["position"] if placement else None,
        "placed_on": placement["placed_on"] if placement else None,
        "planned_move": planned["code"] if planned else None,
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    sidings = list_sidings(store, on=on)
    moves = list_moves(store, status="planned")
    unplaced_vehicles = store.all(
        "SELECT number FROM vehicles WHERE status = 'operational'"
        " AND id NOT IN (SELECT vehicle_id FROM siding_placements"
        " WHERE status = 'placed' AND vehicle_id IS NOT NULL)"
        " ORDER BY number"
    )
    unplaced_locos = store.all(
        "SELECT number FROM locomotives WHERE status = 'operational'"
        " AND id NOT IN (SELECT locomotive_id FROM siding_placements"
        " WHERE status = 'placed' AND locomotive_id IS NOT NULL)"
        " ORDER BY number"
    )
    return {
        "on": on.isoformat(),
        "blocked": [s for s in sidings if s["status"] == "blocked"],
        "inspection_overdue": [
            s for s in sidings if s["status"] != "closed" and s["inspection_overdue"]
        ],
        "nearly_full": [
            s
            for s in sidings
            if s["status"] == "active"
            and s["utilisation_percent"] >= NEARLY_FULL_PERCENT
        ],
        "stale_moves": [m for m in moves if str(m["planned_on"]) < on.isoformat()],
        "unplaced_operational": [str(r["number"]) for r in unplaced_vehicles]
        + [str(r["number"]) for r in unplaced_locos],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    sidings = list_sidings(store, on=on)
    moves = list_moves(store)
    by_status: dict[str, int] = {}
    for move in moves:
        by_status[str(move["status"])] = by_status.get(str(move["status"]), 0) + 1
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "sidings": len(sidings),
        "active_sidings": sum(1 for s in sidings if s["status"] == "active"),
        "blocked_sidings": [s["code"] for s in due["blocked"]],
        "capacity_m": sum(int(s["capacity_m"]) for s in sidings),
        "occupied_m": sum(int(s["occupied_m"]) for s in sidings),
        "vehicles_placed": sum(len(s["placements"]) for s in sidings),
        "moves_by_status": by_status,
        "planned_moves": by_status.get("planned", 0),
        "stale_moves": [m["code"] for m in due["stale_moves"]],
        "inspection_overdue": [s["code"] for s in due["inspection_overdue"]],
        "unplaced_operational": due["unplaced_operational"],
    }
