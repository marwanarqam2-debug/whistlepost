"""Lifting equipment: cranes, accessories, examinations and lifts.

Every mobile crane, gantry, jib crane, chain block, sling and
shackle is registered at its home station with its marked safe
working load; a crane also carries the radius that load is rated
at and its furthest working radius, and the derated load falls in
proportion to radius beyond the rated point.  Fitness is derived:
accessories (slings, shackles) owe a thorough examination every
six months, other equipment every twelve; an item is fit when in
service, last examination passed and in date, with no open major
or critical defect (a minor defect is chased, not grounding).
Grounding defects and failed examinations take it out of service,
and remedy alone does not restore it -- a passed examination must
prove the repair.

A lift is planned against a named appointed person and a different
named operator, inside the derated load at the planned radius,
with equipment fit on the planned day.  A written lift plan is
required over five tonnes, for any tandem lift on two cranes at
one station (each carrying its half), and past ninety percent of
the derated load.  Completion re-checks fitness on the day;
aborting or cancelling always goes through with a reason.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .membership import add_months
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import normalize_code, require_int_range, require_text

KINDS = (
    "mobile_crane",
    "gantry",
    "jib_crane",
    "chain_block",
    "sling",
    "shackle",
)
CRANE_KINDS = ("mobile_crane", "jib_crane")
ACCESSORY_KINDS = ("sling", "shackle")
EXAM_MONTHS = {kind: (6 if kind in ACCESSORY_KINDS else 12) for kind in KINDS}
STATUSES: dict[str, tuple[str, ...]] = {
    "in_service": ("faulty", "withdrawn"),
    "faulty": ("in_service", "withdrawn"),
    "withdrawn": (),
}
SEVERITIES = ("minor", "major", "critical")
DEFECT_DUE_DAYS = {"minor": 30, "major": 7, "critical": 1}
GROUNDING_SEVERITIES = ("major", "critical")
LIFT_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "aborted", "cancelled"),
    "completed": (),
    "aborted": (),
    "cancelled": (),
}
PLAN_LOAD_THRESHOLD_KG = 5000
PLAN_UTILISATION_PERCENT = 90
DUE_SOON_DAYS = 30


def _require_choice(value: str, choices: tuple[str, ...], what: str) -> str:
    if value not in choices:
        raise ValidationError(f"{what} must be one of {', '.join(choices)}")
    return value


def get_equipment(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "lifting_equipment", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such lifting equipment: {ref!r}")
    return row


def derated_swl_kg(row: dict[str, Any], radius_m: int | None) -> int:
    """Safe working load at ``radius_m`` from the simple load chart.

    A crane's marked SWL holds at its rated radius and falls in
    proportion beyond it; closer in than the rated radius never
    raises the limit above the marked SWL.  Fixed equipment -- a
    gantry, a chain block, an accessory -- has no radius and works
    to its marked SWL or not at all.
    """
    swl = int(row["swl_kg"])
    if row["kind"] not in CRANE_KINDS:
        if radius_m is not None:
            raise ValidationError(
                f"a {row['kind']} has no working radius; drop --radius-m"
            )
        return swl
    if radius_m is None:
        raise ValidationError(
            f"a {row['kind']} lift is planned at a radius; give --radius-m"
        )
    radius_m = require_int_range(radius_m, what="radius_m", low=1, high=100)
    max_radius = int(row["max_radius_m"])
    if radius_m > max_radius:
        raise ValidationError(
            f"{row['code']} works to {max_radius}m at most;"
            f" {radius_m}m is beyond the chart"
        )
    rated = int(row["rated_radius_m"])
    if radius_m <= rated:
        return swl
    return swl * rated // radius_m


def _last_exam(store: Store, equipment_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT e.*, p.code AS examined_by_code FROM lifting_exams e"
        " JOIN people p ON p.id = e.examined_by_id"
        " WHERE e.equipment_id = ? ORDER BY e.on_date DESC, e.id DESC",
        (equipment_id,),
    )


def _open_defects(store: Store, equipment_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT d.*, p.code AS reported_by_code FROM lifting_defects d"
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


def _exam_due(row: dict[str, Any], exam: dict[str, Any] | None) -> date | None:
    if exam is None:
        return None
    months = EXAM_MONTHS[str(row["kind"])]
    return add_months(date.fromisoformat(str(exam["on_date"])), months) - timedelta(
        days=1
    )


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    station = get_station(store, int(row["station_id"]))["code"]
    exam = _last_exam(store, int(row["id"]))
    defects = _open_defects(store, int(row["id"]))
    exam_due = _exam_due(row, exam)
    reasons: list[str] = []
    if row["status"] != "in_service":
        reasons.append(f"equipment is {row['status']}")
    if exam is None:
        reasons.append("never thoroughly examined")
    elif exam["result"] != "pass":
        reasons.append(f"last thorough examination failed on {exam['on_date']}")
    elif exam_due is not None and exam_due < on:
        reasons.append(f"thorough examination fell due {exam_due.isoformat()}")
    for defect in defects:
        if defect["severity"] in GROUNDING_SEVERITIES:
            reasons.append(f"open {defect['severity']} defect {defect['code']}")
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "station": station,
        "swl_kg": row["swl_kg"],
        "rated_radius_m": row["rated_radius_m"],
        "max_radius_m": row["max_radius_m"],
        "exam_interval_months": EXAM_MONTHS[str(row["kind"])],
        "serial": row["serial"],
        "status": row["status"],
        "registered_on": row["registered_on"],
        "last_exam": (
            {
                "code": exam["code"],
                "on": exam["on_date"],
                "by": exam["examined_by_code"],
                "result": exam["result"],
                "note": exam["note"],
            }
            if exam
            else None
        ),
        "exam_due_on": exam_due.isoformat() if exam_due else None,
        "open_defects": [_defect_view(d, on) for d in defects],
        "fit": not reasons,
        "fitness_reasons": reasons,
    }


def add_equipment(
    store: Store,
    actor: str | None,
    *,
    code: str,
    kind: str,
    station_ref: str | int,
    swl_kg: int,
    rated_radius_m: int | None = None,
    max_radius_m: int | None = None,
    serial: str = "",
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="lifting equipment code")
    _require_choice(kind, KINDS, "kind")
    swl_kg = require_int_range(swl_kg, what="swl_kg", low=10, high=200_000)
    if kind in CRANE_KINDS:
        if rated_radius_m is None or max_radius_m is None:
            raise ValidationError(
                f"a {kind} is registered with its load chart:"
                " --rated-radius-m and --max-radius-m"
            )
        rated_radius_m = require_int_range(
            rated_radius_m, what="rated_radius_m", low=1, high=100
        )
        max_radius_m = require_int_range(
            max_radius_m, what="max_radius_m", low=1, high=100
        )
        if max_radius_m < rated_radius_m:
            raise ValidationError("max radius cannot be inside the rated radius")
    elif rated_radius_m is not None or max_radius_m is not None:
        raise ValidationError(f"a {kind} has no working radius to register")
    registered_on = registered_on or date.today()
    with store.write():
        station_id = int(get_station(store, station_ref)["id"])
        if store.one("SELECT id FROM lifting_equipment WHERE code = ?", (code,)):
            raise ConflictError(f"lifting equipment {code} already exists")
        equipment_id = store.execute(
            "INSERT INTO lifting_equipment (code, kind, station_id, swl_kg,"
            " rated_radius_m, max_radius_m, serial, status, registered_on,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'in_service', ?, ?)",
            (
                code,
                kind,
                station_id,
                swl_kg,
                rated_radius_m,
                max_radius_m,
                serial.strip()[:60],
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "lifting.equipment.add",
            "lifting_equipment",
            equipment_id,
            {"code": code, "kind": kind, "swl_kg": swl_kg},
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
    if status == "faulty":
        raise ValidationError("report a defect instead of setting the status")
    if status == "in_service":
        raise ValidationError(
            "equipment returns to service through a remedied defect"
            " and a passed thorough examination"
        )
    with store.write():
        row = get_equipment(store, ref)
        check_transition("lifting equipment", str(row["status"]), status, STATUSES)
        if _open_defects(store, int(row["id"])):
            raise ConflictError(
                f"{row['code']} has an open defect; remedy it before withdrawing"
            )
        planned = store.one(
            "SELECT code FROM lifting_lifts WHERE status = 'planned'"
            " AND (equipment_id = ? OR second_equipment_id = ?)"
            " ORDER BY planned_on, id",
            (row["id"], row["id"]),
        )
        if planned is not None:
            raise ConflictError(
                f"{row['code']} is booked for planned lift {planned['code']};"
                " cancel the lift first"
            )
        store.execute(
            "UPDATE lifting_equipment SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "lifting.equipment.status",
            "lifting_equipment",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_equipment(store, int(row["id"])), on)


def _insert_defect(
    store: Store,
    actor: str,
    row: dict[str, Any],
    *,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    exam_id: int | None = None,
) -> str:
    code = next_code(store, "lifting_defects", "LDFT")
    due = on + timedelta(days=DEFECT_DUE_DAYS[severity])
    defect_id = store.execute(
        "INSERT INTO lifting_defects (code, equipment_id, exam_id,"
        " reported_by_id, severity, description, reported_on, due_on,"
        " status, remedied_on, remedied_by_id, remedy_note, cost_cents,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', NULL, NULL,"
        " '', 0, ?)",
        (
            code,
            row["id"],
            exam_id,
            reported_by_id,
            severity,
            description,
            on.isoformat(),
            due.isoformat(),
            now_iso(),
        ),
    )
    if severity in GROUNDING_SEVERITIES:
        store.execute(
            "UPDATE lifting_equipment SET status = 'faulty' WHERE id = ?",
            (row["id"],),
        )
    store.audit(
        actor,
        "lifting.defect.report",
        "lifting_defects",
        defect_id,
        {"code": code, "equipment": row["code"], "severity": severity},
    )
    return code


def record_exam(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    result: str,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    _require_choice(result, ("pass", "fail"), "examination result")
    on = on or date.today()
    if result == "fail" and not note.strip():
        raise ValidationError("a failed thorough examination says what failed")
    with store.write():
        row = get_equipment(store, ref)
        if row["status"] == "withdrawn":
            raise ConflictError(f"{row['code']} is withdrawn")
        by_id = int(get_person(store, by_ref)["id"])
        code = next_code(store, "lifting_exams", "LEXM")
        exam_id = store.execute(
            "INSERT INTO lifting_exams (code, equipment_id, examined_by_id,"
            " on_date, result, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                by_id,
                on.isoformat(),
                result,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "lifting.exam",
            "lifting_exams",
            exam_id,
            {"code": code, "equipment": row["code"], "result": result},
        )
        if result == "fail":
            _insert_defect(
                store,
                actor,
                row,
                severity="major",
                description=note.strip()[:300],
                reported_by_id=by_id,
                on=on,
                exam_id=exam_id,
            )
        elif row["status"] == "faulty" and not any(
            d["severity"] in GROUNDING_SEVERITIES
            for d in _open_defects(store, int(row["id"]))
        ):
            # Repaired and now proved: back into service.
            store.execute(
                "UPDATE lifting_equipment SET status = 'in_service'" " WHERE id = ?",
                (row["id"],),
            )
        return _view(store, get_equipment(store, int(row["id"])), on)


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
        row = get_equipment(store, ref)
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
        return _view(store, get_equipment(store, int(row["id"])), on)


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
            "SELECT * FROM lifting_defects WHERE code = ?",
            (defect_code.strip().upper(),),
        )
        if defect is None:
            raise NotFoundError(f"no such lifting defect: {defect_code!r}")
        if defect["status"] != "open":
            raise ConflictError(f"defect {defect['code']} is already remedied")
        if on.isoformat() < str(defect["reported_on"]):
            raise ValidationError("a defect cannot be remedied before it is reported")
        by_id = int(get_person(store, by_ref)["id"])
        store.execute(
            "UPDATE lifting_defects SET status = 'remedied', remedied_on = ?,"
            " remedied_by_id = ?, remedy_note = ?, cost_cents = ? WHERE id = ?",
            (on.isoformat(), by_id, remedy_note, cost_cents, defect["id"]),
        )
        store.audit(
            actor,
            "lifting.defect.remedy",
            "lifting_defects",
            int(defect["id"]),
            {"code": defect["code"], "cost_cents": cost_cents},
        )
        # Grounding defects keep the equipment faulty until an
        # examination proves the repair.
        return _view(store, get_equipment(store, int(defect["equipment_id"])), on)


def _lift_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    equipment = get_equipment(store, int(row["equipment_id"]))
    second = (
        get_equipment(store, int(row["second_equipment_id"]))
        if row["second_equipment_id"] is not None
        else None
    )
    appointed = get_person(store, int(row["appointed_person_id"]))["code"]
    operator = get_person(store, int(row["operator_id"]))["code"]
    derated = int(row["derated_swl_kg"])
    load = int(row["load_kg"])
    share = (load + 1) // 2 if second is not None else load
    return {
        "id": row["id"],
        "code": row["code"],
        "equipment": equipment["code"],
        "second_equipment": second["code"] if second else None,
        "tandem": second is not None,
        "station": get_station(store, int(equipment["station_id"]))["code"],
        "load_description": row["load_description"],
        "load_kg": load,
        "radius_m": row["radius_m"],
        "derated_swl_kg": derated,
        "second_derated_swl_kg": row["second_derated_swl_kg"],
        "utilisation_percent": round(100 * share / derated, 1) if derated else None,
        "plan_ref": row["plan_ref"],
        "plan_required": _plan_required(load, second is not None, share, derated),
        "appointed_person": appointed,
        "operator": operator,
        "planned_on": row["planned_on"],
        "status": row["status"],
        "outcome_on": row["outcome_on"],
        "outcome_reason": row["outcome_reason"],
    }


def _plan_required(load_kg: int, tandem: bool, share_kg: int, derated_kg: int) -> bool:
    if load_kg > PLAN_LOAD_THRESHOLD_KG or tandem:
        return True
    return share_kg * 100 > PLAN_UTILISATION_PERCENT * derated_kg


def _require_fit(store: Store, row: dict[str, Any], on: date) -> None:
    view = _view(store, row, on)
    if not view["fit"]:
        raise ConflictError(
            f"{row['code']} is not fit to lift on {on.isoformat()}: "
            + "; ".join(view["fitness_reasons"])
        )


def plan_lift(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    load_description: str,
    load_kg: int,
    appointed_ref: str | int,
    operator_ref: str | int,
    planned_on: date | None = None,
    radius_m: int | None = None,
    plan_ref: str = "",
    tandem_ref: str | int | None = None,
    second_radius_m: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    load_description = require_text(
        load_description, what="load description", max_len=300
    )
    load_kg = require_int_range(load_kg, what="load_kg", low=1, high=200_000)
    planned_on = planned_on or date.today()
    plan_ref = plan_ref.strip()[:80]
    with store.write():
        row = get_equipment(store, ref)
        appointed = get_person(store, appointed_ref)
        operator = get_person(store, operator_ref)
        if int(appointed["id"]) == int(operator["id"]):
            raise ValidationError(
                "the appointed person who owns the plan is never"
                " the operator who works the lift"
            )
        _require_fit(store, row, planned_on)
        derated = derated_swl_kg(row, radius_m)
        second: dict[str, Any] | None = None
        second_derated: int | None = None
        if tandem_ref is not None:
            if row["kind"] not in CRANE_KINDS:
                raise ValidationError("a tandem lift is worked by two cranes")
            second = get_equipment(store, tandem_ref)
            if int(second["id"]) == int(row["id"]):
                raise ValidationError("a tandem lift needs a second crane")
            if second["kind"] not in CRANE_KINDS:
                raise ValidationError("a tandem lift is worked by two cranes")
            if int(second["station_id"]) != int(row["station_id"]):
                raise ValidationError(
                    "both tandem cranes stand at the same station;"
                    f" {second['code']} is elsewhere"
                )
            _require_fit(store, second, planned_on)
            second_derated = derated_swl_kg(
                second, second_radius_m if second_radius_m is not None else radius_m
            )
            share = (load_kg + 1) // 2
            for crane, limit in ((row, derated), (second, second_derated)):
                if share > limit:
                    raise ConflictError(
                        f"each tandem crane carries {share}kg;"
                        f" {crane['code']} is good for {limit}kg"
                        " at that radius"
                    )
        elif load_kg > derated:
            raise ConflictError(
                f"{load_kg}kg is beyond the {derated}kg derated safe"
                f" working load of {row['code']}"
                + (f" at {radius_m}m" if radius_m is not None else "")
            )
        share = (load_kg + 1) // 2 if second is not None else load_kg
        if _plan_required(load_kg, second is not None, share, derated) and not plan_ref:
            raise ValidationError(
                "this lift needs a written lift plan (--plan-ref):"
                " over 5000kg, tandem, or past 90% of the derated"
                " safe working load"
            )
        booked: tuple[dict[str, Any] | None, ...] = (row, second)
        for crane_row in booked:
            if crane_row is None:
                continue
            clash = store.one(
                "SELECT code FROM lifting_lifts WHERE status = 'planned'"
                " AND planned_on = ? AND (equipment_id = ?"
                " OR second_equipment_id = ?)",
                (planned_on.isoformat(), crane_row["id"], crane_row["id"]),
            )
            if clash is not None:
                raise ConflictError(
                    f"{crane_row['code']} is already booked for lift"
                    f" {clash['code']} on {planned_on.isoformat()}"
                )
        code = next_code(store, "lifting_lifts", "LLFT")
        lift_id = store.execute(
            "INSERT INTO lifting_lifts (code, equipment_id,"
            " second_equipment_id, load_description, load_kg, radius_m,"
            " derated_swl_kg, second_derated_swl_kg, plan_ref,"
            " appointed_person_id, operator_id, planned_on, status,"
            " outcome_on, outcome_reason, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned',"
            " NULL, '', ?)",
            (
                code,
                row["id"],
                int(second["id"]) if second else None,
                load_description,
                load_kg,
                radius_m,
                derated,
                second_derated,
                plan_ref,
                int(appointed["id"]),
                int(operator["id"]),
                planned_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "lifting.lift.plan",
            "lifting_lifts",
            lift_id,
            {"code": code, "equipment": row["code"], "load_kg": load_kg},
        )
        return _lift_view(store, _get_lift_row(store, lift_id))


def _get_lift_row(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "lifting_lifts", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such lift: {ref!r}")
    return row


def show_lift(store: Store, ref: str | int) -> dict[str, Any]:
    return _lift_view(store, _get_lift_row(store, ref))


def finish_lift(
    store: Store,
    actor: str | None,
    ref: str | int,
    outcome: str,
    *,
    on: date | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Complete, abort or cancel a planned lift.

    Completion re-checks fitness on the day; aborting and cancelling
    always go through with a reason, whatever the equipment's state.
    """
    actor = require_actor(actor)
    _require_choice(outcome, ("completed", "aborted", "cancelled"), "lift outcome")
    on = on or date.today()
    reason = reason.strip()[:300]
    if outcome in ("aborted", "cancelled") and not reason:
        raise ValidationError(f"a lift {outcome} says why")
    with store.write():
        row = _get_lift_row(store, ref)
        check_transition("lift", str(row["status"]), outcome, LIFT_STATUSES)
        if on.isoformat() < str(row["planned_on"]):
            raise ValidationError("a lift cannot finish before its planned day")
        if outcome == "completed":
            _require_fit(store, get_equipment(store, int(row["equipment_id"])), on)
            if row["second_equipment_id"] is not None:
                _require_fit(
                    store, get_equipment(store, int(row["second_equipment_id"])), on
                )
        store.execute(
            "UPDATE lifting_lifts SET status = ?, outcome_on = ?,"
            " outcome_reason = ? WHERE id = ?",
            (outcome, on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            f"lifting.lift.{outcome}",
            "lifting_lifts",
            int(row["id"]),
            {"code": row["code"], "load_kg": row["load_kg"]},
        )
        return _lift_view(store, _get_lift_row(store, int(row["id"])))


def list_equipment(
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
        f"SELECT * FROM lifting_equipment{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_view(store, row, on) for row in rows]


def show_equipment(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_equipment(store, ref)
    view = _view(store, row, on)
    view["exams"] = [
        {
            "code": e["code"],
            "on": e["on_date"],
            "by": e["examined_by_code"],
            "result": e["result"],
            "note": e["note"],
        }
        for e in store.all(
            "SELECT e.*, p.code AS examined_by_code FROM lifting_exams e"
            " JOIN people p ON p.id = e.examined_by_id"
            " WHERE e.equipment_id = ? ORDER BY e.on_date, e.id",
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
            "SELECT * FROM lifting_defects WHERE equipment_id = ?"
            " ORDER BY reported_on, id",
            (row["id"],),
        )
    ]
    view["lifts"] = [
        _lift_view(store, lift)
        for lift in store.all(
            "SELECT * FROM lifting_lifts WHERE equipment_id = ?"
            " OR second_equipment_id = ? ORDER BY planned_on, id",
            (row["id"], row["id"]),
        )
    ]
    return view


def list_lifts(
    store: Store,
    *,
    status: str | None = None,
    equipment_ref: str | int | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        _require_choice(status, tuple(LIFT_STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if equipment_ref is not None:
        equipment_id = int(get_equipment(store, equipment_ref)["id"])
        clauses.append("(equipment_id = ? OR second_equipment_id = ?)")
        params.extend([equipment_id, equipment_id])
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM lifting_lifts{where} ORDER BY planned_on, id",  # noqa: S608
        tuple(params),
    )
    return [_lift_view(store, row) for row in rows]


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    equipment = list_equipment(store, on=on)
    live = [v for v in equipment if v["status"] != "withdrawn"]
    unfit = [
        {"equipment": v["code"], "kind": v["kind"], "reasons": v["fitness_reasons"]}
        for v in live
        if not v["fit"]
    ]
    exams_overdue = [
        {"equipment": v["code"], "kind": v["kind"], "exam_due_on": v["exam_due_on"]}
        for v in live
        if v["exam_due_on"] is not None and str(v["exam_due_on"]) < on.isoformat()
    ]
    horizon = (on + timedelta(days=DUE_SOON_DAYS)).isoformat()
    exams_due_soon = [
        {"equipment": v["code"], "kind": v["kind"], "exam_due_on": v["exam_due_on"]}
        for v in live
        if v["exam_due_on"] is not None
        and on.isoformat() <= str(v["exam_due_on"]) <= horizon
    ]
    overdue_defects = [
        {"equipment": v["code"], **defect}
        for v in equipment
        for defect in v["open_defects"]
        if defect["overdue"]
    ]
    stale_planned = [
        lift
        for lift in list_lifts(store, status="planned")
        if str(lift["planned_on"]) < on.isoformat()
    ]
    return {
        "on": on.isoformat(),
        "unfit_equipment": unfit,
        "exams_overdue": exams_overdue,
        "exams_due_soon": exams_due_soon,
        "overdue_defects": overdue_defects,
        "stale_planned_lifts": stale_planned,
        "count": (
            len(unfit)
            + len(exams_overdue)
            + len(exams_due_soon)
            + len(overdue_defects)
            + len(stale_planned)
        ),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    equipment = list_equipment(store, on=on)
    by_kind: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for view in equipment:
        by_kind[view["kind"]] = by_kind.get(view["kind"], 0) + 1
        by_status[view["status"]] = by_status.get(view["status"], 0) + 1
    lifts = store.one(
        "SELECT COUNT(*) AS n,"
        " SUM(status = 'planned') AS planned,"
        " SUM(status = 'completed') AS completed,"
        " SUM(status = 'aborted') AS aborted,"
        " SUM(status = 'cancelled') AS cancelled,"
        " COALESCE(SUM(CASE WHEN status = 'completed'"
        " THEN load_kg ELSE 0 END), 0) AS kg_lifted"
        " FROM lifting_lifts"
    )
    defects = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cost"
        " FROM lifting_defects WHERE status = 'remedied'"
    )
    exams = store.one("SELECT COUNT(*) AS n FROM lifting_exams")
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "equipment": len(equipment),
        "by_kind": by_kind,
        "by_status": by_status,
        "fit": sum(1 for v in equipment if v["fit"]),
        "exams": int(exams["n"]) if exams else 0,
        "lifts": int(lifts["n"]) if lifts else 0,
        "lifts_planned": int(lifts["planned"] or 0) if lifts else 0,
        "lifts_completed": int(lifts["completed"] or 0) if lifts else 0,
        "lifts_aborted": int(lifts["aborted"] or 0) if lifts else 0,
        "lifts_cancelled": int(lifts["cancelled"] or 0) if lifts else 0,
        "kg_lifted": int(lifts["kg_lifted"]) if lifts else 0,
        "defects_remedied": int(defects["n"]) if defects else 0,
        "defect_cost_cents": int(defects["cost"]) if defects else 0,
        "exams_overdue": [e["equipment"] for e in due["exams_overdue"]],
        "unfit_equipment": [e["equipment"] for e in due["unfit_equipment"]],
    }
