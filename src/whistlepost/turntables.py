"""Turntables and traversers: turning locomotives at the end of the line.

Every table is registered at its station with the deck length a
locomotive must fit on, the weight the centre bearing will carry,
and how it is driven -- pushed by hand, by the locomotive's own
vacuum, or by an electric motor.  A station keeps one turntable
and one traverser at most; a second deck of the same kind at the
same place is a register error, not a facility.

Fitness is derived, not asserted: in service, inspected within
the half year without failing, no open major or critical defect,
and not locked out.  A failed inspection raises a major defect
and takes the table out of service; remedying it does not return
it -- a passed inspection proves the repair.  Minor defects are
listed but do not stop the table: a stiff handrail is not a
cracked centre casting, and pretending otherwise teaches people
to stop reporting the handrail.

A turning movement is where the rules meet.  The locomotive as
presented -- with or without its tender, which is why length is
recorded per movement rather than read off the locomotive
register, which carries no length -- must fit the deck, and its
registered weight must be within capacity.  A fit leaving less
than a hand's breadth of clearance names who banked it on.  The
operator holds a shunter competency in date: a locomotive
balanced on a deck is a shunting move, whoever pushes.  Wind
limits a hand-pushed deck first and a vacuum table later; an
electric motor does not care.  Lockout is the workshop's word:
a locked-out table is unfit whatever its inspections say.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person, require_competency
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .stock import get_locomotive
from .store import Store, lookup_code_or_id, now_iso
from .values import format_tonnes, normalize_code, require_int_range, require_text

KINDS = ("turntable", "traverser")
DRIVES = ("manual", "vacuum", "electric")
STATUSES: dict[str, tuple[str, ...]] = {
    "in_service": ("out_of_service", "withdrawn"),
    "out_of_service": ("in_service", "withdrawn"),
    "withdrawn": (),
}
VERDICTS = ("pass", "pass_with_defects", "fail")
SEVERITIES = ("minor", "major", "critical")
DEFECT_DUE_DAYS = {"minor": 60, "major": 14, "critical": 2}
BLOCKING_SEVERITIES = ("major", "critical")
INSPECTION_INTERVAL_DAYS = 182
INSPECTION_DUE_SOON_DAYS = 30
WIND_LIMIT_KMH: dict[str, int | None] = {"manual": 40, "vacuum": 65, "electric": None}
TIGHT_CLEARANCE_MM = 300


def _require_choice(value: str, choices: tuple[str, ...], what: str) -> str:
    if value not in choices:
        raise ValidationError(f"{what} must be one of {', '.join(choices)}")
    return value


def get_table(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "turntables", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such turntable: {ref!r}")
    return row


def _last_inspection(store: Store, table_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT i.*, p.code AS inspected_by_code FROM turntable_inspections i"
        " JOIN people p ON p.id = i.inspected_by_id"
        " WHERE i.table_id = ? ORDER BY i.on_date DESC, i.id DESC",
        (table_id,),
    )


def _open_defects(store: Store, table_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT d.*, p.code AS reported_by_code FROM turntable_defects d"
        " JOIN people p ON p.id = d.reported_by_id"
        " WHERE d.table_id = ? AND d.status = 'open' ORDER BY d.due_on, d.id",
        (table_id,),
    )


def _active_lockout(store: Store, table_id: int, on: date) -> dict[str, Any] | None:
    return store.one(
        "SELECT l.*, p.code AS locked_by_code FROM turntable_lockouts l"
        " JOIN people p ON p.id = l.locked_by_id"
        " WHERE l.table_id = ? AND l.starts_on <= ?"
        " AND l.released_on IS NULL"
        " AND (l.ends_on IS NULL OR l.ends_on >= ?)"
        " ORDER BY l.starts_on DESC, l.id DESC",
        (table_id, on.isoformat(), on.isoformat()),
    )


def _defect_view(row: dict[str, Any], on: date) -> dict[str, Any]:
    return {
        "code": row["code"],
        "severity": row["severity"],
        "description": row["description"],
        "reported_on": row["reported_on"],
        "reported_by": row["reported_by_code"],
        "due_on": row["due_on"],
        "overdue": str(row["due_on"]) < on.isoformat(),
        "status": row["status"],
    }


def _lockout_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": row["code"],
        "reason": row["reason"],
        "locked_by": row["locked_by_code"],
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
    }


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    station = get_station(store, int(row["station_id"]))["code"]
    inspection = _last_inspection(store, int(row["id"]))
    defects = _open_defects(store, int(row["id"]))
    lockout = _active_lockout(store, int(row["id"]), on)
    inspection_due = None
    if inspection is not None:
        inspection_due = date.fromisoformat(str(inspection["on_date"])) + timedelta(
            days=INSPECTION_INTERVAL_DAYS
        )
    reasons: list[str] = []
    if row["status"] != "in_service":
        reasons.append(f"table is {row['status']}")
    if inspection is None:
        reasons.append("never inspected")
    elif inspection["verdict"] == "fail":
        reasons.append(f"last inspection failed on {inspection['on_date']}")
    elif inspection_due is not None and inspection_due < on:
        reasons.append(f"inspection fell due {inspection_due.isoformat()}")
    for defect in defects:
        if defect["severity"] in BLOCKING_SEVERITIES:
            reasons.append(f"open {defect['severity']} defect {defect['code']}")
    if lockout is not None:
        reasons.append(
            f"locked out ({lockout['code']}) since {lockout['starts_on']}:"
            f" {lockout['reason']}"
        )
    movements = store.one(
        "SELECT COUNT(*) AS n FROM turntable_movements WHERE table_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "drive": row["drive"],
        "station": station,
        "deck_length_mm": row["deck_length_mm"],
        "capacity_kg": row["capacity_kg"],
        "capacity": format_tonnes(int(row["capacity_kg"])),
        "wind_limit_kmh": WIND_LIMIT_KMH[str(row["drive"])],
        "built_year": row["built_year"],
        "status": row["status"],
        "registered_on": row["registered_on"],
        "last_inspection": (
            {
                "code": inspection["code"],
                "on": inspection["on_date"],
                "by": inspection["inspected_by_code"],
                "verdict": inspection["verdict"],
            }
            if inspection
            else None
        ),
        "inspection_due_on": (inspection_due.isoformat() if inspection_due else None),
        "open_defects": [_defect_view(d, on) for d in defects],
        "lockout": _lockout_view(lockout) if lockout else None,
        "movements": int(movements["n"]) if movements else 0,
        "fit": not reasons,
        "fitness_reasons": reasons,
    }


def add_table(
    store: Store,
    actor: str | None,
    *,
    code: str,
    station_ref: str | int,
    kind: str = "turntable",
    drive: str = "manual",
    deck_length_mm: int,
    capacity_kg: int,
    built_year: int | None = None,
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="turntable code")
    _require_choice(kind, KINDS, "kind")
    _require_choice(drive, DRIVES, "drive")
    deck_length_mm = require_int_range(
        deck_length_mm, what="deck_length_mm", low=3_000, high=40_000
    )
    capacity_kg = require_int_range(
        capacity_kg, what="capacity_kg", low=5_000, high=300_000
    )
    if built_year is not None:
        built_year = require_int_range(
            built_year, what="built_year", low=1800, high=2100
        )
    registered_on = registered_on or date.today()
    with store.write():
        station_id = int(get_station(store, station_ref)["id"])
        if store.one("SELECT id FROM turntables WHERE code = ?", (code,)):
            raise ConflictError(f"turntable {code} already exists")
        clash = store.one(
            "SELECT code FROM turntables WHERE station_id = ? AND kind = ?"
            " AND status != 'withdrawn'",
            (station_id, kind),
        )
        if clash:
            raise ConflictError(
                f"{clash['code']} is already the {kind} at that station;"
                " withdraw it before registering another"
            )
        table_id = store.execute(
            "INSERT INTO turntables (code, station_id, kind, drive,"
            " deck_length_mm, capacity_kg, built_year, status,"
            " registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'in_service', ?, ?)",
            (
                code,
                station_id,
                kind,
                drive,
                deck_length_mm,
                capacity_kg,
                built_year,
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "turntable.add",
            "turntables",
            table_id,
            {"code": code, "kind": kind, "drive": drive},
        )
        return _view(store, get_table(store, table_id), registered_on)


def set_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="status reason", max_len=300)
    if status == "out_of_service":
        raise ValidationError(
            "a table leaves service through a failed inspection or a defect,"
            " not by assertion"
        )
    if status == "in_service":
        raise ValidationError(
            "a table returns to service through a remedied defect and a"
            " passed inspection"
        )
    with store.write():
        row = get_table(store, ref)
        check_transition("turntable", str(row["status"]), status, STATUSES)
        if _active_lockout(store, int(row["id"]), on) is not None:
            raise ConflictError(
                f"{row['code']} is locked out; release the lockout first"
            )
        if _open_defects(store, int(row["id"])):
            raise ConflictError(
                f"{row['code']} has an open defect; remedy it before" " withdrawing"
            )
        store.execute(
            "UPDATE turntables SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "turntable.status",
            "turntables",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_table(store, int(row["id"])), on)


def _insert_defect(
    store: Store,
    actor: str,
    row: dict[str, Any],
    *,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    inspection_id: int | None = None,
) -> str:
    code = next_code(store, "turntable_defects", "TTDF")
    due = on + timedelta(days=DEFECT_DUE_DAYS[severity])
    defect_id = store.execute(
        "INSERT INTO turntable_defects (code, table_id, inspection_id,"
        " reported_by_id, severity, description, reported_on, due_on,"
        " status, remedied_on, remedied_by_id, remedy_note, cost_cents,"
        " created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', NULL, NULL, '', 0, ?)",
        (
            code,
            row["id"],
            inspection_id,
            reported_by_id,
            severity,
            description,
            on.isoformat(),
            due.isoformat(),
            now_iso(),
        ),
    )
    if severity in BLOCKING_SEVERITIES:
        store.execute(
            "UPDATE turntables SET status = 'out_of_service'"
            " WHERE id = ? AND status = 'in_service'",
            (row["id"],),
        )
    store.audit(
        actor,
        "turntable.defect.report",
        "turntable_defects",
        defect_id,
        {"code": code, "table": row["code"], "severity": severity},
    )
    return code


def record_inspection(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    verdict: str,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    _require_choice(verdict, VERDICTS, "inspection verdict")
    on = on or date.today()
    if verdict == "fail" and not note.strip():
        raise ValidationError("a failed inspection says what failed")
    if verdict == "pass_with_defects" and not note.strip():
        raise ValidationError("passing with defects names the defects in the note")
    with store.write():
        row = get_table(store, ref)
        if row["status"] == "withdrawn":
            raise ConflictError(f"{row['code']} is withdrawn")
        by_id = int(get_person(store, by_ref)["id"])
        code = next_code(store, "turntable_inspections", "TTIN")
        inspection_id = store.execute(
            "INSERT INTO turntable_inspections (code, table_id,"
            " inspected_by_id, on_date, verdict, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                by_id,
                on.isoformat(),
                verdict,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "turntable.inspection",
            "turntable_inspections",
            inspection_id,
            {"code": code, "table": row["code"], "verdict": verdict},
        )
        if verdict == "fail":
            _insert_defect(
                store,
                actor,
                row,
                severity="major",
                description=note.strip()[:300],
                reported_by_id=by_id,
                on=on,
                inspection_id=inspection_id,
            )
        elif row["status"] == "out_of_service" and not any(
            d["severity"] in BLOCKING_SEVERITIES
            for d in _open_defects(store, int(row["id"]))
        ):
            store.execute(
                "UPDATE turntables SET status = 'in_service' WHERE id = ?",
                (row["id"],),
            )
        return _view(store, get_table(store, int(row["id"])), on)


def report_defect(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    severity: str,
    description: str,
    by_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    _require_choice(severity, SEVERITIES, "severity")
    description = require_text(description, what="defect description", max_len=500)
    on = on or date.today()
    with store.write():
        row = get_table(store, ref)
        if row["status"] == "withdrawn":
            raise ConflictError(f"{row['code']} is withdrawn")
        by_id = int(get_person(store, by_ref)["id"])
        _insert_defect(
            store,
            actor,
            row,
            severity=severity,
            description=description,
            reported_by_id=by_id,
            on=on,
        )
        return _view(store, get_table(store, int(row["id"])), on)


def remedy_defect(
    store: Store,
    actor: str | None,
    defect_code: str,
    *,
    by_ref: str | int,
    remedy_note: str,
    cost_cents: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    remedy_note = require_text(remedy_note, what="remedy note", max_len=500)
    cost_cents = require_int_range(
        cost_cents, what="cost_cents", low=0, high=10_000_000
    )
    on = on or date.today()
    with store.write():
        defect = store.one(
            "SELECT * FROM turntable_defects WHERE code = ?",
            (defect_code.strip().upper(),),
        )
        if defect is None:
            raise NotFoundError(f"no such turntable defect: {defect_code!r}")
        if defect["status"] != "open":
            raise ConflictError(f"defect {defect['code']} is already remedied")
        if on.isoformat() < str(defect["reported_on"]):
            raise ValidationError("a defect cannot be remedied before it is reported")
        by_id = int(get_person(store, by_ref)["id"])
        store.execute(
            "UPDATE turntable_defects SET status = 'remedied',"
            " remedied_on = ?, remedied_by_id = ?, remedy_note = ?,"
            " cost_cents = ? WHERE id = ?",
            (on.isoformat(), by_id, remedy_note, cost_cents, defect["id"]),
        )
        store.audit(
            actor,
            "turntable.defect.remedy",
            "turntable_defects",
            int(defect["id"]),
            {"code": defect["code"], "cost_cents": cost_cents},
        )
        return _view(store, get_table(store, int(defect["table_id"])), on)


def lock_out(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    reason: str,
    starts_on: date | None = None,
    ends_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="lockout reason", max_len=300)
    starts_on = starts_on or date.today()
    if ends_on is not None and ends_on < starts_on:
        raise ValidationError("a lockout cannot end before it starts")
    with store.write():
        row = get_table(store, ref)
        if row["status"] == "withdrawn":
            raise ConflictError(f"{row['code']} is withdrawn")
        by_id = int(get_person(store, by_ref)["id"])
        overlap = store.one(
            "SELECT code FROM turntable_lockouts WHERE table_id = ?"
            " AND released_on IS NULL AND starts_on <= ?"
            " AND (ends_on IS NULL OR ends_on >= ?)",
            (
                row["id"],
                (ends_on or date.max).isoformat(),
                starts_on.isoformat(),
            ),
        )
        if overlap:
            raise ConflictError(
                f"{row['code']} is already locked out ({overlap['code']});"
                " lockouts do not overlap"
            )
        code = next_code(store, "turntable_lockouts", "TTLO")
        lockout_id = store.execute(
            "INSERT INTO turntable_lockouts (code, table_id, locked_by_id,"
            " reason, starts_on, ends_on, released_on, released_by_id,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?)",
            (
                code,
                row["id"],
                by_id,
                reason,
                starts_on.isoformat(),
                ends_on.isoformat() if ends_on else None,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "turntable.lockout",
            "turntable_lockouts",
            lockout_id,
            {"code": code, "table": row["code"], "reason": reason},
        )
        return _view(store, get_table(store, int(row["id"])), starts_on)


def release_lockout(
    store: Store,
    actor: str | None,
    lockout_code: str,
    *,
    by_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        lockout = store.one(
            "SELECT * FROM turntable_lockouts WHERE code = ?",
            (lockout_code.strip().upper(),),
        )
        if lockout is None:
            raise NotFoundError(f"no such lockout: {lockout_code!r}")
        if lockout["released_on"] is not None:
            raise ConflictError(
                f"lockout {lockout['code']} was released" f" {lockout['released_on']}"
            )
        if on.isoformat() < str(lockout["starts_on"]):
            raise ValidationError("a lockout cannot be released before it starts")
        by_id = int(get_person(store, by_ref)["id"])
        store.execute(
            "UPDATE turntable_lockouts SET released_on = ?,"
            " released_by_id = ? WHERE id = ?",
            (on.isoformat(), by_id, lockout["id"]),
        )
        store.audit(
            actor,
            "turntable.lockout.release",
            "turntable_lockouts",
            int(lockout["id"]),
            {"code": lockout["code"]},
        )
        return _view(store, get_table(store, int(lockout["table_id"])), on)


def turn_locomotive(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    locomotive_ref: str | int,
    operator_ref: str | int,
    loco_length_mm: int,
    wind_kmh: int | None = None,
    turned_degrees: int = 180,
    from_road: str = "",
    to_road: str = "",
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    loco_length_mm = require_int_range(
        loco_length_mm, what="loco_length_mm", low=2_000, high=40_000
    )
    turned_degrees = require_int_range(
        turned_degrees, what="turned_degrees", low=1, high=360
    )
    if wind_kmh is not None:
        wind_kmh = require_int_range(wind_kmh, what="wind_kmh", low=0, high=200)
    on = on or date.today()
    with store.write():
        row = get_table(store, ref)
        loco = get_locomotive(store, locomotive_ref)
        operator = get_person(store, operator_ref)
        view = _view(store, row, on)
        if not view["fit"]:
            raise ConflictError(
                f"{row['code']} is not fit to turn on: "
                + "; ".join(view["fitness_reasons"])
            )
        if loco["status"] == "withdrawn":
            raise ConflictError(
                f"locomotive {loco['number']} is withdrawn; it is not"
                " turned, it is scrapped or sold"
            )
        deck = int(row["deck_length_mm"])
        if loco_length_mm > deck:
            raise ConflictError(
                f"locomotive {loco['number']} as presented is"
                f" {loco_length_mm}mm and the deck is {deck}mm;"
                " it does not fit -- split the tender or use a longer table"
            )
        weight = int(loco["weight_kg"])
        capacity = int(row["capacity_kg"])
        if weight > capacity:
            raise ConflictError(
                f"locomotive {loco['number']} weighs"
                f" {format_tonnes(weight)} and {row['code']} carries"
                f" {format_tonnes(capacity)}; the centre bearing says no"
            )
        clearance = deck - loco_length_mm
        if clearance < TIGHT_CLEARANCE_MM and not note.strip():
            raise ValidationError(
                f"only {clearance}mm of clearance; the note names who"
                " banked it onto the deck"
            )
        limit = WIND_LIMIT_KMH[str(row["drive"])]
        if limit is not None:
            if wind_kmh is None and row["drive"] == "manual":
                raise ValidationError(
                    "a hand-pushed table records the wind before it turns;"
                    " pass wind_kmh"
                )
            if wind_kmh is not None and wind_kmh > limit:
                raise ConflictError(
                    f"wind {wind_kmh}km/h is over the {limit}km/h limit"
                    f" for a {row['drive']} table; a locomotive side-on"
                    " to that is a sail"
                )
        require_competency(store, operator, "shunter", on)
        code = next_code(store, "turntable_movements", "TTMV")
        movement_id = store.execute(
            "INSERT INTO turntable_movements (code, table_id,"
            " locomotive_id, operator_id, on_date, loco_length_mm,"
            " loco_weight_kg, clearance_mm, turned_degrees, wind_kmh,"
            " from_road, to_road, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                int(loco["id"]),
                int(operator["id"]),
                on.isoformat(),
                loco_length_mm,
                weight,
                clearance,
                turned_degrees,
                wind_kmh,
                from_road.strip()[:60],
                to_road.strip()[:60],
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "turntable.turn",
            "turntable_movements",
            movement_id,
            {
                "code": code,
                "table": row["code"],
                "locomotive": loco["number"],
                "operator": operator["code"],
            },
        )
        result = _view(store, get_table(store, int(row["id"])), on)
        result["movement"] = {
            "code": code,
            "locomotive": loco["number"],
            "operator": operator["code"],
            "on": on.isoformat(),
            "loco_length_mm": loco_length_mm,
            "loco_weight_kg": weight,
            "clearance_mm": clearance,
            "turned_degrees": turned_degrees,
            "wind_kmh": wind_kmh,
            "from_road": from_road.strip()[:60],
            "to_road": to_road.strip()[:60],
        }
        return result


def list_tables(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    station_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        _require_choice(status, tuple(STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if kind is not None:
        _require_choice(kind, KINDS, "kind")
        clauses.append("kind = ?")
        params.append(kind)
    if station_ref is not None:
        clauses.append("station_id = ?")
        params.append(int(get_station(store, station_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM turntables{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_view(store, row, on) for row in rows]


def show_table(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_table(store, ref)
    view = _view(store, row, on)
    view["inspections"] = [
        {
            "code": i["code"],
            "on": i["on_date"],
            "verdict": i["verdict"],
            "note": i["note"],
        }
        for i in store.all(
            "SELECT * FROM turntable_inspections WHERE table_id = ?"
            " ORDER BY on_date, id",
            (row["id"],),
        )
    ]
    view["defects"] = [
        {
            "code": d["code"],
            "severity": d["severity"],
            "description": d["description"],
            "reported_on": d["reported_on"],
            "due_on": d["due_on"],
            "status": d["status"],
            "remedied_on": d["remedied_on"],
            "remedy_note": d["remedy_note"],
            "cost_cents": d["cost_cents"],
        }
        for d in store.all(
            "SELECT * FROM turntable_defects WHERE table_id = ?"
            " ORDER BY reported_on, id",
            (row["id"],),
        )
    ]
    view["lockouts"] = [
        {
            "code": lockout["code"],
            "reason": lockout["reason"],
            "starts_on": lockout["starts_on"],
            "ends_on": lockout["ends_on"],
            "released_on": lockout["released_on"],
        }
        for lockout in store.all(
            "SELECT * FROM turntable_lockouts WHERE table_id = ?"
            " ORDER BY starts_on, id",
            (row["id"],),
        )
    ]
    view["movement_history"] = [
        {
            "code": m["code"],
            "locomotive": m["loco_number"],
            "operator": m["operator_code"],
            "on": m["on_date"],
            "loco_length_mm": m["loco_length_mm"],
            "clearance_mm": m["clearance_mm"],
            "turned_degrees": m["turned_degrees"],
            "wind_kmh": m["wind_kmh"],
            "from_road": m["from_road"],
            "to_road": m["to_road"],
        }
        for m in store.all(
            "SELECT m.*, l.number AS loco_number, p.code AS operator_code"
            " FROM turntable_movements m"
            " JOIN locomotives l ON l.id = m.locomotive_id"
            " JOIN people p ON p.id = m.operator_id"
            " WHERE m.table_id = ? ORDER BY m.on_date, m.id",
            (row["id"],),
        )
    ]
    return view


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    tables = list_tables(store, on=on)
    unfit = [
        {"table": v["code"], "station": v["station"], "reasons": v["fitness_reasons"]}
        for v in tables
        if v["status"] != "withdrawn" and not v["fit"]
    ]
    inspections_due = [
        {
            "table": v["code"],
            "station": v["station"],
            "due_on": v["inspection_due_on"],
        }
        for v in tables
        if v["status"] != "withdrawn"
        and (
            v["inspection_due_on"] is None
            or date.fromisoformat(str(v["inspection_due_on"]))
            <= on + timedelta(days=INSPECTION_DUE_SOON_DAYS)
        )
    ]
    overdue_defects = [
        {"table": v["code"], **defect}
        for v in tables
        for defect in v["open_defects"]
        if defect["overdue"]
    ]
    lockouts = [
        {"table": v["code"], **v["lockout"]} for v in tables if v["lockout"] is not None
    ]
    return {
        "on": on.isoformat(),
        "unfit_tables": unfit,
        "inspections_due": inspections_due,
        "overdue_defects": overdue_defects,
        "active_lockouts": lockouts,
        "count": (
            len(unfit) + len(inspections_due) + len(overdue_defects) + len(lockouts)
        ),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    tables = list_tables(store, on=on)
    by_kind: dict[str, int] = {}
    by_drive: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for view in tables:
        by_kind[view["kind"]] = by_kind.get(view["kind"], 0) + 1
        by_drive[view["drive"]] = by_drive.get(view["drive"], 0) + 1
        by_status[view["status"]] = by_status.get(view["status"], 0) + 1
    defects = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cost"
        " FROM turntable_defects WHERE status = 'remedied'"
    )
    movements = store.one(
        "SELECT COUNT(*) AS n,"
        " COUNT(DISTINCT locomotive_id) AS locos"
        " FROM turntable_movements"
    )
    busiest = store.one(
        "SELECT t.code AS code, COUNT(*) AS n FROM turntable_movements m"
        " JOIN turntables t ON t.id = m.table_id"
        " GROUP BY t.code ORDER BY n DESC, t.code"
    )
    return {
        "on": on.isoformat(),
        "tables": len(tables),
        "by_kind": by_kind,
        "by_drive": by_drive,
        "by_status": by_status,
        "fit": sum(1 for v in tables if v["fit"]),
        "locked_out": sum(1 for v in tables if v["lockout"] is not None),
        "movements": int(movements["n"]) if movements else 0,
        "locomotives_turned": int(movements["locos"]) if movements else 0,
        "busiest_table": busiest["code"] if busiest else None,
        "defects_remedied": int(defects["n"]) if defects else 0,
        "defect_cost_cents": int(defects["cost"]) if defects else 0,
    }
