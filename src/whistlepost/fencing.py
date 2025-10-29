"""Boundary fencing: the runs that keep people and livestock off the line.

A boundary run stands on one side of a section between two
mileposts, or around a station with a stated length, and two runs
may not claim the same ground on the same side of a section.  What
lies beyond the fence sets the clock: a run with livestock in the
next field or a public footpath along it is walked quarterly, an
ordinary run half-yearly, and a hedge -- which mostly looks after
itself -- yearly.

Inspections count rather than opine: gaps, broken posts and whether
the gate was found secure.  The verdict is derived, and the same gap
is a different finding depending on what is on the other side: a gap
beside livestock fails the run, a gap beside an empty field is an
advisory.  A failing inspection raises a breach at once.

Breaches reported between inspections -- a fallen tree, vandalism,
livestock through the fence -- carry a severity with a due date
derived from it, may tie to the incident they caused, and are
closed in two honest stages: a temporary repair that makes the
boundary safe today, then a permanent repair with its cost.  A
breach is not closed by the temporary fix; it is only no longer an
emergency, and the book says so.

Renewal is planned by the metre against a run, never more metres
than the run has, by a named lead or a contractor; completing it
records the cost per metre and restarts the run's age, so the report
can say which boundaries are old, which are breached, and what a
metre of fence actually costs this railway.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .incidents import get_incident
from .line import get_section, get_station
from .lookups import rows_by_id
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import normalize_code, require_int_range, require_text

KINDS = ("post_and_wire", "stock_fence", "palisade", "chain_link", "hedge", "wall")
SIDES = ("up", "down")
STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("removed",),
    "removed": (),
}
BREACH_KINDS = (
    "gap",
    "gate_open",
    "fallen_tree",
    "vandalism",
    "livestock_escape",
    "trespass_damage",
    "other",
)
SEVERITIES = ("minor", "major", "critical")
BREACH_DUE_DAYS = {"minor": 90, "major": 14, "critical": 1}
RENEWAL_KINDS = ("renewal", "repair", "gate_replacement", "hedge_laying", "other")


def get_run(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "boundary_runs", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such boundary run: {ref!r}")
    return row


def inspection_interval_days(row: dict[str, Any]) -> int:
    """What lies beyond the fence sets how often it is walked."""
    if row["livestock_adjacent"] or row["public_footpath"]:
        return 90
    if row["kind"] == "hedge":
        return 365
    return 182


def _verdict(
    row: dict[str, Any], gaps: int, broken_posts: int, gate_secure: bool
) -> str:
    exposed = bool(row["livestock_adjacent"] or row["public_footpath"])
    if gaps >= 3 or (gaps > 0 and row["livestock_adjacent"]):
        return "fail"
    if not gate_secure and exposed and row["has_gate"]:
        return "fail"
    if gaps > 0 or broken_posts >= 5 or (row["has_gate"] and not gate_secure):
        return "advisory"
    return "pass"


def _last_inspection(store: Store, run_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT i.*, p.code AS inspector_code FROM boundary_inspections i"  # noqa: S608
        " JOIN people p ON p.id = i.inspector_id"
        " WHERE i.run_id = ? ORDER BY i.on_date DESC, i.id DESC",
        (run_id,),
    )


def _open_breaches(store: Store, run_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT b.*, p.code AS reported_by_code, i.code AS incident_code"  # noqa: S608
        " FROM boundary_breaches b"
        " JOIN people p ON p.id = b.reported_by_id"
        " LEFT JOIN incidents i ON i.id = b.incident_id"
        " WHERE b.run_id = ? AND b.status != 'repaired'"
        " ORDER BY b.due_on, b.id",
        (run_id,),
    )


def _breach_view(row: dict[str, Any], on: date) -> dict[str, Any]:
    return {
        "code": row["code"],
        "kind": row["kind"],
        "severity": row["severity"],
        "description": row["description"],
        "reported_on": row["reported_on"],
        "reported_by": row["reported_by_code"],
        "incident": row["incident_code"],
        "due_on": row["due_on"],
        "overdue": str(row["due_on"]) < on.isoformat(),
        "status": row["status"],
        "temporary_repair_on": row["temporary_repair_on"],
    }


def _view(
    store: Store,
    row: dict[str, Any],
    on: date,
    prefetched: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # ``prefetched`` carries the place, last inspection, open breaches
    # and renewal totals _views resolved for a whole list at once;
    # without it the single-run view fetches its own, as before.
    if prefetched is not None:
        place = str(prefetched["place"])
        length_m = int(prefetched["length_m"])
        inspection = prefetched["inspection"]
    elif row["section_id"] is not None:
        place = f"section {get_section(store, int(row['section_id']))['code']}"
        length_m = int(row["to_m"]) - int(row["from_m"])
        inspection = _last_inspection(store, int(row["id"]))
    else:
        place = f"station {get_station(store, int(row['station_id']))['code']}"
        length_m = int(row["length_m"])
        inspection = _last_inspection(store, int(row["id"]))
    interval = inspection_interval_days(row)
    base = (
        date.fromisoformat(str(inspection["on_date"]))
        if inspection
        else date.fromisoformat(str(row["registered_on"]))
    )
    due_on = base + timedelta(days=interval)
    if prefetched is not None:
        breaches = prefetched["breaches"]
        renewal = prefetched["renewal"]
    else:
        breaches = _open_breaches(store, int(row["id"]))
        renewal = store.one(
            "SELECT MAX(completed_on) AS done,"
            " COALESCE(SUM(metres), 0) AS metres,"
            " COALESCE(SUM(cost_cents), 0) AS cost FROM boundary_renewals"
            " WHERE run_id = ? AND status = 'completed'",
            (row["id"],),
        )
    unrepaired = [b for b in breaches if b["status"] == "open"]
    reasons: list[str] = []
    if row["status"] != "active":
        reasons.append(f"run is {row['status']}")
    if inspection is None:
        reasons.append("never inspected")
    elif inspection["verdict"] == "fail":
        reasons.append(f"last inspection {inspection['code']} failed")
    elif due_on < on:
        reasons.append(f"inspection fell due {due_on.isoformat()}")
    if unrepaired:
        reasons.append(
            f"open {unrepaired[0]['severity']} breach {unrepaired[0]['code']}"
            " with no temporary repair"
        )
    elif breaches:
        reasons.append(f"breach {breaches[0]['code']} awaiting permanent repair")
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "place": place,
        "from_m": row["from_m"],
        "to_m": row["to_m"],
        "side": row["side"],
        "length_m": length_m,
        "height_cm": row["height_cm"],
        "has_gate": bool(row["has_gate"]),
        "livestock_adjacent": bool(row["livestock_adjacent"]),
        "public_footpath": bool(row["public_footpath"]),
        "status": row["status"],
        "registered_on": row["registered_on"],
        "inspection_interval_days": interval,
        "last_inspection": (
            {
                "code": inspection["code"],
                "on": inspection["on_date"],
                "inspector": inspection["inspector_code"],
                "gaps": inspection["gaps"],
                "broken_posts": inspection["broken_posts"],
                "verdict": inspection["verdict"],
            }
            if inspection
            else None
        ),
        "inspection_due_on": due_on.isoformat(),
        "inspection_overdue": row["status"] == "active" and due_on < on,
        "open_breaches": [_breach_view(b, on) for b in breaches],
        "last_renewed_on": renewal["done"] if renewal else None,
        "renewed_metres": int(renewal["metres"]) if renewal else 0,
        "renewal_cost_cents": int(renewal["cost"]) if renewal else 0,
        "secure": not reasons,
        "security_reasons": reasons,
    }


def _views(store: Store, rows: list[dict[str, Any]], on: date) -> list[dict[str, Any]]:
    """Views for many runs with a constant number of queries.

    Each run's view needs its place, last inspection, open breaches
    and renewal totals; resolving those per run made the list (and
    the report built on it) four-plus queries per boundary.  Here
    every ingredient is fetched for the whole list in one query and
    grouped in memory, so the payload is identical at any size.
    """
    if not rows:
        return []
    run_ids = [int(r["id"]) for r in rows]
    marks = ", ".join("?" for _ in run_ids)
    params = tuple(run_ids)
    sections = rows_by_id(
        store,
        "sections",
        [int(r["section_id"]) for r in rows if r["section_id"] is not None],
    )
    stations = rows_by_id(
        store,
        "stations",
        [int(r["station_id"]) for r in rows if r["station_id"] is not None],
    )
    inspections: dict[int, dict[str, Any]] = {}
    for insp in store.all(
        "SELECT i.*, p.code AS inspector_code FROM boundary_inspections i"  # noqa: S608
        " JOIN people p ON p.id = i.inspector_id"
        f" WHERE i.run_id IN ({marks})"
        " ORDER BY i.run_id, i.on_date DESC, i.id DESC",
        params,
    ):
        inspections.setdefault(int(insp["run_id"]), insp)
    breaches: dict[int, list[dict[str, Any]]] = {}
    for breach in store.all(
        "SELECT b.*, p.code AS reported_by_code, i.code AS incident_code"  # noqa: S608
        " FROM boundary_breaches b"
        " JOIN people p ON p.id = b.reported_by_id"
        " LEFT JOIN incidents i ON i.id = b.incident_id"
        f" WHERE b.run_id IN ({marks}) AND b.status != 'repaired'"
        " ORDER BY b.run_id, b.due_on, b.id",
        params,
    ):
        breaches.setdefault(int(breach["run_id"]), []).append(breach)
    renewals = {
        int(r["run_id"]): r
        for r in store.all(
            "SELECT run_id, MAX(completed_on) AS done,"  # noqa: S608
            " COALESCE(SUM(metres), 0) AS metres,"
            " COALESCE(SUM(cost_cents), 0) AS cost FROM boundary_renewals"
            f" WHERE run_id IN ({marks}) AND status = 'completed'"
            " GROUP BY run_id",
            params,
        )
    }
    views = []
    for row in rows:
        if row["section_id"] is not None:
            place = f"section {sections[int(row['section_id'])]['code']}"
            length_m = int(row["to_m"]) - int(row["from_m"])
        else:
            place = f"station {stations[int(row['station_id'])]['code']}"
            length_m = int(row["length_m"])
        views.append(
            _view(
                store,
                row,
                on,
                {
                    "place": place,
                    "length_m": length_m,
                    "inspection": inspections.get(int(row["id"])),
                    "breaches": breaches.get(int(row["id"]), []),
                    "renewal": renewals.get(int(row["id"])),
                },
            )
        )
    return views


def add_run(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    kind: str,
    section_ref: str | int | None = None,
    station_ref: str | int | None = None,
    from_m: int | None = None,
    to_m: int | None = None,
    side: str | None = None,
    length_m: int | None = None,
    height_cm: int = 120,
    has_gate: bool = False,
    livestock_adjacent: bool = False,
    public_footpath: bool = False,
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="boundary run code")
    name = require_text(name, what="boundary run name", max_len=120)
    if kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    if (section_ref is None) == (station_ref is None):
        raise ValidationError("name exactly one of a section or a station")
    require_int_range(height_cm, what="height", low=30, high=400)
    if kind == "stock_fence" and not livestock_adjacent:
        raise ValidationError("a stock fence exists because livestock is beyond it")
    registered_on = registered_on or date.today()
    with store.write():
        section_id = station_id = None
        if section_ref is not None:
            if from_m is None or to_m is None or side is None:
                raise ValidationError("a section run needs from, to and side")
            if side not in SIDES:
                raise ValidationError(f"side must be one of {', '.join(SIDES)}")
            if to_m <= from_m:
                raise ValidationError("a run goes from a lower to a higher milepost")
            section = get_section(store, section_ref)
            ends = [
                get_station(store, int(section["from_station_id"])),
                get_station(store, int(section["to_station_id"])),
            ]
            low = min(int(s["milepost_m"]) for s in ends)
            high = max(int(s["milepost_m"]) for s in ends)
            if from_m < low or to_m > high:
                raise ConflictError(
                    f"run {from_m}-{to_m}m is not on section"
                    f" {section['code']} ({low}-{high}m)"
                )
            clash = store.one(
                "SELECT code FROM boundary_runs WHERE section_id = ?"
                " AND side = ? AND status = 'active'"
                " AND from_m < ? AND to_m > ?",
                (section["id"], side, to_m, from_m),
            )
            if clash:
                raise ConflictError(
                    f"ground {from_m}-{to_m}m on the {side} side is already"
                    f" boundary run {clash['code']}"
                )
            section_id = int(section["id"])
            length_m = to_m - from_m
        else:
            if length_m is None:
                raise ValidationError("a station run needs its length in metres")
            require_int_range(length_m, what="length", low=1, high=100_000)
            station = get_station(store, station_ref)  # type: ignore[arg-type]
            station_id = int(station["id"])
            from_m = to_m = None
            side = None
        if store.one("SELECT id FROM boundary_runs WHERE code = ?", (code,)):
            raise ConflictError(f"boundary run {code} already exists")
        run_id = store.execute(
            "INSERT INTO boundary_runs (code, name, kind, section_id,"
            " station_id, from_m, to_m, side, length_m, height_cm,"
            " has_gate, livestock_adjacent, public_footpath, status,"
            " registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                kind,
                section_id,
                station_id,
                from_m,
                to_m,
                side,
                length_m,
                height_cm,
                int(has_gate),
                int(livestock_adjacent),
                int(public_footpath),
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "fencing.run.add",
            "boundary_run",
            run_id,
            {"code": code, "kind": kind},
        )
        return _view(store, get_run(store, run_id), registered_on)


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
        row = get_run(store, ref)
        check_transition("boundary run", str(row["status"]), status, STATUSES)
        breaches = _open_breaches(store, int(row["id"]))
        if breaches:
            raise ConflictError(
                f"{row['code']} has unrepaired breach {breaches[0]['code']};"
                " repair it before removing the run"
            )
        store.execute(
            "UPDATE boundary_runs SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "fencing.run.status",
            "boundary_run",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_run(store, int(row["id"])), on)


def _insert_breach(
    store: Store,
    run: dict[str, Any],
    *,
    kind: str,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    incident_id: int | None = None,
) -> str:
    code = next_code(store, "boundary_breaches", "FBR")
    due = on + timedelta(days=BREACH_DUE_DAYS[severity])
    store.execute(
        "INSERT INTO boundary_breaches (code, run_id, incident_id,"
        " reported_by_id, kind, severity, description, reported_on,"
        " due_on, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (
            code,
            run["id"],
            incident_id,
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
    gaps: int = 0,
    broken_posts: int = 0,
    gate_secure: bool = True,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(gaps, what="gaps", low=0, high=10_000)
    require_int_range(broken_posts, what="broken posts", low=0, high=10_000)
    with store.write():
        row = get_run(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"{row['code']} is {row['status']}")
        if on < date.fromisoformat(str(row["registered_on"])):
            raise ValidationError("an inspection cannot predate registration")
        if not gate_secure and not row["has_gate"]:
            raise ValidationError(f"{row['code']} has no gate to find insecure")
        inspector = get_person(store, inspector_ref)
        if inspector["status"] != "active":
            raise ConflictError(f"inspector {inspector['code']} is not active")
        verdict = _verdict(row, gaps, broken_posts, gate_secure)
        if verdict == "fail":
            note = require_text(note, what="failure note", max_len=300)
        code = next_code(store, "boundary_inspections", "FIN")
        store.execute(
            "INSERT INTO boundary_inspections (code, run_id, inspector_id,"
            " on_date, gaps, broken_posts, gate_secure, verdict, note,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                inspector["id"],
                on.isoformat(),
                gaps,
                broken_posts,
                int(gate_secure),
                verdict,
                note.strip()[:300],
                now_iso(),
            ),
        )
        breach_code = None
        if verdict == "fail":
            breach_code = _insert_breach(
                store,
                row,
                kind="gap" if gaps else "gate_open",
                severity="critical" if row["livestock_adjacent"] else "major",
                description=f"Failed inspection {code}: {note}",
                reported_by_id=int(inspector["id"]),
                on=on,
            )
        store.audit(
            actor,
            "fencing.inspection",
            "boundary_run",
            int(row["id"]),
            {
                "code": row["code"],
                "inspection": code,
                "verdict": verdict,
                "breach": breach_code,
            },
        )
        view = _view(store, get_run(store, int(row["id"])), on)
        view["inspection"] = {
            "code": code,
            "verdict": verdict,
            "breach": breach_code,
            "on": on.isoformat(),
        }
        return view


def report_breach(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    severity: str,
    description: str,
    reported_by_ref: str | int,
    on: date | None = None,
    incident_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if kind not in BREACH_KINDS:
        raise ValidationError(f"breach kind must be one of {', '.join(BREACH_KINDS)}")
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {', '.join(SEVERITIES)}")
    description = require_text(description, what="breach description", max_len=300)
    with store.write():
        row = get_run(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"{row['code']} is {row['status']}")
        if kind == "livestock_escape" and not row["livestock_adjacent"]:
            raise ConflictError(
                f"no livestock is kept beyond {row['code']};"
                " nothing could have escaped through it"
            )
        if kind == "gate_open" and not row["has_gate"]:
            raise ConflictError(f"{row['code']} has no gate")
        reporter = get_person(store, reported_by_ref)
        if reporter["status"] != "active":
            raise ConflictError(f"reporter {reporter['code']} is not active")
        incident_id = None
        if incident_ref is not None:
            incident = get_incident(store, incident_ref)
            if (
                incident["section_id"] is not None
                and row["section_id"] is not None
                and int(incident["section_id"]) != int(row["section_id"])
            ):
                raise ConflictError(
                    f"incident {incident['code']} happened on another section"
                )
            incident_id = int(incident["id"])
        code = _insert_breach(
            store,
            row,
            kind=kind,
            severity=severity,
            description=description,
            reported_by_id=int(reporter["id"]),
            on=on,
            incident_id=incident_id,
        )
        store.audit(
            actor,
            "fencing.breach",
            "boundary_run",
            int(row["id"]),
            {"code": row["code"], "breach": code, "severity": severity},
        )
        view = _view(store, get_run(store, int(row["id"])), on)
        view["breach"] = {"code": code, "kind": kind, "severity": severity}
        return view


def _get_breach(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "boundary_breaches",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such boundary breach: {ref!r}")
    return row


def temporary_repair(
    store: Store,
    actor: str | None,
    breach_ref: str | int,
    *,
    repaired_by_ref: str | int,
    note: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    note = require_text(note, what="temporary repair note", max_len=300)
    with store.write():
        breach = _get_breach(store, breach_ref)
        if breach["status"] != "open":
            raise ConflictError(f"breach {breach['code']} is {breach['status']}")
        if on < date.fromisoformat(str(breach["reported_on"])):
            raise ValidationError("a repair cannot predate the breach")
        person = get_person(store, repaired_by_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is not active")
        store.execute(
            "UPDATE boundary_breaches SET status = 'temporarily_repaired',"
            " temporary_repair_on = ?, temporary_repair_by_id = ?,"
            " temporary_repair_note = ? WHERE id = ?",
            (on.isoformat(), person["id"], note, breach["id"]),
        )
        store.audit(
            actor,
            "fencing.breach.temporary",
            "boundary_run",
            int(breach["run_id"]),
            {"breach": breach["code"]},
        )
        view = _view(store, get_run(store, int(breach["run_id"])), on)
        view["breach"] = {"code": breach["code"], "status": "temporarily_repaired"}
        return view


def permanent_repair(
    store: Store,
    actor: str | None,
    breach_ref: str | int,
    *,
    repaired_by_ref: str | int,
    cost_cents: int = 0,
    note: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(cost_cents, what="cost", low=0, high=10**12)
    note = require_text(note, what="repair note", max_len=300)
    with store.write():
        breach = _get_breach(store, breach_ref)
        if breach["status"] == "repaired":
            raise ConflictError(f"breach {breach['code']} is already repaired")
        earliest = breach["temporary_repair_on"] or breach["reported_on"]
        if on < date.fromisoformat(str(earliest)):
            raise ValidationError("a repair cannot predate the breach")
        person = get_person(store, repaired_by_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is not active")
        store.execute(
            "UPDATE boundary_breaches SET status = 'repaired',"
            " repaired_on = ?, repaired_by_id = ?, repair_cost_cents = ?,"
            " repair_note = ? WHERE id = ?",
            (on.isoformat(), person["id"], cost_cents, note, breach["id"]),
        )
        store.audit(
            actor,
            "fencing.breach.repair",
            "boundary_run",
            int(breach["run_id"]),
            {"breach": breach["code"], "cost_cents": cost_cents},
        )
        view = _view(store, get_run(store, int(breach["run_id"])), on)
        view["breach"] = {
            "code": breach["code"],
            "status": "repaired",
            "cost_cents": cost_cents,
            "days_open": (on - date.fromisoformat(str(breach["reported_on"]))).days,
        }
        return view


def plan_renewal(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    metres: int,
    description: str,
    planned_on: date,
    lead_ref: str | int | None = None,
    contractor: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in RENEWAL_KINDS:
        raise ValidationError(f"renewal kind must be one of {', '.join(RENEWAL_KINDS)}")
    description = require_text(description, what="renewal description", max_len=300)
    require_int_range(metres, what="metres", low=1, high=100_000)
    contractor = contractor.strip()[:120]
    if (lead_ref is None) == (contractor == ""):
        raise ValidationError("name exactly one of a lead or a contractor")
    with store.write():
        row = get_run(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"{row['code']} is {row['status']}")
        if kind == "hedge_laying" and row["kind"] != "hedge":
            raise ConflictError(f"{row['code']} is a {row['kind']}, not a hedge")
        if kind == "gate_replacement" and not row["has_gate"]:
            raise ConflictError(f"{row['code']} has no gate to replace")
        view = _view(store, row, planned_on)
        if metres > int(view["length_m"]):
            raise ConflictError(
                f"{row['code']} is {view['length_m']}m long;"
                f" {metres}m cannot be renewed on it"
            )
        lead_id = None
        if lead_ref is not None:
            lead = get_person(store, lead_ref)
            if lead["status"] != "active":
                raise ConflictError(f"lead {lead['code']} is not active")
            lead_id = int(lead["id"])
        code = next_code(store, "boundary_renewals", "FRN")
        store.execute(
            "INSERT INTO boundary_renewals (code, run_id, lead_id,"
            " contractor, kind, metres, description, planned_on, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?)",
            (
                code,
                row["id"],
                lead_id,
                contractor,
                kind,
                metres,
                description,
                planned_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "fencing.renewal.plan",
            "boundary_run",
            int(row["id"]),
            {"code": row["code"], "renewal": code, "metres": metres},
        )
        view["renewal"] = {
            "code": code,
            "kind": kind,
            "metres": metres,
            "planned_on": planned_on.isoformat(),
        }
        return view


def complete_renewal(
    store: Store,
    actor: str | None,
    renewal_ref: str | int,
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
        renewal = lookup_code_or_id(
            store,
            "boundary_renewals",
            "code",
            renewal_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if renewal is None:
            raise NotFoundError(f"no such boundary renewal: {renewal_ref!r}")
        if renewal["status"] != "planned":
            raise ConflictError(f"renewal {renewal['code']} is {renewal['status']}")
        if on < date.fromisoformat(str(renewal["planned_on"])):
            raise ValidationError("work cannot complete before it was planned")
        person = get_person(store, completed_by_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is not active")
        store.execute(
            "UPDATE boundary_renewals SET status = 'completed',"
            " completed_on = ?, completed_by_id = ?, cost_cents = ?,"
            " outcome_note = ? WHERE id = ?",
            (on.isoformat(), person["id"], cost_cents, outcome_note, renewal["id"]),
        )
        store.audit(
            actor,
            "fencing.renewal.complete",
            "boundary_run",
            int(renewal["run_id"]),
            {"renewal": renewal["code"], "cost_cents": cost_cents},
        )
        view = _view(store, get_run(store, int(renewal["run_id"])), on)
        metres = int(renewal["metres"])
        view["renewal"] = {
            "code": renewal["code"],
            "status": "completed",
            "metres": metres,
            "cost_cents": cost_cents,
            "cost_per_metre_cents": cost_cents // metres if metres else 0,
        }
        return view


def list_runs(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    section_ref: str | int | None = None,
    station_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if kind is not None and kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    sql = "SELECT * FROM boundary_runs WHERE 1 = 1"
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
    if station_ref is not None:
        sql += " AND station_id = ?"
        params.append(get_station(store, station_ref)["id"])
    sql += " ORDER BY COALESCE(from_m, 0), code"
    return _views(store, store.all(sql, tuple(params)), on)


def show_run(store: Store, ref: str | int, *, on: date | None = None) -> dict[str, Any]:
    return _view(store, get_run(store, ref), on or date.today())


def section_integrity(
    store: Store, section_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Whether a section's boundary would keep anything out, or in."""
    on = on or date.today()
    section = get_section(store, section_ref)
    views = [
        v
        for v in list_runs(store, section_ref=section["id"], on=on)
        if v["status"] == "active"
    ]
    insecure = [v for v in views if not v["secure"]]
    return {
        "section": section["code"],
        "on": on.isoformat(),
        "runs": [v["code"] for v in views],
        "boundary_length_m": sum(int(v["length_m"]) for v in views),
        "secure": not insecure,
        "insecure": [
            {"run": v["code"], "reasons": v["security_reasons"]} for v in insecure
        ],
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = [v for v in list_runs(store, on=on) if v["status"] == "active"]
    planned = store.all(
        "SELECT r.code, r.planned_on, r.metres, b.code AS run_code"
        " FROM boundary_renewals r JOIN boundary_runs b ON b.id = r.run_id"
        " WHERE r.status = 'planned' ORDER BY r.planned_on, r.id"
    )
    return {
        "on": on.isoformat(),
        "inspection_overdue": [
            {"run": v["code"], "due_on": v["inspection_due_on"]}
            for v in views
            if v["inspection_overdue"]
        ],
        "never_inspected": [v["code"] for v in views if v["last_inspection"] is None],
        "open_breaches": [
            {"run": v["code"], **b} for v in views for b in v["open_breaches"]
        ],
        "overdue_breaches": [
            {"run": v["code"], **b}
            for v in views
            for b in v["open_breaches"]
            if b["overdue"]
        ],
        "awaiting_permanent_repair": [
            {"run": v["code"], **b}
            for v in views
            for b in v["open_breaches"]
            if b["status"] == "temporarily_repaired"
        ],
        "planned_renewals": [
            {
                "code": r["code"],
                "run": r["run_code"],
                "metres": r["metres"],
                "planned_on": r["planned_on"],
            }
            for r in planned
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_runs(store, on=on)
    by_kind: dict[str, int] = {}
    for view in views:
        kind = str(view["kind"])
        by_kind[kind] = by_kind.get(kind, 0) + 1
    renewals = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(metres), 0) AS metres,"
        " COALESCE(SUM(cost_cents), 0) AS cost FROM boundary_renewals"
        " WHERE status = 'completed'"
    )
    repairs = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(repair_cost_cents), 0) AS cost"
        " FROM boundary_breaches WHERE status = 'repaired'"
    )
    metres = int(renewals["metres"]) if renewals else 0
    cost = int(renewals["cost"]) if renewals else 0
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "runs": len(views),
        "by_kind": by_kind,
        "total_length_m": sum(int(v["length_m"]) for v in views),
        "secure": sum(1 for v in views if v["secure"]),
        "livestock_runs": [v["code"] for v in views if v["livestock_adjacent"]],
        "open_breaches": due["open_breaches"],
        "overdue_breaches": due["overdue_breaches"],
        "inspection_overdue": due["inspection_overdue"],
        "completed_renewals": int(renewals["n"]) if renewals else 0,
        "renewed_metres": metres,
        "renewal_cost_cents": cost,
        "cost_per_metre_cents": cost // metres if metres else 0,
        "repaired_breaches": int(repairs["n"]) if repairs else 0,
        "repair_cost_cents": int(repairs["cost"]) if repairs else 0,
    }
