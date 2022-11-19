"""Level crossings: where the railway meets the road.

Every crossing sits on a real section at a real milepost between
that section's stations.  A manned crossing names a keeper holding
the signalman competency in date; an automatic one answers for its
barriers and lights.  Faults are reported by category and severity:
a ``caution`` fault means trains pass at walking pace prepared to
stop, a ``stop`` fault means the crossing is not to be used until a
competent person clears it with a stated remedy, and only one open
fault per category per crossing can exist, so the book never holds
two live versions of the same failure.

Inspections run to an interval snapshotted at commissioning.  A
failed inspection closes the crossing on the record until a later
inspection passes it; the due list is the inspector's chase list,
and ``crossing check`` answers, for one section, every reason a
train should not simply run over its crossings today.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import normalize_code, require_int_range, require_text

KINDS = ("manned", "automatic", "footpath", "accommodation")
STATUSES = ("open", "closed", "removed")
FAULT_CATEGORIES = (
    "barriers",
    "lights",
    "telephone",
    "surface",
    "sightlines",
    "gates",
    "other",
)
SEVERITIES = ("caution", "stop")
RESULTS = ("pass", "pass_with_defects", "fail")
# Roles competent to clear a stop fault or pass a failed crossing.
COMPETENT_ROLES = ("signalman", "station_master")
DEFAULT_INTERVAL_DAYS = {
    "manned": 28,
    "automatic": 28,
    "footpath": 84,
    "accommodation": 84,
}


def get_crossing(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "crossings",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such crossing: {ref!r}")
    return row


def _competent(store: Store, person: dict[str, Any], on: date) -> bool:
    row = store.one(
        "SELECT 1 AS ok FROM competencies WHERE person_id = ?"
        " AND role IN ('signalman', 'station_master')"
        " AND expires_on >= ?",
        (person["id"], on.isoformat()),
    )
    return row is not None


def _require_competent(
    store: Store, person: dict[str, Any], on: date, what: str
) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['name']} is {person['status']}; {what}" " needs an active person"
        )
    if not _competent(store, person, on):
        raise ConflictError(
            f"{person['name']} holds no signalman or station-master"
            f" competency in date; {what} is not theirs to sign"
        )


def _fault_row(store: Store, fault_id: int) -> dict[str, Any]:
    row = store.one("SELECT * FROM crossing_faults WHERE id = ?", (fault_id,))
    if row is None:  # pragma: no cover - just inserted/loaded
        raise NotFoundError(f"no such crossing fault: {fault_id}")
    return row


def _open_faults(store: Store, crossing_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM crossing_faults WHERE crossing_id = ?"
        " AND status = 'open' ORDER BY reported_on, id",
        (crossing_id,),
    )


def _last_inspection(store: Store, crossing_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM crossing_inspections WHERE crossing_id = ?"
        " ORDER BY inspected_on DESC, id DESC",
        (crossing_id,),
    )


def _due_on(row: dict[str, Any], last: dict[str, Any] | None) -> date:
    base = (
        date.fromisoformat(str(last["inspected_on"]))
        if last is not None
        else date.fromisoformat(str(row["commissioned_on"]))
    )
    return base + timedelta(days=int(row["inspection_interval_days"]))


def _fault_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    crossing = get_crossing(store, int(row["crossing_id"]))
    cleared_by = None
    if row["cleared_by_id"] is not None:
        cleared_by = get_person(store, int(row["cleared_by_id"]))["code"]
    days_open = None
    if row["cleared_on"]:
        days_open = (
            date.fromisoformat(str(row["cleared_on"]))
            - date.fromisoformat(str(row["reported_on"]))
        ).days
    return {
        "id": row["id"],
        "code": row["code"],
        "crossing": crossing["code"],
        "category": row["category"],
        "severity": row["severity"],
        "status": row["status"],
        "description": row["description"],
        "reported_on": row["reported_on"],
        "cleared_on": row["cleared_on"] or None,
        "cleared_by": cleared_by,
        "remedy": row["remedy"] or None,
        "days_open": days_open,
    }


def _view(store: Store, row: dict[str, Any], on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    section = get_section(store, int(row["section_id"]))
    keeper = None
    if row["keeper_id"] is not None:
        keeper = get_person(store, int(row["keeper_id"]))["code"]
    faults = [_fault_view(store, f) for f in _open_faults(store, int(row["id"]))]
    last = _last_inspection(store, int(row["id"]))
    due = _due_on(row, last)
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "section": section["code"],
        "milepost_m": row["milepost_m"],
        "kind": row["kind"],
        "road_name": row["road_name"] or None,
        "status": row["status"],
        "keeper": keeper,
        "commissioned_on": row["commissioned_on"],
        "inspection_interval_days": row["inspection_interval_days"],
        "last_inspected_on": last["inspected_on"] if last else None,
        "last_result": last["result"] if last else None,
        "inspection_due_on": due.isoformat(),
        "inspection_overdue": row["status"] == "open" and due < on,
        "open_faults": faults,
        "stop_fault_open": any(f["severity"] == "stop" for f in faults),
        "closed_reason": row["closed_reason"] or None,
    }


def add_crossing(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    section_ref: str | int,
    milepost_m: int,
    kind: str = "automatic",
    road_name: str = "",
    keeper_ref: str | int | None = None,
    inspection_interval_days: int | None = None,
    commissioned_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="crossing code")
    name = require_text(name, what="crossing name")
    if kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    require_int_range(milepost_m, what="milepost_m", low=0, high=500_000)
    interval = inspection_interval_days or DEFAULT_INTERVAL_DAYS[kind]
    require_int_range(interval, what="inspection_interval_days", low=7, high=365)
    commissioned_on = commissioned_on or date.today()
    with store.write():
        section = get_section(store, section_ref)
        ends = [
            get_station(store, int(section["from_station_id"])),
            get_station(store, int(section["to_station_id"])),
        ]
        low = min(int(s["milepost_m"]) for s in ends)
        high = max(int(s["milepost_m"]) for s in ends)
        if not low <= milepost_m <= high:
            raise ValidationError(
                f"milepost {milepost_m}m is not on section"
                f" {section['code']} ({low}m to {high}m); a crossing"
                " stands where the road really crosses"
            )
        keeper = None
        if keeper_ref is not None:
            keeper = get_person(store, keeper_ref)
            _require_competent(store, keeper, commissioned_on, "keeping a crossing")
        if kind == "manned" and keeper is None:
            raise ValidationError(
                "a manned crossing names its keeper; nobody works"
                " the gates anonymously"
            )
        if kind != "manned" and keeper is not None:
            raise ValidationError(
                f"a {kind} crossing has no keeper; the keeper"
                " belongs to a manned crossing"
            )
        try:
            crossing_id = store.execute(
                "INSERT INTO crossings (code, name, section_id,"
                " milepost_m, kind, road_name, keeper_id,"
                " inspection_interval_days, commissioned_on,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    section["id"],
                    milepost_m,
                    kind,
                    road_name.strip(),
                    keeper["id"] if keeper else None,
                    interval,
                    commissioned_on.isoformat(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"crossing code {code} is already in use") from exc
        store.audit(
            actor,
            "crossing.add",
            "crossing",
            crossing_id,
            {"code": code, "section": section["code"], "kind": kind},
        )
        return _view(store, get_crossing(store, crossing_id))


def list_crossings(
    store: Store,
    *,
    section_ref: str | int | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    rows = store.all("SELECT * FROM crossings ORDER BY milepost_m, code")
    if section_ref is not None:
        section = get_section(store, section_ref)
        rows = [r for r in rows if int(r["section_id"]) == int(section["id"])]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_view(store, r, on) for r in rows]


def show_crossing(
    store: Store, ref: str | int, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_crossing(store, ref), on)


def report_fault(
    store: Store,
    actor: str | None,
    *,
    crossing_ref: str | int,
    category: str,
    severity: str,
    description: str,
    reported_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if category not in FAULT_CATEGORIES:
        raise ValidationError(f"category must be one of {', '.join(FAULT_CATEGORIES)}")
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {', '.join(SEVERITIES)}")
    description = require_text(description, what="fault description")
    reported_on = reported_on or date.today()
    with store.write():
        crossing = get_crossing(store, crossing_ref)
        if crossing["status"] != "open":
            raise ConflictError(
                f"crossing {crossing['code']} is {crossing['status']};"
                " faults are reported on crossings in use"
            )
        if reported_on.isoformat() < str(crossing["commissioned_on"]):
            raise ValidationError("the fault predates the crossing itself")
        code = next_code(store, "crossing_faults", "XFL")
        try:
            fault_id = store.execute(
                "INSERT INTO crossing_faults (code, crossing_id,"
                " category, severity, description, reported_on,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    crossing["id"],
                    category,
                    severity,
                    description,
                    reported_on.isoformat(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"crossing {crossing['code']} already has an open"
                f" {category} fault; update that one, do not open"
                " a second book on the same failure"
            ) from exc
        store.audit(
            actor,
            "crossing.fault",
            "crossing",
            int(crossing["id"]),
            {"code": code, "category": category, "severity": severity},
        )
        return _fault_view(store, _fault_row(store, fault_id))


def clear_fault(
    store: Store,
    actor: str | None,
    *,
    fault_ref: str | int,
    cleared_by_ref: str | int,
    remedy: str,
    cleared_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    remedy = require_text(remedy, what="remedy")
    cleared_on = cleared_on or date.today()
    with store.write():
        fault = lookup_code_or_id(
            store,
            "crossing_faults",
            "code",
            fault_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if fault is None:
            raise NotFoundError(f"no such crossing fault: {fault_ref!r}")
        if fault["status"] != "open":
            raise ConflictError(f"fault {fault['code']} is already {fault['status']}")
        if cleared_on.isoformat() < str(fault["reported_on"]):
            raise ValidationError("a fault cannot clear before it is reported")
        person = get_person(store, cleared_by_ref)
        if fault["severity"] == "stop":
            _require_competent(store, person, cleared_on, "clearing a stop fault")
        elif person["status"] != "active":
            raise ConflictError(
                f"{person['name']} is {person['status']}; clearing"
                " needs an active person"
            )
        store.execute(
            "UPDATE crossing_faults SET status = 'cleared',"
            " cleared_on = ?, cleared_by_id = ?, remedy = ?"
            " WHERE id = ?",
            (cleared_on.isoformat(), person["id"], remedy, fault["id"]),
        )
        store.audit(
            actor,
            "crossing.fault_clear",
            "crossing",
            int(fault["crossing_id"]),
            {"code": fault["code"], "cleared_by": person["code"]},
        )
        return _fault_view(store, _fault_row(store, int(fault["id"])))


def record_inspection(
    store: Store,
    actor: str | None,
    *,
    crossing_ref: str | int,
    inspector_ref: str | int,
    result: str,
    notes: str = "",
    inspected_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if result not in RESULTS:
        raise ValidationError(f"result must be one of {', '.join(RESULTS)}")
    if result != "pass" and not notes.strip():
        raise ValidationError(
            f"a {result} inspection says what was found; notes are" " the evidence"
        )
    inspected_on = inspected_on or date.today()
    with store.write():
        crossing = get_crossing(store, crossing_ref)
        if crossing["status"] == "removed":
            raise ConflictError(
                f"crossing {crossing['code']} is removed; there is"
                " nothing left to inspect"
            )
        if inspected_on.isoformat() < str(crossing["commissioned_on"]):
            raise ValidationError("the inspection predates the crossing")
        last = _last_inspection(store, int(crossing["id"]))
        if last is not None and inspected_on.isoformat() < str(last["inspected_on"]):
            raise ValidationError("inspections are recorded in the order they happen")
        inspector = get_person(store, inspector_ref)
        _require_competent(store, inspector, inspected_on, "inspecting a crossing")
        inspection_id = store.execute(
            "INSERT INTO crossing_inspections (crossing_id,"
            " inspector_id, inspected_on, result, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                crossing["id"],
                inspector["id"],
                inspected_on.isoformat(),
                result,
                notes.strip(),
                now_iso(),
            ),
        )
        if result == "fail" and crossing["status"] == "open":
            store.execute(
                "UPDATE crossings SET status = 'closed',"
                " closed_reason = ? WHERE id = ?",
                (
                    f"failed inspection {inspected_on.isoformat()}:"
                    f" {notes.strip()}",
                    crossing["id"],
                ),
            )
        elif (
            result == "pass"
            and crossing["status"] == "closed"
            and str(crossing["closed_reason"]).startswith("failed inspection")
        ):
            store.execute(
                "UPDATE crossings SET status = 'open',"
                " closed_reason = '' WHERE id = ?",
                (crossing["id"],),
            )
        store.audit(
            actor,
            "crossing.inspect",
            "crossing",
            int(crossing["id"]),
            {"result": result, "inspector": inspector["code"]},
        )
        view = _view(store, get_crossing(store, int(crossing["id"])), inspected_on)
        view["inspection_id"] = inspection_id
        view["result"] = result
        return view


def set_status(
    store: Store,
    actor: str | None,
    *,
    crossing_ref: str | int,
    status: str,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    on = on or date.today()
    with store.write():
        crossing = get_crossing(store, crossing_ref)
        current = str(crossing["status"])
        if current == "removed":
            raise ConflictError(
                f"crossing {crossing['code']} is removed; removal" " is final"
            )
        if status == current:
            raise ConflictError(f"crossing {crossing['code']} is already {status}")
        if status in ("closed", "removed"):
            reason = require_text(reason, what=f"{status} reason")
            if _open_faults(store, int(crossing["id"])) and status == "removed":
                raise ConflictError(
                    f"crossing {crossing['code']} has open faults;"
                    " clear the book before removing the crossing"
                )
        if status == "open":
            last = _last_inspection(store, int(crossing["id"]))
            if last is not None and last["result"] == "fail":
                raise ConflictError(
                    f"crossing {crossing['code']} failed its last"
                    " inspection; a passing inspection reopens it,"
                    " not a status change"
                )
            if any(
                f["severity"] == "stop"
                for f in _open_faults(store, int(crossing["id"]))
            ):
                raise ConflictError(
                    f"crossing {crossing['code']} has an open stop"
                    " fault; clear it before reopening"
                )
        store.execute(
            "UPDATE crossings SET status = ?, closed_reason = ?" " WHERE id = ?",
            (
                status,
                reason.strip() if status != "open" else "",
                crossing["id"],
            ),
        )
        store.audit(
            actor,
            f"crossing.{status}",
            "crossing",
            int(crossing["id"]),
            {"code": crossing["code"]},
        )
        return _view(store, get_crossing(store, int(crossing["id"])), on)


def due_inspections(store: Store, *, on: date | None = None) -> list[dict[str, Any]]:
    on = on or date.today()
    due = []
    for row in store.all("SELECT * FROM crossings WHERE status = 'open' ORDER BY code"):
        view = _view(store, row, on)
        if view["inspection_due_on"] <= on.isoformat():
            view["days_overdue"] = (
                on - date.fromisoformat(view["inspection_due_on"])
            ).days
            due.append(view)
    return sorted(due, key=lambda v: v["inspection_due_on"])


def section_check(
    store: Store, section_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Every reason trains should not simply run over a section."""
    on = on or date.today()
    section = get_section(store, section_ref)
    problems: list[str] = []
    views = list_crossings(store, section_ref=section["code"], on=on)
    for view in views:
        if view["status"] == "removed":
            continue
        if view["status"] == "closed":
            problems.append(
                f"{view['code']} {view['name']} is closed:" f" {view['closed_reason']}"
            )
        for fault in view["open_faults"]:
            problems.append(
                f"{view['code']} has an open {fault['severity']}"
                f" {fault['category']} fault ({fault['code']},"
                f" since {fault['reported_on']}):"
                f" {fault['description']}"
            )
        if view["inspection_overdue"]:
            problems.append(
                f"{view['code']} inspection was due" f" {view['inspection_due_on']}"
            )
    return {
        "section": section["code"],
        "on": on.isoformat(),
        "crossings": views,
        "problems": problems,
        "clear_to_run": not problems,
    }


def crossings_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    faults = store.all(
        "SELECT * FROM crossing_faults WHERE reported_on BETWEEN ? AND ?"
        " ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_category: dict[str, dict[str, Any]] = {}
    clear_days: list[int] = []
    for fault in faults:
        bucket = by_category.setdefault(
            str(fault["category"]),
            {"category": fault["category"], "faults": 0, "stop": 0, "still_open": 0},
        )
        bucket["faults"] += 1
        if fault["severity"] == "stop":
            bucket["stop"] += 1
        if fault["status"] == "open":
            bucket["still_open"] += 1
        else:
            clear_days.append(
                (
                    date.fromisoformat(str(fault["cleared_on"]))
                    - date.fromisoformat(str(fault["reported_on"]))
                ).days
            )
    inspections = store.all(
        "SELECT result, COUNT(*) AS n FROM crossing_inspections"
        " WHERE inspected_on BETWEEN ? AND ? GROUP BY result",
        (from_date.isoformat(), to_date.isoformat()),
    )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "crossings": len(list_crossings(store)),
        "open_crossings": len(list_crossings(store, status="open")),
        "faults_reported": len(faults),
        "stop_faults": sum(1 for f in faults if f["severity"] == "stop"),
        "still_open": sum(1 for f in faults if f["status"] == "open"),
        "average_clear_days": (
            round(sum(clear_days) / len(clear_days), 2) if clear_days else None
        ),
        "inspections": {str(r["result"]): int(r["n"]) for r in inspections},
        "overdue_inspections": len(due_inspections(store, on=to_date)),
        "by_category": sorted(by_category.values(), key=lambda b: b["category"]),
    }
