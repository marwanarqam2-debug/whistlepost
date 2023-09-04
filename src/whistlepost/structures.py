"""Structures: bridges, tunnels, culverts and retaining walls.

Every structure stands somewhere real -- on a line section, between
its end stations' mileposts, or at a station -- and carries the
limits it imposes on the railway: a maximum axle load and, where it
bites, its own speed cap.  A culvert carries water by definition,
and anything over a watercourse carries a scour risk that must be
named, not left blank.

Examination runs on three clocks.  A general exam falls due yearly
and any active person may walk it; a principal exam, the close
hands-on inspection, falls due every six years and needs the
structures-examiner competency in date; a structure over water also
owes a scour exam every three years.  Condition is scored one to
five and the verdict is derived from the score, never typed.

Defects are the actionable residue, with a due date derived from
severity.  Restrictions are derived from open defects, never
flagged by hand: a critical defect closes the structure to traffic,
a major one caps speed and axle load, a minor one caps speed
alone.  Remedial works are planned against a defect (or the
structure generally) and completing the work closes the defect it
was planned for, with the cost on the book.  The section view
aggregates every structure on a section into the speed and axle
load a train may actually use there.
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
from .values import format_money, normalize_code, require_int_range, require_text

KINDS = ("bridge", "tunnel", "culvert", "retaining_wall", "footbridge")
SCOUR_RISKS = ("none", "low", "medium", "high")
STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("closed",),
    "closed": ("active",),
}
EXAM_KINDS = ("general", "principal", "scour")
# Days between exams of each kind.  A principal or scour exam also
# satisfies the general clock; only a principal resets its own.
EXAM_INTERVALS = {"general": 365, "principal": 2190, "scour": 1095}
SEVERITIES = ("minor", "major", "critical")
DEFECT_CATEGORIES = (
    "scour",
    "cracking",
    "corrosion",
    "movement",
    "drainage",
    "parapet",
    "masonry",
    "other",
)
# Days a defect of each severity may stay open before it is overdue.
DEFECT_DUE_DAYS = {"critical": 7, "major": 90, "minor": 365}
# Speed caps (km/h) and axle-load fractions imposed by open defects.
_SPEED_CAPS = {"critical": 0, "major": 15, "minor": 25}
_AXLE_FRACTIONS = {"critical": 0, "major": 4, "minor": 5}  # fifths
WORK_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}


def get_structure(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "structures", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such structure: {ref!r}")
    return row


def _open_defects(store: Store, structure_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT d.*, p.code AS reported_by_code FROM structure_defects d"
        " JOIN people p ON p.id = d.reported_by_id"
        " WHERE d.structure_id = ? AND d.status = 'open'"
        " ORDER BY d.due_on, d.id",
        (structure_id,),
    )


def _restriction(
    store: Store, row: dict[str, Any], defects: list[dict[str, Any]]
) -> dict[str, Any]:
    """Speed and axle load the structure currently allows."""
    base_speed = row["speed_cap_kmh"]
    if base_speed is None and row["section_id"] is not None:
        section = get_section(store, int(row["section_id"]))
        base_speed = int(section["speed_limit_kmh"])
    speed = int(base_speed) if base_speed is not None else None
    axle = int(row["max_axle_kg"])
    worst = None
    for defect in defects:
        severity = str(defect["severity"])
        cap = _SPEED_CAPS[severity]
        speed = cap if speed is None else min(speed, cap)
        axle = min(axle, int(row["max_axle_kg"]) * _AXLE_FRACTIONS[severity] // 5)
        if worst is None or SEVERITIES.index(severity) > SEVERITIES.index(worst):
            worst = severity
    if row["status"] == "closed":
        speed, axle = 0, 0
    return {
        "worst_open_severity": worst,
        "effective_speed_kmh": speed,
        "effective_axle_kg": axle,
        "closed_to_traffic": speed == 0,
    }


def _exam_dates(store: Store, structure_id: int) -> dict[str, str | None]:
    rows = store.all(
        "SELECT kind, MAX(on_date) AS last FROM structure_exams"
        " WHERE structure_id = ? GROUP BY kind",
        (structure_id,),
    )
    last = {str(r["kind"]): r["last"] for r in rows}
    general = max((v for v in last.values() if v is not None), default=None)
    return {
        "general": general,
        "principal": last.get("principal"),
        "scour": last.get("scour"),
    }


def _next_due(
    row: dict[str, Any], exams: dict[str, str | None]
) -> dict[str, str | None]:
    registered = date.fromisoformat(str(row["registered_on"]))
    due: dict[str, str | None] = {}
    for kind in EXAM_KINDS:
        if kind == "scour" and not row["watercourse"]:
            due[kind] = None
            continue
        last = exams[kind]
        base = date.fromisoformat(str(last)) if last else registered
        due[kind] = (base + timedelta(days=EXAM_INTERVALS[kind])).isoformat()
    return due


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    place = None
    if row["section_id"] is not None:
        place = f"section {get_section(store, int(row['section_id']))['code']}"
    else:
        place = f"station {get_station(store, int(row['station_id']))['code']}"
    defects = _open_defects(store, int(row["id"]))
    exams = _exam_dates(store, int(row["id"]))
    due = _next_due(row, exams)
    overdue = [
        kind
        for kind in EXAM_KINDS
        if due[kind] is not None and str(due[kind]) < on.isoformat()
    ]
    view = {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "place": place,
        "milepost_m": row["milepost_m"],
        "span_m": row["span_m"],
        "max_axle_kg": row["max_axle_kg"],
        "speed_cap_kmh": row["speed_cap_kmh"],
        "watercourse": bool(row["watercourse"]),
        "scour_risk": row["scour_risk"],
        "built_year": row["built_year"],
        "status": row["status"],
        "registered_on": row["registered_on"],
        "last_exams": exams,
        "next_exams_due": due,
        "overdue_exams": overdue,
        "open_defects": [
            {
                "code": d["code"],
                "severity": d["severity"],
                "category": d["category"],
                "description": d["description"],
                "reported_on": d["reported_on"],
                "due_on": d["due_on"],
                "overdue": str(d["due_on"]) < on.isoformat(),
            }
            for d in defects
        ],
    }
    view.update(_restriction(store, row, defects))
    return view


def add_structure(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    kind: str,
    section_ref: str | int | None = None,
    station_ref: str | int | None = None,
    milepost_m: int,
    span_m: int = 0,
    max_axle_kg: int,
    speed_cap_kmh: int | None = None,
    watercourse: bool = False,
    scour_risk: str = "none",
    built_year: int | None = None,
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="structure code")
    name = require_text(name, what="structure name", max_len=120)
    if kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    if scour_risk not in SCOUR_RISKS:
        raise ValidationError(f"scour risk must be one of {', '.join(SCOUR_RISKS)}")
    if (section_ref is None) == (station_ref is None):
        raise ValidationError("name exactly one of a section or a station")
    require_int_range(milepost_m, what="milepost", low=0, high=10_000_000)
    require_int_range(span_m, what="span", low=0, high=100_000)
    require_int_range(max_axle_kg, what="max axle load", low=1000, high=100_000)
    if speed_cap_kmh is not None:
        require_int_range(speed_cap_kmh, what="speed cap", low=5, high=160)
    if built_year is not None:
        require_int_range(built_year, what="built year", low=1700, high=2100)
    if kind == "culvert" and not watercourse:
        raise ValidationError("a culvert carries water; mark it a watercourse")
    if watercourse and scour_risk == "none":
        raise ValidationError("a structure over a watercourse must carry a scour risk")
    if not watercourse and scour_risk != "none":
        raise ValidationError("scour risk needs a watercourse to scour")
    registered_on = registered_on or date.today()
    with store.write():
        section_id = station_id = None
        if section_ref is not None:
            section = get_section(store, section_ref)
            ends = [
                get_station(store, int(section["from_station_id"])),
                get_station(store, int(section["to_station_id"])),
            ]
            low = min(int(s["milepost_m"]) for s in ends)
            high = max(int(s["milepost_m"]) for s in ends)
            if not low <= milepost_m <= high:
                raise ConflictError(
                    f"milepost {milepost_m}m is not on section"
                    f" {section['code']} ({low}-{high}m)"
                )
            section_id = int(section["id"])
        else:
            station = get_station(store, station_ref)  # type: ignore[arg-type]
            if abs(milepost_m - int(station["milepost_m"])) > 1000:
                raise ConflictError(
                    f"milepost {milepost_m}m is over a kilometre from"
                    f" station {station['code']}"
                )
            station_id = int(station["id"])
        if store.one("SELECT id FROM structures WHERE code = ?", (code,)):
            raise ConflictError(f"structure {code} already exists")
        structure_id = store.execute(
            "INSERT INTO structures (code, name, kind, section_id, station_id,"
            " milepost_m, span_m, max_axle_kg, speed_cap_kmh, watercourse,"
            " scour_risk, built_year, status, registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                kind,
                section_id,
                station_id,
                milepost_m,
                span_m,
                max_axle_kg,
                speed_cap_kmh,
                1 if watercourse else 0,
                scour_risk,
                built_year,
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "structure.add",
            "structure",
            structure_id,
            {"code": code, "kind": kind},
        )
        return _view(store, get_structure(store, structure_id), registered_on)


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
    if status == "closed":
        reason = require_text(reason, what="closure reason", max_len=300)
    with store.write():
        row = get_structure(store, ref)
        check_transition("structure", str(row["status"]), status, STATUSES)
        if status == "active":
            critical = [
                d
                for d in _open_defects(store, int(row["id"]))
                if d["severity"] == "critical"
            ]
            if critical:
                raise ConflictError(
                    f"{row['code']} has open critical defect"
                    f" {critical[0]['code']}; remedy it before reopening"
                )
            due = _next_due(row, _exam_dates(store, int(row["id"])))
            if str(due["principal"]) < on.isoformat():
                raise ConflictError(
                    f"{row['code']}'s principal exam fell due"
                    f" {due['principal']}; examine it before reopening"
                )
        store.execute(
            "UPDATE structures SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "structure.status",
            "structure",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_structure(store, int(row["id"])), on)


def record_exam(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    examiner_ref: str | int,
    condition: int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if kind not in EXAM_KINDS:
        raise ValidationError(f"exam kind must be one of {', '.join(EXAM_KINDS)}")
    require_int_range(condition, what="condition score", low=1, high=5)
    with store.write():
        row = get_structure(store, ref)
        if kind == "scour" and not row["watercourse"]:
            raise ConflictError(f"{row['code']} is not over a watercourse")
        if on < date.fromisoformat(str(row["registered_on"])):
            raise ValidationError("an exam cannot predate registration")
        examiner = get_person(store, examiner_ref)
        if kind in ("principal", "scour"):
            require_competency(store, examiner, "structures_examiner", on)
        elif examiner["status"] != "active":
            raise ConflictError(f"examiner {examiner['code']} is not active")
        verdict = "pass" if condition >= 4 else "advisory" if condition == 3 else "fail"
        code = next_code(store, "structure_exams", "EXM")
        store.execute(
            "INSERT INTO structure_exams (code, structure_id, examiner_id,"
            " kind, on_date, condition, verdict, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                examiner["id"],
                kind,
                on.isoformat(),
                condition,
                verdict,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "structure.exam",
            "structure",
            int(row["id"]),
            {"code": row["code"], "exam": code, "kind": kind, "verdict": verdict},
        )
        view = _view(store, get_structure(store, int(row["id"])), on)
        view["exam"] = {
            "code": code,
            "kind": kind,
            "condition": condition,
            "verdict": verdict,
            "examiner": examiner["code"],
            "on": on.isoformat(),
        }
        return view


def raise_defect(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    severity: str,
    category: str,
    description: str,
    reported_by_ref: str | int,
    exam_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {', '.join(SEVERITIES)}")
    if category not in DEFECT_CATEGORIES:
        raise ValidationError(f"category must be one of {', '.join(DEFECT_CATEGORIES)}")
    description = require_text(description, what="defect description", max_len=300)
    with store.write():
        row = get_structure(store, ref)
        if category == "scour" and not row["watercourse"]:
            raise ConflictError(
                f"{row['code']} is not over a watercourse; it cannot scour"
            )
        reporter = get_person(store, reported_by_ref)
        if reporter["status"] != "active":
            raise ConflictError(f"reporter {reporter['code']} is not active")
        exam_id = None
        if exam_ref is not None:
            exam = lookup_code_or_id(
                store,
                "structure_exams",
                "code",
                exam_ref,
                normalize=lambda v: v.strip().upper(),
            )
            if exam is None:
                raise NotFoundError(f"no such structure exam: {exam_ref!r}")
            if int(exam["structure_id"]) != int(row["id"]):
                raise ConflictError(
                    f"exam {exam['code']} was not of structure {row['code']}"
                )
            exam_id = int(exam["id"])
        due_on = on + timedelta(days=DEFECT_DUE_DAYS[severity])
        code = next_code(store, "structure_defects", "SDF")
        store.execute(
            "INSERT INTO structure_defects (code, structure_id, exam_id,"
            " reported_by_id, severity, category, description, reported_on,"
            " due_on, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
            (
                code,
                row["id"],
                exam_id,
                reporter["id"],
                severity,
                category,
                description,
                on.isoformat(),
                due_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "structure.defect",
            "structure",
            int(row["id"]),
            {"code": row["code"], "defect": code, "severity": severity},
        )
        view = _view(store, get_structure(store, int(row["id"])), on)
        view["defect"] = {
            "code": code,
            "severity": severity,
            "category": category,
            "due_on": due_on.isoformat(),
        }
        return view


def _get_defect(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "structure_defects",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such structure defect: {ref!r}")
    return row


def plan_work(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    description: str,
    planned_on: date,
    defect_ref: str | int | None = None,
    lead_ref: str | int | None = None,
    contractor: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    description = require_text(description, what="work description", max_len=300)
    if (lead_ref is None) == (not contractor.strip()):
        raise ValidationError("name exactly one of a lead person or a contractor")
    with store.write():
        row = get_structure(store, ref)
        defect_id = None
        if defect_ref is not None:
            defect = _get_defect(store, defect_ref)
            if int(defect["structure_id"]) != int(row["id"]):
                raise ConflictError(
                    f"defect {defect['code']} is not on structure {row['code']}"
                )
            if defect["status"] != "open":
                raise ConflictError(f"defect {defect['code']} is already closed")
            planned = store.one(
                "SELECT code FROM structure_works WHERE defect_id = ?"
                " AND status = 'planned'",
                (defect["id"],),
            )
            if planned is not None:
                raise ConflictError(
                    f"defect {defect['code']} already has planned work"
                    f" {planned['code']}"
                )
            defect_id = int(defect["id"])
        lead_id = None
        if lead_ref is not None:
            lead = get_person(store, lead_ref)
            if lead["status"] != "active":
                raise ConflictError(f"lead {lead['code']} is not active")
            lead_id = int(lead["id"])
        code = next_code(store, "structure_works", "SWK")
        store.execute(
            "INSERT INTO structure_works (code, structure_id, defect_id,"
            " lead_id, contractor, description, planned_on, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'planned', ?)",
            (
                code,
                row["id"],
                defect_id,
                lead_id,
                contractor.strip()[:120],
                description,
                planned_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "structure.work.plan",
            "structure",
            int(row["id"]),
            {"code": row["code"], "work": code},
        )
        view = _view(store, get_structure(store, int(row["id"])), planned_on)
        view["work"] = {
            "code": code,
            "status": "planned",
            "planned_on": planned_on.isoformat(),
        }
        return view


def complete_work(
    store: Store,
    actor: str | None,
    work_ref: str | int,
    *,
    completed_by_ref: str | int,
    cost_cents: int = 0,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(cost_cents, what="work cost", low=0, high=10**10)
    with store.write():
        work = lookup_code_or_id(
            store,
            "structure_works",
            "code",
            work_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if work is None:
            raise NotFoundError(f"no such structure work: {work_ref!r}")
        check_transition(
            "structure work", str(work["status"]), "completed", WORK_STATUSES
        )
        if on < date.fromisoformat(str(work["planned_on"])):
            raise ValidationError("work cannot complete before its planned day")
        person = get_person(store, completed_by_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is not active")
        store.execute(
            "UPDATE structure_works SET status = 'completed', completed_on = ?,"
            " completed_by_id = ?, cost_cents = ?, outcome_note = ?"
            " WHERE id = ?",
            (on.isoformat(), person["id"], cost_cents, note.strip()[:300], work["id"]),
        )
        closed_defect = None
        if work["defect_id"] is not None:
            defect = _get_defect(store, int(work["defect_id"]))
            if defect["status"] == "open":
                store.execute(
                    "UPDATE structure_defects SET status = 'closed',"
                    " closed_on = ?, closed_by_id = ?, remedial_note = ?"
                    " WHERE id = ?",
                    (on.isoformat(), person["id"], note.strip()[:300], defect["id"]),
                )
                closed_defect = defect["code"]
        store.audit(
            actor,
            "structure.work.complete",
            "structure",
            int(work["structure_id"]),
            {
                "work": work["code"],
                "cost_cents": cost_cents,
                "closed_defect": closed_defect,
            },
        )
        view = _view(store, get_structure(store, int(work["structure_id"])), on)
        view["work"] = {
            "code": work["code"],
            "status": "completed",
            "cost": format_money(cost_cents),
            "cost_cents": cost_cents,
            "closed_defect": closed_defect,
        }
        return view


def cancel_work(
    store: Store, actor: str | None, work_ref: str | int, *, note: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="cancellation note", max_len=300)
    with store.write():
        work = lookup_code_or_id(
            store,
            "structure_works",
            "code",
            work_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if work is None:
            raise NotFoundError(f"no such structure work: {work_ref!r}")
        check_transition(
            "structure work", str(work["status"]), "cancelled", WORK_STATUSES
        )
        store.execute(
            "UPDATE structure_works SET status = 'cancelled',"
            " outcome_note = ? WHERE id = ?",
            (note, work["id"]),
        )
        store.audit(
            actor,
            "structure.work.cancel",
            "structure",
            int(work["structure_id"]),
            {"work": work["code"], "note": note},
        )
        view = _view(
            store, get_structure(store, int(work["structure_id"])), date.today()
        )
        view["work"] = {"code": work["code"], "status": "cancelled"}
        return view


def list_structures(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    section_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if kind is not None and kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    sql = "SELECT * FROM structures WHERE 1 = 1"
    params: list[Any] = []
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    sql += " ORDER BY milepost_m, code"
    return [_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_structure(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_structure(store, ref), on or date.today())


def section_limits(
    store: Store, section_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """What a train may actually use over a section, structures included."""
    on = on or date.today()
    section = get_section(store, section_ref)
    views = list_structures(store, section_ref=section["id"], on=on)
    speed = int(section["speed_limit_kmh"])
    axle: int | None = None
    binding = None
    for view in views:
        if int(view["effective_speed_kmh"]) < speed:
            speed = int(view["effective_speed_kmh"])
            binding = view["code"]
        if axle is None or int(view["effective_axle_kg"]) < axle:
            axle = int(view["effective_axle_kg"])
            if speed == int(view["effective_speed_kmh"]):
                binding = binding or view["code"]
    return {
        "section": section["code"],
        "on": on.isoformat(),
        "section_speed_kmh": section["speed_limit_kmh"],
        "effective_speed_kmh": speed,
        "effective_axle_kg": axle,
        "binding_structure": binding,
        "closed_to_traffic": speed == 0,
        "structures": [v["code"] for v in views],
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_structures(store, on=on)
    return {
        "on": on.isoformat(),
        "overdue_exams": [
            {
                "structure": v["code"],
                "exams": v["overdue_exams"],
                "due": {k: v["next_exams_due"][k] for k in v["overdue_exams"]},
            }
            for v in views
            if v["overdue_exams"] and v["status"] == "active"
        ],
        "overdue_defects": [
            {"structure": v["code"], **d}
            for v in views
            for d in v["open_defects"]
            if d["overdue"]
        ],
        "critical_defects": [
            {"structure": v["code"], **d}
            for v in views
            for d in v["open_defects"]
            if d["severity"] == "critical"
        ],
        "restricted": [
            {
                "structure": v["code"],
                "effective_speed_kmh": v["effective_speed_kmh"],
                "effective_axle_kg": v["effective_axle_kg"],
                "worst_open_severity": v["worst_open_severity"],
            }
            for v in views
            if v["worst_open_severity"] is not None
        ],
        "never_examined": [
            v["code"] for v in views if v["last_exams"]["general"] is None
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_structures(store, on=on)
    by_kind: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    for view in views:
        by_kind[str(view["kind"])] = by_kind.get(str(view["kind"]), 0) + 1
        for defect in view["open_defects"]:
            sev = str(defect["severity"])
            by_severity[sev] = by_severity.get(sev, 0) + 1
    works = store.one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS spend,"
        " SUM(CASE WHEN status = 'planned' THEN 1 ELSE 0 END) AS planned"
        " FROM structure_works"
    )
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "structures": len(views),
        "by_kind": by_kind,
        "closed": sum(1 for v in views if v["status"] == "closed"),
        "open_defects_by_severity": by_severity,
        "remedial_spend_cents": int(works["spend"]) if works else 0,
        "remedial_spend": format_money(int(works["spend"]) if works else 0),
        "planned_works": int(works["planned"] or 0) if works else 0,
        "overdue_exams": due["overdue_exams"],
        "overdue_defects": due["overdue_defects"],
        "restricted": due["restricted"],
        "never_examined": due["never_examined"],
    }
