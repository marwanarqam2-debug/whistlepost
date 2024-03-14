"""The permanent way book: rail, sleepers and ballast, measured.

A track length is a stretch of one section between two mileposts
with a stated rail profile, sleeper kind and ballast state; two
lengths may not claim the same ground.  How often it is walked
depends on what it is made of and how old it is: jointed rail on
timber sleepers is walked monthly, welded rail on concrete
quarterly, and anything older than forty years goes back to monthly
whatever it is made of, because old rail fails without asking.

Inspections measure rather than opine: the gauge in millimetres
against the 1435 standard, the twist over three metres, the count
of broken or rotten sleepers in the length, and the head wear on
the high rail.  The verdict is derived from the worst measure, and
a failure raises a defect at once, of the kind the worst measure
names and a severity the margin earns.

Defects found between walks -- a broken rail heard at dawn, a
dipped joint, fouled ballast -- carry a severity with a due date
derived from it, and the severity also derives the restriction on
the section: a critical defect closes it, a major caps speed at
10 km/h, a minor at 20, and the tightest open defect wins.

Works are planned against a length by a named lead or a contractor:
re-railing and tamping by the metre, never more metres than the
length has; re-sleepering by the sleeper, never more sleepers than
the length holds at standard spacing.  A work may be planned for a
defect and completing it closes that defect -- but the length then
owes a re-inspection, because work nobody has walked over since is
work nobody has checked.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import normalize_code, require_int_range, require_text

RAIL_PROFILES = ("bs75r", "bs80a", "bs95r", "bs113a", "uic54", "uic60")
JOINTS = ("jointed", "welded")
SLEEPERS = ("timber", "concrete", "steel", "composite")
BALLAST = ("clean", "fouled", "ash", "earth")
STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("lifted",),
    "lifted": (),
}
DEFECT_KINDS = (
    "broken_rail",
    "rail_crack",
    "gauge_wide",
    "gauge_tight",
    "twist",
    "dipped_joint",
    "sleeper_rot",
    "ballast_fouling",
    "other",
)
SEVERITIES = ("minor", "major", "critical")
DEFECT_DUE_DAYS = {"minor": 90, "major": 14, "critical": 1}
RESTRICTION_KMH: dict[str, int | None] = {
    "critical": 0,
    "major": 10,
    "minor": 20,
}
WORK_KINDS = (
    "rerail",
    "resleeper",
    "tamp",
    "ballast_clean",
    "joint_weld",
    "gauge_correct",
    "other",
)
STANDARD_GAUGE_MM = 1435
SLEEPER_SPACING_CM = 65


def get_length(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "track_lengths", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such track length: {ref!r}")
    return row


def sleeper_count(length_m: int) -> int:
    """Sleepers a length holds at standard spacing."""
    return length_m * 100 // SLEEPER_SPACING_CM


def inspection_interval_days(row: dict[str, Any], on: date) -> int:
    """What the length is made of, and its age, set the walking clock."""
    installed = date.fromisoformat(str(row["installed_on"]))
    if (on - installed).days > 40 * 365:
        return 30
    if row["joints"] == "welded" and row["sleepers"] == "concrete":
        return 90
    if row["joints"] == "welded" or row["sleepers"] == "concrete":
        return 60
    return 30


def _measure_verdicts(
    gauge_mm: int, twist_mm: int, broken_sleepers: int, head_wear_mm: int
) -> list[tuple[str, str, str]]:
    """(measure, verdict, defect kind) for each measured quantity."""
    deviation = gauge_mm - STANDARD_GAUGE_MM
    if abs(deviation) > 15:
        gauge = ("gauge", "fail", "gauge_wide" if deviation > 0 else "gauge_tight")
    elif abs(deviation) > 8:
        gauge = ("gauge", "advisory", "gauge_wide" if deviation > 0 else "gauge_tight")
    else:
        gauge = ("gauge", "pass", "other")
    if twist_mm > 15:
        twist = ("twist", "fail", "twist")
    elif twist_mm > 8:
        twist = ("twist", "advisory", "twist")
    else:
        twist = ("twist", "pass", "other")
    if broken_sleepers >= 10:
        sleepers = ("sleepers", "fail", "sleeper_rot")
    elif broken_sleepers >= 4:
        sleepers = ("sleepers", "advisory", "sleeper_rot")
    else:
        sleepers = ("sleepers", "pass", "other")
    if head_wear_mm >= 12:
        wear = ("head_wear", "fail", "rail_crack")
    elif head_wear_mm >= 8:
        wear = ("head_wear", "advisory", "rail_crack")
    else:
        wear = ("head_wear", "pass", "other")
    return [gauge, twist, sleepers, wear]


def _last_inspection(store: Store, length_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT i.*, p.code AS inspector_code FROM track_inspections i"
        " JOIN people p ON p.id = i.inspector_id"
        " WHERE i.length_id = ? ORDER BY i.on_date DESC, i.id DESC",
        (length_id,),
    )


def _open_defects(store: Store, length_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT d.*, p.code AS reported_by_code FROM track_defects d"
        " JOIN people p ON p.id = d.reported_by_id"
        " WHERE d.length_id = ? AND d.status = 'open'"
        " ORDER BY d.due_on, d.id",
        (length_id,),
    )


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
        "restriction_kmh": RESTRICTION_KMH[str(row["severity"])],
        "status": row["status"],
    }


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    section = get_section(store, int(row["section_id"]))
    length_m = int(row["to_m"]) - int(row["from_m"])
    inspection = _last_inspection(store, int(row["id"]))
    interval = inspection_interval_days(row, on)
    base = (
        date.fromisoformat(str(inspection["on_date"]))
        if inspection
        else date.fromisoformat(str(row["registered_on"]))
    )
    due_on = base + timedelta(days=interval)
    defects = _open_defects(store, int(row["id"]))
    works = store.one(
        "SELECT MAX(completed_on) AS done,"
        " COALESCE(SUM(metres), 0) AS metres,"
        " COALESCE(SUM(sleepers), 0) AS sleepers,"
        " COALESCE(SUM(cost_cents), 0) AS cost FROM track_works"
        " WHERE length_id = ? AND status = 'completed'",
        (row["id"],),
    )
    last_work = works["done"] if works else None
    reinspection_owed = bool(
        last_work
        and (inspection is None or str(inspection["on_date"]) < str(last_work))
    )
    restriction: int | None = None
    for defect in defects:
        cap = RESTRICTION_KMH[str(defect["severity"])]
        if cap is not None and (restriction is None or cap < restriction):
            restriction = cap
    reasons: list[str] = []
    if row["status"] != "active":
        reasons.append(f"length is {row['status']}")
    if inspection is None:
        reasons.append("never inspected")
    elif inspection["verdict"] == "fail":
        reasons.append(f"last inspection {inspection['code']} failed")
    elif due_on < on:
        reasons.append(f"inspection fell due {due_on.isoformat()}")
    if reinspection_owed:
        reasons.append("work completed since the last inspection")
    for defect in defects:
        reasons.append(
            f"open {defect['severity']} defect {defect['code']}" f" ({defect['kind']})"
        )
    installed = date.fromisoformat(str(row["installed_on"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "section": section["code"],
        "from_m": row["from_m"],
        "to_m": row["to_m"],
        "length_m": length_m,
        "rail_profile": row["rail_profile"],
        "joints": row["joints"],
        "sleepers": row["sleepers"],
        "sleeper_count": sleeper_count(length_m),
        "ballast": row["ballast"],
        "installed_on": row["installed_on"],
        "age_years": (on - installed).days // 365,
        "status": row["status"],
        "registered_on": row["registered_on"],
        "inspection_interval_days": interval,
        "last_inspection": (
            {
                "code": inspection["code"],
                "on": inspection["on_date"],
                "inspector": inspection["inspector_code"],
                "gauge_mm": inspection["gauge_mm"],
                "twist_mm": inspection["twist_mm"],
                "broken_sleepers": inspection["broken_sleepers"],
                "head_wear_mm": inspection["head_wear_mm"],
                "verdict": inspection["verdict"],
            }
            if inspection
            else None
        ),
        "inspection_due_on": due_on.isoformat(),
        "inspection_overdue": row["status"] == "active" and due_on < on,
        "reinspection_owed": reinspection_owed,
        "open_defects": [_defect_view(d, on) for d in defects],
        "restriction_kmh": restriction,
        "closed": restriction == 0,
        "last_work_on": last_work,
        "worked_metres": int(works["metres"]) if works else 0,
        "sleepers_replaced": int(works["sleepers"]) if works else 0,
        "works_cost_cents": int(works["cost"]) if works else 0,
        "fit": not reasons,
        "fitness_reasons": reasons,
    }


def add_length(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    section_ref: str | int,
    from_m: int,
    to_m: int,
    rail_profile: str,
    joints: str = "jointed",
    sleepers: str = "timber",
    ballast: str = "clean",
    installed_on: date | None = None,
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="track length code")
    name = require_text(name, what="track length name", max_len=120)
    if rail_profile not in RAIL_PROFILES:
        raise ValidationError(f"rail profile must be one of {', '.join(RAIL_PROFILES)}")
    if joints not in JOINTS:
        raise ValidationError(f"joints must be one of {', '.join(JOINTS)}")
    if sleepers not in SLEEPERS:
        raise ValidationError(f"sleepers must be one of {', '.join(SLEEPERS)}")
    if ballast not in BALLAST:
        raise ValidationError(f"ballast must be one of {', '.join(BALLAST)}")
    if to_m <= from_m:
        raise ValidationError("a length runs from a lower to a higher milepost")
    registered_on = registered_on or date.today()
    installed_on = installed_on or registered_on
    if installed_on > registered_on:
        raise ValidationError("rail cannot be registered before it is laid")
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
                f"length {from_m}-{to_m}m is not on section"
                f" {section['code']} ({low}-{high}m)"
            )
        clash = store.one(
            "SELECT code FROM track_lengths WHERE section_id = ?"
            " AND status = 'active' AND from_m < ? AND to_m > ?",
            (section["id"], to_m, from_m),
        )
        if clash:
            raise ConflictError(
                f"ground {from_m}-{to_m}m is already track length" f" {clash['code']}"
            )
        if store.one("SELECT id FROM track_lengths WHERE code = ?", (code,)):
            raise ConflictError(f"track length {code} already exists")
        length_id = store.execute(
            "INSERT INTO track_lengths (code, name, section_id, from_m,"
            " to_m, rail_profile, joints, sleepers, ballast, installed_on,"
            " status, registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                section["id"],
                from_m,
                to_m,
                rail_profile,
                joints,
                sleepers,
                ballast,
                installed_on.isoformat(),
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "track.length.add",
            "track_length",
            length_id,
            {"code": code, "rail_profile": rail_profile},
        )
        return _view(store, get_length(store, length_id), registered_on)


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
    with store.write():
        row = get_length(store, ref)
        check_transition("track length", str(row["status"]), status, STATUSES)
        defects = _open_defects(store, int(row["id"]))
        if defects:
            raise ConflictError(
                f"{row['code']} has open defect {defects[0]['code']};"
                " remedy it before lifting the length"
            )
        store.execute(
            "UPDATE track_lengths SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "track.length.status",
            "track_length",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_length(store, int(row["id"])), on)


def _insert_defect(
    store: Store,
    length: dict[str, Any],
    *,
    kind: str,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    inspection_id: int | None = None,
) -> str:
    code = next_code(store, "track_defects", "TDF")
    due = on + timedelta(days=DEFECT_DUE_DAYS[severity])
    store.execute(
        "INSERT INTO track_defects (code, length_id, inspection_id,"
        " reported_by_id, kind, severity, description, reported_on,"
        " due_on, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (
            code,
            length["id"],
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
    gauge_mm: int,
    twist_mm: int = 0,
    broken_sleepers: int = 0,
    head_wear_mm: int = 0,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(gauge_mm, what="gauge", low=1400, high=1500)
    require_int_range(twist_mm, what="twist", low=0, high=200)
    require_int_range(broken_sleepers, what="broken sleepers", low=0, high=100_000)
    require_int_range(head_wear_mm, what="head wear", low=0, high=60)
    with store.write():
        row = get_length(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"{row['code']} is {row['status']}")
        if on < date.fromisoformat(str(row["registered_on"])):
            raise ValidationError("an inspection cannot predate registration")
        held = sleeper_count(int(row["to_m"]) - int(row["from_m"]))
        if broken_sleepers > held:
            raise ConflictError(
                f"{row['code']} holds {held} sleepers;"
                f" {broken_sleepers} cannot be broken in it"
            )
        inspector = get_person(store, inspector_ref)
        if inspector["status"] != "active":
            raise ConflictError(f"inspector {inspector['code']} is not active")
        measures = _measure_verdicts(gauge_mm, twist_mm, broken_sleepers, head_wear_mm)
        verdicts = [v for _, v, _ in measures]
        verdict = (
            "fail"
            if "fail" in verdicts
            else "advisory"
            if "advisory" in verdicts
            else "pass"
        )
        if verdict == "fail":
            note = require_text(note, what="failure note", max_len=300)
        code = next_code(store, "track_inspections", "TIN")
        inspection_id = store.execute(
            "INSERT INTO track_inspections (code, length_id, inspector_id,"
            " on_date, gauge_mm, twist_mm, broken_sleepers, head_wear_mm,"
            " verdict, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                inspector["id"],
                on.isoformat(),
                gauge_mm,
                twist_mm,
                broken_sleepers,
                head_wear_mm,
                verdict,
                note.strip()[:300],
                now_iso(),
            ),
        )
        defect_code = None
        if verdict == "fail":
            worst = next(m for m in measures if m[1] == "fail")
            fails = sum(1 for v in verdicts if v == "fail")
            defect_code = _insert_defect(
                store,
                row,
                kind=worst[2],
                severity="critical" if fails >= 2 else "major",
                description=f"Failed inspection {code}: {note}",
                reported_by_id=int(inspector["id"]),
                on=on,
                inspection_id=inspection_id,
            )
        store.audit(
            actor,
            "track.inspection",
            "track_length",
            int(row["id"]),
            {
                "code": row["code"],
                "inspection": code,
                "verdict": verdict,
                "defect": defect_code,
            },
        )
        view = _view(store, get_length(store, int(row["id"])), on)
        view["inspection"] = {
            "code": code,
            "verdict": verdict,
            "defect": defect_code,
            "measures": {name: v for name, v, _ in measures},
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
    if kind == "broken_rail" and severity != "critical":
        raise ValidationError("a broken rail is critical by definition")
    with store.write():
        row = get_length(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"{row['code']} is {row['status']}")
        if kind == "dipped_joint" and row["joints"] == "welded":
            raise ConflictError(f"{row['code']} is welded rail; it has no joint to dip")
        if kind == "ballast_fouling" and row["ballast"] == "clean":
            raise ConflictError(
                f"{row['code']} stands on clean ballast; re-register"
                " the ballast state before reporting fouling"
            )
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
        store.audit(
            actor,
            "track.defect",
            "track_length",
            int(row["id"]),
            {"code": row["code"], "defect": code, "severity": severity},
        )
        view = _view(store, get_length(store, int(row["id"])), on)
        view["defect"] = {"code": code, "kind": kind, "severity": severity}
        return view


def _get_defect(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "track_defects", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such track defect: {ref!r}")
    return row


def plan_work(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    description: str,
    planned_on: date,
    metres: int = 0,
    sleepers: int = 0,
    defect_ref: str | int | None = None,
    lead_ref: str | int | None = None,
    contractor: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in WORK_KINDS:
        raise ValidationError(f"work kind must be one of {', '.join(WORK_KINDS)}")
    description = require_text(description, what="work description", max_len=300)
    require_int_range(metres, what="metres", low=0, high=100_000)
    require_int_range(sleepers, what="sleepers", low=0, high=100_000)
    if kind == "resleeper" and sleepers <= 0:
        raise ValidationError("re-sleepering is counted in sleepers")
    if kind != "resleeper" and metres <= 0:
        raise ValidationError(f"{kind} work is counted in metres")
    contractor = contractor.strip()[:120]
    if (lead_ref is None) == (contractor == ""):
        raise ValidationError("name exactly one of a lead or a contractor")
    with store.write():
        row = get_length(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"{row['code']} is {row['status']}")
        if kind == "joint_weld" and row["joints"] == "welded":
            raise ConflictError(f"{row['code']} is already welded rail")
        if kind == "ballast_clean" and row["ballast"] == "clean":
            raise ConflictError(f"{row['code']} already stands on clean ballast")
        length_m = int(row["to_m"]) - int(row["from_m"])
        if metres > length_m:
            raise ConflictError(
                f"{row['code']} is {length_m}m long;"
                f" {metres}m of work cannot be done on it"
            )
        held = sleeper_count(length_m)
        if sleepers > held:
            raise ConflictError(
                f"{row['code']} holds {held} sleepers;"
                f" {sleepers} cannot be replaced in it"
            )
        defect_id = None
        if defect_ref is not None:
            defect = _get_defect(store, defect_ref)
            if int(defect["length_id"]) != int(row["id"]):
                raise ConflictError(f"defect {defect['code']} is on another length")
            if defect["status"] != "open":
                raise ConflictError(f"defect {defect['code']} is {defect['status']}")
            defect_id = int(defect["id"])
        lead_id = None
        if lead_ref is not None:
            lead = get_person(store, lead_ref)
            if lead["status"] != "active":
                raise ConflictError(f"lead {lead['code']} is not active")
            lead_id = int(lead["id"])
        code = next_code(store, "track_works", "TWK")
        store.execute(
            "INSERT INTO track_works (code, length_id, defect_id, lead_id,"
            " contractor, kind, metres, sleepers, description, planned_on,"
            " status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?)",
            (
                code,
                row["id"],
                defect_id,
                lead_id,
                contractor,
                kind,
                metres,
                sleepers,
                description,
                planned_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "track.work.plan",
            "track_length",
            int(row["id"]),
            {"code": row["code"], "work": code, "kind": kind},
        )
        view = _view(store, row, planned_on)
        view["work"] = {
            "code": code,
            "kind": kind,
            "metres": metres,
            "sleepers": sleepers,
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
            "track_works",
            "code",
            work_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if work is None:
            raise NotFoundError(f"no such track work: {work_ref!r}")
        if work["status"] != "planned":
            raise ConflictError(f"work {work['code']} is {work['status']}")
        if on < date.fromisoformat(str(work["planned_on"])):
            raise ValidationError("work cannot complete before it was planned")
        person = get_person(store, completed_by_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is not active")
        store.execute(
            "UPDATE track_works SET status = 'completed', completed_on = ?,"
            " completed_by_id = ?, cost_cents = ?, outcome_note = ?"
            " WHERE id = ?",
            (on.isoformat(), person["id"], cost_cents, outcome_note, work["id"]),
        )
        remedied = None
        if work["defect_id"] is not None:
            defect = _get_defect(store, int(work["defect_id"]))
            if defect["status"] == "open":
                store.execute(
                    "UPDATE track_defects SET status = 'remedied',"
                    " remedied_on = ? WHERE id = ?",
                    (on.isoformat(), defect["id"]),
                )
                remedied = defect["code"]
        if work["kind"] == "ballast_clean":
            store.execute(
                "UPDATE track_lengths SET ballast = 'clean' WHERE id = ?",
                (work["length_id"],),
            )
        if work["kind"] == "joint_weld":
            store.execute(
                "UPDATE track_lengths SET joints = 'welded' WHERE id = ?",
                (work["length_id"],),
            )
        store.audit(
            actor,
            "track.work.complete",
            "track_length",
            int(work["length_id"]),
            {"work": work["code"], "cost_cents": cost_cents, "remedied": remedied},
        )
        view = _view(store, get_length(store, int(work["length_id"])), on)
        metres = int(work["metres"])
        view["work"] = {
            "code": work["code"],
            "status": "completed",
            "metres": metres,
            "sleepers": int(work["sleepers"]),
            "cost_cents": cost_cents,
            "cost_per_metre_cents": cost_cents // metres if metres else 0,
            "remedied_defect": remedied,
        }
        return view


def list_lengths(
    store: Store,
    *,
    status: str | None = None,
    section_ref: str | int | None = None,
    rail_profile: str | None = None,
    sleepers: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    if rail_profile is not None and rail_profile not in RAIL_PROFILES:
        raise ValidationError(f"rail profile must be one of {', '.join(RAIL_PROFILES)}")
    if sleepers is not None and sleepers not in SLEEPERS:
        raise ValidationError(f"sleepers must be one of {', '.join(SLEEPERS)}")
    sql = "SELECT * FROM track_lengths WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if rail_profile is not None:
        sql += " AND rail_profile = ?"
        params.append(rail_profile)
    if sleepers is not None:
        sql += " AND sleepers = ?"
        params.append(sleepers)
    sql += " ORDER BY from_m, code"
    return [_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_length(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_length(store, ref), on or date.today())


def section_restriction(
    store: Store, section_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """The restriction the section's track derives, tightest wins."""
    on = on or date.today()
    section = get_section(store, section_ref)
    views = [
        v
        for v in list_lengths(store, section_ref=section["id"], on=on)
        if v["status"] == "active"
    ]
    caps = [
        int(v["restriction_kmh"]) for v in views if v["restriction_kmh"] is not None
    ]
    restriction = min(caps) if caps else None
    return {
        "section": section["code"],
        "on": on.isoformat(),
        "lengths": [v["code"] for v in views],
        "track_metres": sum(int(v["length_m"]) for v in views),
        "restriction_kmh": restriction,
        "closed": restriction == 0,
        "unfit": [
            {"length": v["code"], "reasons": v["fitness_reasons"]}
            for v in views
            if not v["fit"]
        ],
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = [v for v in list_lengths(store, on=on) if v["status"] == "active"]
    planned = store.all(
        "SELECT w.code, w.kind, w.planned_on, w.metres, w.sleepers,"
        " t.code AS length_code FROM track_works w"
        " JOIN track_lengths t ON t.id = w.length_id"
        " WHERE w.status = 'planned' ORDER BY w.planned_on, w.id"
    )
    return {
        "on": on.isoformat(),
        "inspection_overdue": [
            {"length": v["code"], "due_on": v["inspection_due_on"]}
            for v in views
            if v["inspection_overdue"]
        ],
        "never_inspected": [v["code"] for v in views if v["last_inspection"] is None],
        "reinspection_owed": [v["code"] for v in views if v["reinspection_owed"]],
        "open_defects": [
            {"length": v["code"], **d} for v in views for d in v["open_defects"]
        ],
        "overdue_defects": [
            {"length": v["code"], **d}
            for v in views
            for d in v["open_defects"]
            if d["overdue"]
        ],
        "closed_lengths": [v["code"] for v in views if v["closed"]],
        "planned_works": [
            {
                "code": r["code"],
                "length": r["length_code"],
                "kind": r["kind"],
                "metres": r["metres"],
                "sleepers": r["sleepers"],
                "planned_on": r["planned_on"],
            }
            for r in planned
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_lengths(store, on=on)
    by_profile: dict[str, int] = {}
    by_sleeper: dict[str, int] = {}
    for view in views:
        metres = int(view["length_m"])
        profile = str(view["rail_profile"])
        by_profile[profile] = by_profile.get(profile, 0) + metres
        sleeper = str(view["sleepers"])
        by_sleeper[sleeper] = by_sleeper.get(sleeper, 0) + metres
    works = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(metres), 0) AS metres,"
        " COALESCE(SUM(sleepers), 0) AS sleepers,"
        " COALESCE(SUM(cost_cents), 0) AS cost FROM track_works"
        " WHERE status = 'completed'"
    )
    remedied = store.one(
        "SELECT COUNT(*) AS n FROM track_defects WHERE status = 'remedied'"
    )
    metres = int(works["metres"]) if works else 0
    cost = int(works["cost"]) if works else 0
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "lengths": len(views),
        "total_metres": sum(int(v["length_m"]) for v in views),
        "metres_by_rail_profile": by_profile,
        "metres_by_sleeper": by_sleeper,
        "fit": sum(1 for v in views if v["fit"]),
        "oldest": (
            max(views, key=lambda v: int(v["age_years"]))["code"] if views else None
        ),
        "open_defects": due["open_defects"],
        "overdue_defects": due["overdue_defects"],
        "closed_lengths": due["closed_lengths"],
        "inspection_overdue": due["inspection_overdue"],
        "completed_works": int(works["n"]) if works else 0,
        "worked_metres": metres,
        "sleepers_replaced": int(works["sleepers"]) if works else 0,
        "works_cost_cents": cost,
        "cost_per_metre_cents": cost // metres if metres else 0,
        "remedied_defects": int(remedied["n"]) if remedied else 0,
    }
