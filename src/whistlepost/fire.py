"""Fire safety: the equipment, its checks, and the drills that prove it.

Every extinguisher, alarm point, emergency light and hose reel on
the railway stands somewhere named -- a station, a locomotive or a
vehicle -- and the kind has to suit the place: water and foam are
not carried on a locomotive, where the fire they would meet is fuel
and electrics, and a wet-chemical extinguisher belongs in a kitchen,
which on this railway means a catering vehicle or a station cafe,
never a locomotive cab.

Each kind keeps its own clock.  Extinguishers are looked at monthly
and serviced yearly; alarm points are tested weekly in rotation and
serviced half-yearly; emergency lights get a monthly function test
and a yearly duration test.  A check is recorded with its result,
and a failed check raises a defect at once -- a failed service is
major, because the equipment is not merely unchecked but known bad.

An extinguisher that has been discharged, on a fire, in training or
by accident, is not equipment any more until a service check passes
it back into use; the book says so rather than counting it.  Defects
carry a severity with a due date derived from it and close only with
a named remedy.

Drills are held per station at least half-yearly: who was there,
how many got out, and how long it took.  The verdict is derived --
everyone out within six minutes passes, within ten is an advisory,
and anything else, or anyone left inside, fails and owes a written
follow-up.  A station is ready when its equipment is in date, its
defects are closed and its last drill passed in time.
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
from .values import normalize_code, require_int_range, require_text

KINDS = (
    "extinguisher_water",
    "extinguisher_foam",
    "extinguisher_co2",
    "extinguisher_dry_powder",
    "extinguisher_wet_chemical",
    "alarm_point",
    "emergency_light",
    "hose_reel",
    "fire_blanket",
    "sand_bucket",
)
# kind -> (routine check interval days, service interval days)
CHECK_CLOCKS: dict[str, tuple[int, int]] = {
    "extinguisher_water": (30, 365),
    "extinguisher_foam": (30, 365),
    "extinguisher_co2": (30, 365),
    "extinguisher_dry_powder": (30, 365),
    "extinguisher_wet_chemical": (30, 365),
    "alarm_point": (7, 182),
    "emergency_light": (30, 365),
    "hose_reel": (90, 365),
    "fire_blanket": (90, 365),
    "sand_bucket": (90, 365),
}
STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("discharged", "withdrawn"),
    "discharged": ("active", "withdrawn"),
    "withdrawn": (),
}
CHECK_KINDS = ("routine", "service")
DISCHARGE_REASONS = ("fire", "training", "accidental", "fault")
SEVERITIES = ("minor", "major", "critical")
DEFECT_DUE_DAYS = {"minor": 90, "major": 14, "critical": 1}
DRILL_SCENARIOS = (
    "station_building",
    "train_at_platform",
    "loco_shed",
    "cafe_kitchen",
    "workshop",
    "other",
)
DRILL_INTERVAL_DAYS = 182


def get_equipment(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "fire_equipment", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such fire equipment: {ref!r}")
    return row


def _place(store: Store, row: dict[str, Any]) -> str:
    if row["station_id"] is not None:
        return f"station {get_station(store, int(row['station_id']))['code']}"
    if row["locomotive_id"] is not None:
        loco = get_locomotive(store, int(row["locomotive_id"]))
        return f"locomotive {loco['number']}"
    vehicle = get_vehicle(store, int(row["vehicle_id"]))
    return f"vehicle {vehicle['number']}"


def _last_check(store: Store, equipment_id: int, kind: str) -> dict[str, Any] | None:
    return store.one(
        "SELECT c.*, p.code AS checked_by_code FROM fire_checks c"
        " JOIN people p ON p.id = c.checked_by_id"
        " WHERE c.equipment_id = ? AND c.kind = ?"
        " ORDER BY c.on_date DESC, c.id DESC",
        (equipment_id, kind),
    )


def _open_defects(store: Store, equipment_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT d.*, p.code AS reported_by_code FROM fire_defects d"
        " JOIN people p ON p.id = d.reported_by_id"
        " WHERE d.equipment_id = ? AND d.status = 'open'"
        " ORDER BY d.due_on, d.id",
        (equipment_id,),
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


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    routine_days, service_days = CHECK_CLOCKS[str(row["kind"])]
    registered = date.fromisoformat(str(row["registered_on"]))
    routine = _last_check(store, int(row["id"]), "routine")
    service = _last_check(store, int(row["id"]), "service")
    routine_base = (
        date.fromisoformat(str(routine["on_date"])) if routine else registered
    )
    service_base = (
        date.fromisoformat(str(service["on_date"])) if service else registered
    )
    routine_due = routine_base + timedelta(days=routine_days)
    service_due = service_base + timedelta(days=service_days)
    defects = _open_defects(store, int(row["id"]))
    discharges = store.one(
        "SELECT COUNT(*) AS n, MAX(on_date) AS last FROM fire_discharges"
        " WHERE equipment_id = ?",
        (row["id"],),
    )
    reasons: list[str] = []
    if row["status"] != "active":
        reasons.append(f"equipment is {row['status']}")
    if routine is None:
        reasons.append("never had a routine check")
    elif routine_due < on:
        reasons.append(f"routine check fell due {routine_due.isoformat()}")
    if service is None:
        reasons.append("never serviced")
    elif service_due < on:
        reasons.append(f"service fell due {service_due.isoformat()}")
    for defect in defects:
        reasons.append(f"open {defect['severity']} defect {defect['code']}")
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "place": _place(store, row),
        "location_note": row["location_note"],
        "capacity": row["capacity"],
        "status": row["status"],
        "registered_on": row["registered_on"],
        "routine_interval_days": routine_days,
        "service_interval_days": service_days,
        "last_routine_check": (
            {
                "code": routine["code"],
                "on": routine["on_date"],
                "by": routine["checked_by_code"],
                "result": routine["result"],
            }
            if routine
            else None
        ),
        "last_service": (
            {
                "code": service["code"],
                "on": service["on_date"],
                "by": service["checked_by_code"],
                "result": service["result"],
            }
            if service
            else None
        ),
        "routine_due_on": routine_due.isoformat(),
        "service_due_on": service_due.isoformat(),
        "routine_overdue": row["status"] == "active" and routine_due < on,
        "service_overdue": row["status"] == "active" and service_due < on,
        "open_defects": [_defect_view(d, on) for d in defects],
        "discharges": int(discharges["n"]) if discharges else 0,
        "last_discharge_on": discharges["last"] if discharges else None,
        "fit": not reasons,
        "fitness_reasons": reasons,
    }


def add_equipment(
    store: Store,
    actor: str | None,
    *,
    code: str,
    kind: str,
    station_ref: str | int | None = None,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    location_note: str = "",
    capacity: str = "",
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="fire equipment code")
    if kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    places = [station_ref, locomotive_ref, vehicle_ref]
    if sum(1 for p in places if p is not None) != 1:
        raise ValidationError(
            "name exactly one of a station, a locomotive or a vehicle"
        )
    if locomotive_ref is not None and kind in (
        "extinguisher_water",
        "extinguisher_foam",
        "extinguisher_wet_chemical",
    ):
        raise ValidationError(
            f"a {kind} is not carried on a locomotive, where the fire"
            " it would meet is fuel and electrics"
        )
    if kind == "hose_reel" and station_ref is None:
        raise ValidationError("a hose reel is plumbed in at a station")
    location_note = location_note.strip()[:200]
    capacity = capacity.strip()[:40]
    registered_on = registered_on or date.today()
    with store.write():
        station_id = locomotive_id = vehicle_id = None
        if station_ref is not None:
            station_id = int(get_station(store, station_ref)["id"])
        elif locomotive_ref is not None:
            locomotive_id = int(get_locomotive(store, locomotive_ref)["id"])
        else:
            vehicle_id = int(get_vehicle(store, vehicle_ref)["id"])  # type: ignore[arg-type]
        if store.one("SELECT id FROM fire_equipment WHERE code = ?", (code,)):
            raise ConflictError(f"fire equipment {code} already exists")
        equipment_id = store.execute(
            "INSERT INTO fire_equipment (code, kind, station_id,"
            " locomotive_id, vehicle_id, location_note, capacity, status,"
            " registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                kind,
                station_id,
                locomotive_id,
                vehicle_id,
                location_note,
                capacity,
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "fire.equipment.add",
            "fire_equipment",
            equipment_id,
            {"code": code, "kind": kind},
        )
        return _view(store, get_equipment(store, equipment_id), registered_on)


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
    if status == "discharged":
        raise ValidationError("record a discharge instead of setting the status")
    if status == "active":
        raise ValidationError("equipment returns to use through a passed service check")
    with store.write():
        row = get_equipment(store, ref)
        check_transition("fire equipment", str(row["status"]), status, STATUSES)
        defects = _open_defects(store, int(row["id"]))
        if defects:
            raise ConflictError(
                f"{row['code']} has open defect {defects[0]['code']};"
                " remedy it before withdrawing the equipment"
            )
        store.execute(
            "UPDATE fire_equipment SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "fire.equipment.status",
            "fire_equipment",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_equipment(store, int(row["id"])), on)


def _insert_defect(
    store: Store,
    equipment: dict[str, Any],
    *,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    check_id: int | None = None,
) -> str:
    code = next_code(store, "fire_defects", "FDF")
    due = on + timedelta(days=DEFECT_DUE_DAYS[severity])
    store.execute(
        "INSERT INTO fire_defects (code, equipment_id, check_id,"
        " reported_by_id, severity, description, reported_on, due_on,"
        " status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (
            code,
            equipment["id"],
            check_id,
            reported_by_id,
            severity,
            description,
            on.isoformat(),
            due.isoformat(),
            now_iso(),
        ),
    )
    return code


def record_check(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    result: str,
    checked_by_ref: str | int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if kind not in CHECK_KINDS:
        raise ValidationError(f"check kind must be one of {', '.join(CHECK_KINDS)}")
    if result not in ("pass", "fail"):
        raise ValidationError("result must be pass or fail")
    if result == "fail":
        note = require_text(note, what="failure note", max_len=300)
    with store.write():
        row = get_equipment(store, ref)
        if row["status"] == "withdrawn":
            raise ConflictError(f"{row['code']} is withdrawn")
        if row["status"] == "discharged" and kind != "service":
            raise ConflictError(
                f"{row['code']} is discharged; only a service check"
                " can return it to use"
            )
        if on < date.fromisoformat(str(row["registered_on"])):
            raise ValidationError("a check cannot predate registration")
        checker = get_person(store, checked_by_ref)
        if checker["status"] != "active":
            raise ConflictError(f"checker {checker['code']} is not active")
        code = next_code(store, "fire_checks", "FCK")
        check_id = store.execute(
            "INSERT INTO fire_checks (code, equipment_id, kind, result,"
            " checked_by_id, on_date, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                kind,
                result,
                checker["id"],
                on.isoformat(),
                note.strip()[:300],
                now_iso(),
            ),
        )
        defect_code = None
        if result == "fail":
            defect_code = _insert_defect(
                store,
                row,
                severity="major" if kind == "service" else "minor",
                description=f"Failed {kind} check {code}: {note}",
                reported_by_id=int(checker["id"]),
                on=on,
                check_id=check_id,
            )
        elif kind == "service" and row["status"] == "discharged":
            store.execute(
                "UPDATE fire_equipment SET status = 'active' WHERE id = ?",
                (row["id"],),
            )
        store.audit(
            actor,
            "fire.check",
            "fire_equipment",
            int(row["id"]),
            {
                "code": row["code"],
                "check": code,
                "kind": kind,
                "result": result,
                "defect": defect_code,
            },
        )
        view = _view(store, get_equipment(store, int(row["id"])), on)
        view["check"] = {
            "code": code,
            "kind": kind,
            "result": result,
            "defect": defect_code,
            "on": on.isoformat(),
        }
        return view


def record_discharge(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    reported_by_ref: str | int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if reason not in DISCHARGE_REASONS:
        raise ValidationError(f"reason must be one of {', '.join(DISCHARGE_REASONS)}")
    note = require_text(note, what="discharge note", max_len=300)
    with store.write():
        row = get_equipment(store, ref)
        if not str(row["kind"]).startswith("extinguisher_"):
            raise ConflictError(
                f"{row['code']} is a {row['kind']}; it cannot discharge"
            )
        if row["status"] != "active":
            raise ConflictError(f"{row['code']} is {row['status']}")
        reporter = get_person(store, reported_by_ref)
        if reporter["status"] != "active":
            raise ConflictError(f"reporter {reporter['code']} is not active")
        code = next_code(store, "fire_discharges", "FDS")
        store.execute(
            "INSERT INTO fire_discharges (code, equipment_id, reason,"
            " reported_by_id, on_date, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (code, row["id"], reason, reporter["id"], on.isoformat(), note, now_iso()),
        )
        store.execute(
            "UPDATE fire_equipment SET status = 'discharged' WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "fire.discharge",
            "fire_equipment",
            int(row["id"]),
            {"code": row["code"], "discharge": code, "reason": reason},
        )
        view = _view(store, get_equipment(store, int(row["id"])), on)
        view["discharge"] = {"code": code, "reason": reason, "on": on.isoformat()}
        return view


def report_defect(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    severity: str,
    description: str,
    reported_by_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {', '.join(SEVERITIES)}")
    description = require_text(description, what="defect description", max_len=300)
    with store.write():
        row = get_equipment(store, ref)
        if row["status"] == "withdrawn":
            raise ConflictError(f"{row['code']} is withdrawn")
        reporter = get_person(store, reported_by_ref)
        if reporter["status"] != "active":
            raise ConflictError(f"reporter {reporter['code']} is not active")
        code = _insert_defect(
            store,
            row,
            severity=severity,
            description=description,
            reported_by_id=int(reporter["id"]),
            on=on,
        )
        store.audit(
            actor,
            "fire.defect",
            "fire_equipment",
            int(row["id"]),
            {"code": row["code"], "defect": code, "severity": severity},
        )
        view = _view(store, get_equipment(store, int(row["id"])), on)
        view["defect"] = {"code": code, "severity": severity}
        return view


def remedy_defect(
    store: Store,
    actor: str | None,
    defect_ref: str | int,
    *,
    remedied_by_ref: str | int,
    note: str,
    cost_cents: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    note = require_text(note, what="remedy note", max_len=300)
    require_int_range(cost_cents, what="cost", low=0, high=10**12)
    with store.write():
        defect = lookup_code_or_id(
            store,
            "fire_defects",
            "code",
            defect_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if defect is None:
            raise NotFoundError(f"no such fire defect: {defect_ref!r}")
        if defect["status"] != "open":
            raise ConflictError(f"defect {defect['code']} is {defect['status']}")
        if on < date.fromisoformat(str(defect["reported_on"])):
            raise ValidationError("a remedy cannot predate the defect")
        person = get_person(store, remedied_by_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is not active")
        store.execute(
            "UPDATE fire_defects SET status = 'remedied', remedied_on = ?,"
            " remedied_by_id = ?, remedy_note = ?, cost_cents = ?"
            " WHERE id = ?",
            (on.isoformat(), person["id"], note, cost_cents, defect["id"]),
        )
        store.audit(
            actor,
            "fire.defect.remedy",
            "fire_equipment",
            int(defect["equipment_id"]),
            {"defect": defect["code"], "cost_cents": cost_cents},
        )
        view = _view(store, get_equipment(store, int(defect["equipment_id"])), on)
        view["defect"] = {
            "code": defect["code"],
            "status": "remedied",
            "cost_cents": cost_cents,
            "days_open": (on - date.fromisoformat(str(defect["reported_on"]))).days,
        }
        return view


def record_drill(
    store: Store,
    actor: str | None,
    *,
    station_ref: str | int,
    scenario: str,
    led_by_ref: str | int,
    people_present: int,
    people_evacuated: int,
    evacuation_minutes: int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if scenario not in DRILL_SCENARIOS:
        raise ValidationError(f"scenario must be one of {', '.join(DRILL_SCENARIOS)}")
    require_int_range(people_present, what="people present", low=1, high=100_000)
    require_int_range(people_evacuated, what="people evacuated", low=0, high=100_000)
    require_int_range(evacuation_minutes, what="evacuation minutes", low=0, high=1440)
    if people_evacuated > people_present:
        raise ValidationError("more people got out than were there")
    everyone_out = people_evacuated == people_present
    if everyone_out and evacuation_minutes <= 6:
        verdict = "pass"
    elif everyone_out and evacuation_minutes <= 10:
        verdict = "advisory"
    else:
        verdict = "fail"
    if verdict == "fail":
        note = require_text(note, what="follow-up note", max_len=300)
    with store.write():
        station = get_station(store, station_ref)
        lead = get_person(store, led_by_ref)
        if lead["status"] != "active":
            raise ConflictError(f"drill lead {lead['code']} is not active")
        code = next_code(store, "fire_drills", "FDR")
        store.execute(
            "INSERT INTO fire_drills (code, station_id, scenario, led_by_id,"
            " on_date, people_present, people_evacuated, evacuation_minutes,"
            " verdict, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                station["id"],
                scenario,
                lead["id"],
                on.isoformat(),
                people_present,
                people_evacuated,
                evacuation_minutes,
                verdict,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "fire.drill",
            "station",
            int(station["id"]),
            {"drill": code, "scenario": scenario, "verdict": verdict},
        )
        view = station_readiness(store, station["code"], on=on)
        view["drill"] = {
            "code": code,
            "scenario": scenario,
            "verdict": verdict,
            "on": on.isoformat(),
        }
        return view


def list_equipment(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    station_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if kind is not None and kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    sql = "SELECT * FROM fire_equipment WHERE 1 = 1"
    params: list[Any] = []
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if station_ref is not None:
        sql += " AND station_id = ?"
        params.append(get_station(store, station_ref)["id"])
    sql += " ORDER BY code"
    return [_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_equipment(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_equipment(store, ref), on or date.today())


def station_readiness(
    store: Store, station_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Whether a station could deal with a fire today, and prove it."""
    on = on or date.today()
    station = get_station(store, station_ref)
    views = [
        v
        for v in list_equipment(store, station_ref=station["id"], on=on)
        if v["status"] != "withdrawn"
    ]
    drill = store.one(
        "SELECT d.*, p.code AS led_by_code FROM fire_drills d"
        " JOIN people p ON p.id = d.led_by_id"
        " WHERE d.station_id = ? ORDER BY d.on_date DESC, d.id DESC",
        (station["id"],),
    )
    drill_due = (
        date.fromisoformat(str(drill["on_date"])) + timedelta(days=DRILL_INTERVAL_DAYS)
        if drill
        else None
    )
    reasons: list[str] = []
    if not views:
        reasons.append("no fire equipment registered")
    for view in views:
        if not view["fit"]:
            reasons.append(f"{view['code']}: {view['fitness_reasons'][0]}")
    if drill is None:
        reasons.append("never drilled")
    elif drill["verdict"] == "fail":
        reasons.append(f"last drill {drill['code']} failed")
    elif drill_due is not None and drill_due < on:
        reasons.append(f"drill fell due {drill_due.isoformat()}")
    return {
        "station": station["code"],
        "on": on.isoformat(),
        "equipment": [v["code"] for v in views],
        "fit_equipment": sum(1 for v in views if v["fit"]),
        "last_drill": (
            {
                "code": drill["code"],
                "on": drill["on_date"],
                "scenario": drill["scenario"],
                "led_by": drill["led_by_code"],
                "people_present": drill["people_present"],
                "people_evacuated": drill["people_evacuated"],
                "evacuation_minutes": drill["evacuation_minutes"],
                "verdict": drill["verdict"],
            }
            if drill
            else None
        ),
        "drill_due_on": drill_due.isoformat() if drill_due else None,
        "ready": not reasons,
        "readiness_reasons": reasons,
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = [v for v in list_equipment(store, on=on) if v["status"] != "withdrawn"]
    stations = store.all("SELECT code FROM stations ORDER BY milepost_m")
    readiness = [station_readiness(store, s["code"], on=on) for s in stations]
    return {
        "on": on.isoformat(),
        "routine_overdue": [
            {"equipment": v["code"], "due_on": v["routine_due_on"]}
            for v in views
            if v["routine_overdue"]
        ],
        "service_overdue": [
            {"equipment": v["code"], "due_on": v["service_due_on"]}
            for v in views
            if v["service_overdue"]
        ],
        "discharged": [v["code"] for v in views if v["status"] == "discharged"],
        "open_defects": [
            {"equipment": v["code"], **d} for v in views for d in v["open_defects"]
        ],
        "overdue_defects": [
            {"equipment": v["code"], **d}
            for v in views
            for d in v["open_defects"]
            if d["overdue"]
        ],
        "stations_not_ready": [
            {"station": r["station"], "reasons": r["readiness_reasons"]}
            for r in readiness
            if not r["ready"]
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_equipment(store, on=on)
    by_kind: dict[str, int] = {}
    for view in views:
        kind = str(view["kind"])
        by_kind[kind] = by_kind.get(kind, 0) + 1
    discharges = store.all(
        "SELECT reason, COUNT(*) AS n FROM fire_discharges GROUP BY reason"
    )
    drills = store.one(
        "SELECT COUNT(*) AS n,"
        " COALESCE(SUM(verdict = 'pass'), 0) AS passed,"
        " COALESCE(SUM(verdict = 'fail'), 0) AS failed FROM fire_drills"
    )
    remedies = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cost"
        " FROM fire_defects WHERE status = 'remedied'"
    )
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "equipment": len(views),
        "by_kind": by_kind,
        "fit": sum(1 for v in views if v["fit"]),
        "discharged": due["discharged"],
        "open_defects": due["open_defects"],
        "routine_overdue": due["routine_overdue"],
        "service_overdue": due["service_overdue"],
        "discharges_by_reason": {r["reason"]: int(r["n"]) for r in discharges},
        "drills": int(drills["n"]) if drills else 0,
        "drills_passed": int(drills["passed"]) if drills else 0,
        "drills_failed": int(drills["failed"]) if drills else 0,
        "stations_not_ready": due["stations_not_ready"],
        "remedied_defects": int(remedies["n"]) if remedies else 0,
        "remedy_cost_cents": int(remedies["cost"]) if remedies else 0,
    }
