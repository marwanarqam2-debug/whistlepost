"""Earthworks: embankments, cuttings and rock faces beside the line.

Structures are built things with exams; a slope is ground that can
move.  Each slope stands on one section between two mileposts on one
side, and two slopes may not claim the same ground on the same side.
Height, angle and material are recorded once because they set the
inspection clock: a tall slope, a steep one, or one whose drainage
is poor is looked at twice a year, the rest yearly, and a principal
inspection -- the close, measured kind -- is a structures examiner's
work.

An inspection measures rather than opines: movement in millimetres
since the last visit, cracking, waterlogging and burrowing animals.
The verdict is derived from those measures, worst measure wins, and
a failing inspection raises a defect at once so the finding cannot
sit in a notebook.  Defects reported between inspections carry a
severity and a due date derived from it; the worst open defect
derives the restriction on the section -- critical closes it, major
caps speed -- in the same way structures already do, and the
section view takes the tighter of the two books.

Remedial works are planned against a defect by a named lead or a
contractor, never both, and completing the work closes the defect
it was planned for with the cost recorded.  A slope whose last work
finished after its last inspection owes a re-inspection: ground
that has been dug is ground that must be looked at again.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person, require_competency
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import normalize_code, require_int_range, require_text

KINDS = ("embankment", "cutting", "rock_face")
SIDES = ("up", "down")
MATERIALS = ("clay", "sand", "chalk", "rock", "ash", "mixed")
DRAINAGE_STATES = ("good", "poor", "none")
STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("monitored", "closed"),
    "monitored": ("active", "closed"),
    "closed": (),
}
INSPECTION_KINDS = ("routine", "principal", "post_storm")
DEFECT_KINDS = (
    "slip",
    "crack",
    "erosion",
    "washout",
    "burrow",
    "tree_throw",
    "rockfall",
    "other",
)
SEVERITIES = ("minor", "major", "critical")
# Days allowed to remedy a defect, by severity.
DEFECT_DUE_DAYS = {"minor": 180, "major": 30, "critical": 2}
# Speed cap in km/h while a defect of this severity stands open;
# None means the section is closed to traffic.
SEVERITY_SPEED_CAP: dict[str, int | None] = {
    "minor": 25,
    "major": 15,
    "critical": None,
}
WORK_KINDS = (
    "regrade",
    "drainage",
    "soil_nails",
    "rock_bolts",
    "netting",
    "burrow_fill",
    "revegetation",
    "other",
)
# Which remedial works make sense on which slopes; "other" fits all.
_WORK_FITS = {
    "rock_bolts": ("rock_face", "cutting"),
    "netting": ("rock_face", "cutting"),
    "soil_nails": ("embankment", "cutting"),
}


def get_slope(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "slopes", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such slope: {ref!r}")
    return row


def inspection_interval_days(row: dict[str, Any]) -> int:
    """Tall, steep or badly drained ground is looked at twice a year."""
    if (
        int(row["height_cm"]) >= 1000
        or int(row["angle_deg"]) >= 40
        or row["drainage"] != "good"
        or row["status"] == "monitored"
    ):
        return 182
    return 365


def _last_inspection(store: Store, slope_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT i.*, p.code AS inspector_code FROM slope_inspections i"
        " JOIN people p ON p.id = i.inspector_id"
        " WHERE i.slope_id = ? ORDER BY i.on_date DESC, i.id DESC",
        (slope_id,),
    )


def _open_defects(store: Store, slope_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT d.*, p.code AS reported_by_code FROM slope_defects d"
        " JOIN people p ON p.id = d.reported_by_id"
        " WHERE d.slope_id = ? AND d.status = 'open'"
        " ORDER BY d.due_on, d.id",
        (slope_id,),
    )


def _verdict(movement_mm: int, cracking: bool, waterlogged: bool, burrows: int) -> str:
    if movement_mm >= 50 or (cracking and movement_mm >= 20):
        return "fail"
    if movement_mm >= 10 or cracking or waterlogged or burrows >= 5:
        return "advisory"
    return "pass"


def _defect_view(row: dict[str, Any], on: date) -> dict[str, Any]:
    return {
        "code": row["code"],
        "kind": row["kind"],
        "severity": row["severity"],
        "description": row["description"],
        "reported_on": row["reported_on"],
        "reported_by": row["reported_by_code"],
        "due_on": row["due_on"],
        "overdue": str(row["due_on"]) < on.isoformat(),
        "speed_cap_kmh": SEVERITY_SPEED_CAP[str(row["severity"])],
        "closes_section": row["severity"] == "critical",
    }


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    section = get_section(store, int(row["section_id"]))
    inspection = _last_inspection(store, int(row["id"]))
    interval = inspection_interval_days(row)
    base = (
        date.fromisoformat(str(inspection["on_date"]))
        if inspection
        else date.fromisoformat(str(row["registered_on"]))
    )
    due_on = base + timedelta(days=interval)
    defects = _open_defects(store, int(row["id"]))
    worst = None
    for severity in ("critical", "major", "minor"):
        if any(d["severity"] == severity for d in defects):
            worst = severity
            break
    last_work = store.one(
        "SELECT MAX(completed_on) AS done FROM slope_works"
        " WHERE slope_id = ? AND status = 'completed'",
        (row["id"],),
    )
    owes_reinspection = bool(
        last_work
        and last_work["done"]
        and (inspection is None or str(last_work["done"]) > str(inspection["on_date"]))
    )
    reasons: list[str] = []
    if row["status"] == "closed":
        reasons.append("slope is closed")
    if inspection is None:
        reasons.append("never inspected")
    elif inspection["verdict"] == "fail":
        reasons.append(f"last inspection {inspection['code']} failed")
    elif due_on < on:
        reasons.append(f"inspection fell due {due_on.isoformat()}")
    if owes_reinspection:
        reasons.append("remedial work finished since the last inspection")
    if worst is not None:
        reasons.append(f"open {worst} defect {defects[0]['code']}")
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "section": section["code"],
        "from_m": row["from_m"],
        "to_m": row["to_m"],
        "length_m": int(row["to_m"]) - int(row["from_m"]),
        "side": row["side"],
        "height_cm": row["height_cm"],
        "angle_deg": row["angle_deg"],
        "material": row["material"],
        "drainage": row["drainage"],
        "status": row["status"],
        "registered_on": row["registered_on"],
        "inspection_interval_days": interval,
        "last_inspection": (
            {
                "code": inspection["code"],
                "kind": inspection["kind"],
                "on": inspection["on_date"],
                "inspector": inspection["inspector_code"],
                "movement_mm": inspection["movement_mm"],
                "verdict": inspection["verdict"],
            }
            if inspection
            else None
        ),
        "inspection_due_on": due_on.isoformat(),
        "inspection_overdue": row["status"] != "closed" and due_on < on,
        "owes_reinspection": owes_reinspection,
        "open_defects": [_defect_view(d, on) for d in defects],
        "worst_open_severity": worst,
        "speed_cap_kmh": SEVERITY_SPEED_CAP[worst] if worst else None,
        "closes_section": worst == "critical",
        "sound": not reasons,
        "soundness_reasons": reasons,
    }


def add_slope(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    kind: str,
    section_ref: str | int,
    from_m: int,
    to_m: int,
    side: str,
    height_cm: int,
    angle_deg: int,
    material: str,
    drainage: str = "good",
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="slope code")
    name = require_text(name, what="slope name", max_len=120)
    if kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    if side not in SIDES:
        raise ValidationError(f"side must be one of {', '.join(SIDES)}")
    if material not in MATERIALS:
        raise ValidationError(f"material must be one of {', '.join(MATERIALS)}")
    if drainage not in DRAINAGE_STATES:
        raise ValidationError(f"drainage must be one of {', '.join(DRAINAGE_STATES)}")
    require_int_range(from_m, what="from milepost", low=0, high=10_000_000)
    require_int_range(to_m, what="to milepost", low=0, high=10_000_000)
    if to_m <= from_m:
        raise ValidationError("a slope runs from a lower to a higher milepost")
    require_int_range(height_cm, what="height", low=50, high=10_000)
    require_int_range(angle_deg, what="angle", low=5, high=90)
    if kind == "rock_face" and angle_deg < 45:
        raise ValidationError("a rock face stands at 45 degrees or steeper")
    if kind == "embankment" and angle_deg > 45:
        raise ValidationError("an embankment steeper than 45 degrees is a wall")
    if kind == "rock_face" and material != "rock":
        raise ValidationError("a rock face is made of rock")
    registered_on = registered_on or date.today()
    with store.write():
        section = get_section(store, section_ref)
        ends = [
            get_station(store, int(section["from_station_id"])),
            get_station(store, int(section["to_station_id"])),
        ]
        low = min(int(s["milepost_m"]) for s in ends)
        high = max(int(s["milepost_m"]) for s in ends)
        if from_m < low or to_m > high:
            raise ConflictError(
                f"slope {from_m}-{to_m}m is not on section"
                f" {section['code']} ({low}-{high}m)"
            )
        clash = store.one(
            "SELECT code FROM slopes WHERE section_id = ? AND side = ?"
            " AND status != 'closed' AND from_m < ? AND to_m > ?",
            (section["id"], side, to_m, from_m),
        )
        if clash:
            raise ConflictError(
                f"ground {from_m}-{to_m}m on the {side} side is already"
                f" slope {clash['code']}"
            )
        if store.one("SELECT id FROM slopes WHERE code = ?", (code,)):
            raise ConflictError(f"slope {code} already exists")
        slope_id = store.execute(
            "INSERT INTO slopes (code, name, kind, section_id, from_m,"
            " to_m, side, height_cm, angle_deg, material, drainage,"
            " status, registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                kind,
                section["id"],
                from_m,
                to_m,
                side,
                height_cm,
                angle_deg,
                material,
                drainage,
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "earthworks.slope.add",
            "slope",
            slope_id,
            {"code": code, "kind": kind, "section": section["code"]},
        )
        return _view(store, get_slope(store, slope_id), registered_on)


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
    if status != "active":
        reason = require_text(reason, what="status reason", max_len=300)
    with store.write():
        row = get_slope(store, ref)
        check_transition("slope", str(row["status"]), status, STATUSES)
        if status == "closed":
            defects = _open_defects(store, int(row["id"]))
            if defects:
                raise ConflictError(
                    f"{row['code']} has open defect {defects[0]['code']};"
                    " remedy it before closing the slope"
                )
        if status == "active" and row["status"] == "monitored":
            view = _view(store, row, on)
            inspection = view["last_inspection"]
            if inspection is None or inspection["verdict"] != "pass":
                raise ConflictError(
                    f"{row['code']} leaves monitoring only on a passed" " inspection"
                )
            if view["open_defects"]:
                raise ConflictError(
                    f"{row['code']} still has open defects; it stays monitored"
                )
        store.execute("UPDATE slopes SET status = ? WHERE id = ?", (status, row["id"]))
        store.audit(
            actor,
            "earthworks.slope.status",
            "slope",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_slope(store, int(row["id"])), on)


def _insert_defect(
    store: Store,
    slope: dict[str, Any],
    *,
    kind: str,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    inspection_id: int | None = None,
) -> str:
    code = next_code(store, "slope_defects", "EWD")
    due = on + timedelta(days=DEFECT_DUE_DAYS[severity])
    store.execute(
        "INSERT INTO slope_defects (code, slope_id, inspection_id,"
        " reported_by_id, kind, severity, description, reported_on,"
        " due_on, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (
            code,
            slope["id"],
            inspection_id,
            reported_by_id,
            kind,
            severity,
            description,
            on.isoformat(),
            due.isoformat(),
            now_iso(),
        ),
    )
    return code


def record_inspection(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    inspector_ref: str | int,
    kind: str = "routine",
    movement_mm: int = 0,
    cracking: bool = False,
    waterlogged: bool = False,
    burrows: int = 0,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if kind not in INSPECTION_KINDS:
        raise ValidationError(
            f"inspection kind must be one of {', '.join(INSPECTION_KINDS)}"
        )
    require_int_range(movement_mm, what="movement", low=0, high=100_000)
    require_int_range(burrows, what="burrows", low=0, high=10_000)
    verdict = _verdict(movement_mm, cracking, waterlogged, burrows)
    if verdict == "fail":
        note = require_text(note, what="failure note", max_len=300)
    with store.write():
        row = get_slope(store, ref)
        if row["status"] == "closed":
            raise ConflictError(f"{row['code']} is closed")
        if on < date.fromisoformat(str(row["registered_on"])):
            raise ValidationError("an inspection cannot predate registration")
        inspector = get_person(store, inspector_ref)
        if kind == "principal":
            require_competency(store, inspector, "structures_examiner", on)
        elif inspector["status"] != "active":
            raise ConflictError(f"inspector {inspector['code']} is not active")
        code = next_code(store, "slope_inspections", "EWI")
        inspection_id = store.execute(
            "INSERT INTO slope_inspections (code, slope_id, inspector_id,"
            " kind, on_date, movement_mm, cracking, waterlogged, burrows,"
            " verdict, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                inspector["id"],
                kind,
                on.isoformat(),
                movement_mm,
                int(cracking),
                int(waterlogged),
                burrows,
                verdict,
                note.strip()[:300],
                now_iso(),
            ),
        )
        defect_code = None
        if verdict == "fail":
            severity = "critical" if movement_mm >= 200 else "major"
            defect_code = _insert_defect(
                store,
                row,
                kind="slip" if row["kind"] != "rock_face" else "rockfall",
                severity=severity,
                description=f"Failed {kind} inspection {code}: {note}",
                reported_by_id=int(inspector["id"]),
                on=on,
                inspection_id=inspection_id,
            )
            if row["status"] == "active":
                store.execute(
                    "UPDATE slopes SET status = 'monitored' WHERE id = ?",
                    (row["id"],),
                )
        store.audit(
            actor,
            "earthworks.inspection",
            "slope",
            int(row["id"]),
            {
                "code": row["code"],
                "inspection": code,
                "verdict": verdict,
                "defect": defect_code,
            },
        )
        view = _view(store, get_slope(store, int(row["id"])), on)
        view["inspection"] = {
            "code": code,
            "kind": kind,
            "verdict": verdict,
            "defect": defect_code,
            "on": on.isoformat(),
        }
        return view


def report_defect(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    severity: str,
    description: str,
    reported_by_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if kind not in DEFECT_KINDS:
        raise ValidationError(f"defect kind must be one of {', '.join(DEFECT_KINDS)}")
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {', '.join(SEVERITIES)}")
    description = require_text(description, what="defect description", max_len=300)
    with store.write():
        row = get_slope(store, ref)
        if row["status"] == "closed":
            raise ConflictError(f"{row['code']} is closed")
        if kind == "rockfall" and row["kind"] != "rock_face":
            raise ConflictError("rockfall is reported against a rock face")
        if kind == "burrow" and row["kind"] == "rock_face":
            raise ConflictError("animals do not burrow into a rock face")
        reporter = get_person(store, reported_by_ref)
        if reporter["status"] != "active":
            raise ConflictError(f"reporter {reporter['code']} is not active")
        code = _insert_defect(
            store,
            row,
            kind=kind,
            severity=severity,
            description=description,
            reported_by_id=int(reporter["id"]),
            on=on,
        )
        if severity == "critical" and row["status"] == "active":
            store.execute(
                "UPDATE slopes SET status = 'monitored' WHERE id = ?", (row["id"],)
            )
        store.audit(
            actor,
            "earthworks.defect",
            "slope",
            int(row["id"]),
            {"code": row["code"], "defect": code, "severity": severity},
        )
        view = _view(store, get_slope(store, int(row["id"])), on)
        view["defect"] = {"code": code, "kind": kind, "severity": severity}
        return view


def plan_work(
    store: Store,
    actor: str | None,
    defect_ref: str | int,
    *,
    kind: str,
    description: str,
    planned_on: date,
    lead_ref: str | int | None = None,
    contractor: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in WORK_KINDS:
        raise ValidationError(f"work kind must be one of {', '.join(WORK_KINDS)}")
    description = require_text(description, what="work description", max_len=300)
    contractor = contractor.strip()[:120]
    if (lead_ref is None) == (contractor == ""):
        raise ValidationError("name exactly one of a lead or a contractor")
    with store.write():
        defect = lookup_code_or_id(
            store,
            "slope_defects",
            "code",
            defect_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if defect is None:
            raise NotFoundError(f"no such slope defect: {defect_ref!r}")
        if defect["status"] != "open":
            raise ConflictError(f"defect {defect['code']} is already remedied")
        slope = get_slope(store, int(defect["slope_id"]))
        fits = _WORK_FITS.get(kind)
        if fits is not None and slope["kind"] not in fits:
            raise ConflictError(f"{kind} does not fit a {slope['kind']}")
        if planned_on < date.fromisoformat(str(defect["reported_on"])):
            raise ValidationError("work cannot be planned before the defect")
        lead_id = None
        if lead_ref is not None:
            lead = get_person(store, lead_ref)
            if lead["status"] != "active":
                raise ConflictError(f"lead {lead['code']} is not active")
            lead_id = int(lead["id"])
        code = next_code(store, "slope_works", "EWW")
        work_id = store.execute(
            "INSERT INTO slope_works (code, slope_id, defect_id, lead_id,"
            " contractor, kind, description, planned_on, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?)",
            (
                code,
                slope["id"],
                defect["id"],
                lead_id,
                contractor,
                kind,
                description,
                planned_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "earthworks.work.plan",
            "slope",
            int(slope["id"]),
            {"code": slope["code"], "work": code, "defect": defect["code"]},
        )
        view = _view(store, slope, planned_on)
        view["work"] = {
            "id": work_id,
            "code": code,
            "kind": kind,
            "defect": defect["code"],
            "planned_on": planned_on.isoformat(),
            "defect_due_on": defect["due_on"],
            "planned_late": planned_on.isoformat() > str(defect["due_on"]),
        }
        return view


def complete_work(
    store: Store,
    actor: str | None,
    work_ref: str | int,
    *,
    completed_by_ref: str | int,
    cost_cents: int = 0,
    outcome_note: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(cost_cents, what="cost", low=0, high=10**12)
    outcome_note = require_text(outcome_note, what="outcome note", max_len=300)
    with store.write():
        work = lookup_code_or_id(
            store,
            "slope_works",
            "code",
            work_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if work is None:
            raise NotFoundError(f"no such slope work: {work_ref!r}")
        if work["status"] != "planned":
            raise ConflictError(f"work {work['code']} is {work['status']}")
        if on < date.fromisoformat(str(work["planned_on"])):
            raise ValidationError("work cannot complete before it was planned")
        person = get_person(store, completed_by_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is not active")
        store.execute(
            "UPDATE slope_works SET status = 'completed', completed_on = ?,"
            " completed_by_id = ?, cost_cents = ?, outcome_note = ?"
            " WHERE id = ?",
            (on.isoformat(), person["id"], cost_cents, outcome_note, work["id"]),
        )
        store.execute(
            "UPDATE slope_defects SET status = 'remedied', remedied_on = ?"
            " WHERE id = ? AND status = 'open'",
            (on.isoformat(), work["defect_id"]),
        )
        store.audit(
            actor,
            "earthworks.work.complete",
            "slope",
            int(work["slope_id"]),
            {"work": work["code"], "cost_cents": cost_cents},
        )
        view = _view(store, get_slope(store, int(work["slope_id"])), on)
        view["work"] = {
            "code": work["code"],
            "status": "completed",
            "cost_cents": cost_cents,
            "completed_on": on.isoformat(),
        }
        return view


def cancel_work(
    store: Store,
    actor: str | None,
    work_ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="cancellation reason", max_len=300)
    with store.write():
        work = lookup_code_or_id(
            store,
            "slope_works",
            "code",
            work_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if work is None:
            raise NotFoundError(f"no such slope work: {work_ref!r}")
        if work["status"] != "planned":
            raise ConflictError(f"work {work['code']} is {work['status']}")
        store.execute(
            "UPDATE slope_works SET status = 'cancelled', outcome_note = ?"
            " WHERE id = ?",
            (reason, work["id"]),
        )
        store.audit(
            actor,
            "earthworks.work.cancel",
            "slope",
            int(work["slope_id"]),
            {"work": work["code"], "reason": reason},
        )
        view = _view(store, get_slope(store, int(work["slope_id"])), on)
        view["work"] = {"code": work["code"], "status": "cancelled"}
        return view


def list_slopes(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    section_ref: str | int | None = None,
    side: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if kind is not None and kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    if side is not None and side not in SIDES:
        raise ValidationError(f"side must be one of {', '.join(SIDES)}")
    sql = "SELECT * FROM slopes WHERE 1 = 1"
    params: list[Any] = []
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if side is not None:
        sql += " AND side = ?"
        params.append(side)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    sql += " ORDER BY from_m, side, code"
    return [_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_slope(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_slope(store, ref), on or date.today())


def section_risk(
    store: Store, section_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """The restriction the section's slopes derive, tightest wins."""
    on = on or date.today()
    section = get_section(store, section_ref)
    views = [
        v
        for v in list_slopes(store, section_ref=section["id"], on=on)
        if v["status"] != "closed"
    ]
    caps = [v["speed_cap_kmh"] for v in views if v["open_defects"]]
    closed = any(v["closes_section"] for v in views)
    cap = None if closed or not caps else min(c for c in caps if c is not None)
    return {
        "section": section["code"],
        "on": on.isoformat(),
        "slopes": [v["code"] for v in views],
        "closed": closed,
        "speed_cap_kmh": cap,
        "restricted_by": [
            {"slope": v["code"], "severity": v["worst_open_severity"]}
            for v in views
            if v["open_defects"]
        ],
        "unsound": [
            {"slope": v["code"], "reasons": v["soundness_reasons"]}
            for v in views
            if not v["sound"]
        ],
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = [v for v in list_slopes(store, on=on) if v["status"] != "closed"]
    planned = store.all(
        "SELECT w.code, w.planned_on, s.code AS slope_code,"
        " d.code AS defect_code, d.due_on FROM slope_works w"
        " JOIN slopes s ON s.id = w.slope_id"
        " JOIN slope_defects d ON d.id = w.defect_id"
        " WHERE w.status = 'planned' ORDER BY w.planned_on, w.id"
    )
    return {
        "on": on.isoformat(),
        "inspection_overdue": [
            {"slope": v["code"], "due_on": v["inspection_due_on"]}
            for v in views
            if v["inspection_overdue"]
        ],
        "never_inspected": [v["code"] for v in views if v["last_inspection"] is None],
        "owes_reinspection": [v["code"] for v in views if v["owes_reinspection"]],
        "open_defects": [
            {"slope": v["code"], **d} for v in views for d in v["open_defects"]
        ],
        "overdue_defects": [
            {"slope": v["code"], **d}
            for v in views
            for d in v["open_defects"]
            if d["overdue"]
        ],
        "planned_works": [
            {
                "code": w["code"],
                "slope": w["slope_code"],
                "defect": w["defect_code"],
                "planned_on": w["planned_on"],
                "defect_due_on": w["due_on"],
                "planned_late": str(w["planned_on"]) > str(w["due_on"]),
            }
            for w in planned
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_slopes(store, on=on)
    by_kind: dict[str, int] = {}
    for view in views:
        kind = str(view["kind"])
        by_kind[kind] = by_kind.get(kind, 0) + 1
    works = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cost"
        " FROM slope_works WHERE status = 'completed'"
    )
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "slopes": len(views),
        "by_kind": by_kind,
        "total_length_m": sum(int(v["length_m"]) for v in views),
        "sound": sum(1 for v in views if v["sound"]),
        "monitored": [v["code"] for v in views if v["status"] == "monitored"],
        "open_defects": due["open_defects"],
        "overdue_defects": due["overdue_defects"],
        "inspection_overdue": due["inspection_overdue"],
        "completed_works": int(works["n"]) if works else 0,
        "works_cost_cents": int(works["cost"]) if works else 0,
    }
