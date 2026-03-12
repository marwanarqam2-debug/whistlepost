"""Station adoption: the community group that keeps a station loved.

Heritage lines survive because a village adopts its station: a
named group with a lead volunteer takes on the flower beds, the
poster boards, the paintwork and the litter pick, and the railway
inspects what they keep.  This book records that arrangement --
one active group per station, so responsibility is never shared
into invisibility -- the tasks they commit to with due dates, the
hours they actually give when a task completes, and periodic
inspections scored by a named inspector.

The report answers the questions the arrangement raises: which
stations have no group, which tasks are overdue, how many hours
each group gave in a period, and which adopted stations have not
been inspected lately enough for the score to mean anything.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ConflictError, ValidationError
from .line import get_station
from .lookups import child_rows, person_code
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso
from .values import require_choice, require_int_range, require_text

GROUP_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}
TASK_KINDS = (
    "gardening",
    "cleaning",
    "painting",
    "posters",
    "litter",
    "planters",
    "inspection",
    "other",
)
TASK_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("done", "cancelled"),
    "done": (),
    "cancelled": (),
}
DEFAULT_STALE_INSPECTION_DAYS = 180


def get_group(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "adoption_groups", ref, "adoption group")


def get_task(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "adoption_tasks", ref, "adoption task")


def _group_view(store: Store, row: dict[str, Any], *, on: date) -> dict[str, Any]:
    tasks = child_rows(store, "adoption_tasks", "group_id", int(row["id"]), "id")
    inspections = child_rows(
        store, "adoption_inspections", "group_id", int(row["id"]), "on_date, id"
    )
    station = get_station(store, int(row["station_id"]))
    done = [t for t in tasks if t["status"] == "done"]
    overdue = [
        t
        for t in tasks
        if t["status"] == "planned" and str(t["due_on"]) < on.isoformat()
    ]
    latest = inspections[-1] if inspections else None
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "station": station["code"],
        "station_name": station["name"],
        "lead": person_code(store, row["lead_id"]),
        "status": row["status"],
        "started_on": row["started_on"],
        "ended_on": row["ended_on"],
        "tasks_planned": sum(1 for t in tasks if t["status"] == "planned"),
        "tasks_done": len(done),
        "tasks_overdue": len(overdue),
        "volunteer_minutes": sum(int(t["volunteer_minutes"]) for t in done),
        "volunteers": sum(int(t["volunteers"]) for t in done),
        "inspections": len(inspections),
        "latest_inspection": (
            {
                "on": latest["on_date"],
                "score": latest["score"],
                "inspector": person_code(store, latest["inspector_id"]),
            }
            if latest is not None
            else None
        ),
    }


def create_group(
    store: Store,
    actor: str | None,
    *,
    name: str,
    station_ref: str | int,
    lead_ref: str | int,
    started_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    started_on = started_on or date.today()
    name = require_text(name, what="group name", max_len=160)
    with store.write():
        station = get_station(store, station_ref)
        if station["status"] == "closed":
            raise ConflictError(
                f"station {station['code']} is closed; adoption is"
                " for stations passengers use"
            )
        lead = get_person(store, lead_ref)
        if lead["status"] != "active":
            raise ConflictError(
                f"lead {lead['code']} is {lead['status']};" " a group needs a live lead"
            )
        existing = store.one(
            "SELECT code FROM adoption_groups WHERE station_id = ?"
            " AND status IN ('active', 'paused')",
            (station["id"],),
        )
        if existing is not None:
            raise ConflictError(
                f"station {station['code']} is already adopted by"
                f" {existing['code']}; one group per station"
            )
        code = next_code(store, "adoption_groups", "ADOPT")
        group_id = store.execute(
            "INSERT INTO adoption_groups (code, name, station_id,"
            " lead_id, started_on, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                station["id"],
                lead["id"],
                started_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "adoption.group_create",
            "adoption_group",
            group_id,
            {"code": code, "station": station["code"]},
        )
        return _group_view(store, get_group(store, group_id), on=started_on)


def set_group_status(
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
        group = get_group(store, ref)
        check_transition("adoption group", str(group["status"]), status, GROUP_STATUSES)
        if status == "ended":
            open_tasks = [
                t
                for t in child_rows(
                    store, "adoption_tasks", "group_id", int(group["id"]), "id"
                )
                if t["status"] == "planned"
            ]
            if open_tasks:
                raise ConflictError(
                    f"group {group['code']} still has {len(open_tasks)}"
                    " planned task(s); finish or cancel them first"
                )
        store.execute(
            "UPDATE adoption_groups SET status = ?, ended_on = ?" " WHERE id = ?",
            (
                status,
                on.isoformat() if status == "ended" else group["ended_on"],
                group["id"],
            ),
        )
        store.audit(
            actor,
            f"adoption.{status}",
            "adoption_group",
            int(group["id"]),
            {"code": group["code"], "from": group["status"]},
        )
        return _group_view(store, get_group(store, int(group["id"])), on=on)


def add_task(
    store: Store,
    actor: str | None,
    group_ref: str | int,
    *,
    title: str,
    kind: str,
    due_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    title = require_text(title, what="task title", max_len=200)
    require_choice(kind, TASK_KINDS, "task kind")
    with store.write():
        group = get_group(store, group_ref)
        if group["status"] != "active":
            raise ConflictError(
                f"group {group['code']} is {group['status']};"
                " tasks belong to an active group"
            )
        code = next_code(store, "adoption_tasks", "ADOT")
        task_id = store.execute(
            "INSERT INTO adoption_tasks (code, group_id, title, kind,"
            " due_on, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (code, group["id"], title, kind, due_on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "adoption.task_add",
            "adoption_task",
            task_id,
            {"code": code, "group": group["code"], "kind": kind},
        )
        return _task_view(store, get_task(store, task_id), on=on)


def _task_view(store: Store, row: dict[str, Any], *, on: date) -> dict[str, Any]:
    group = get_group(store, int(row["group_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "group": group["code"],
        "title": row["title"],
        "kind": row["kind"],
        "due_on": row["due_on"],
        "status": row["status"],
        "completed_on": row["completed_on"],
        "volunteers": row["volunteers"],
        "volunteer_minutes": row["volunteer_minutes"],
        "overdue": bool(
            row["status"] == "planned" and str(row["due_on"]) < on.isoformat()
        ),
    }


def complete_task(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    volunteers: int,
    volunteer_minutes: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(volunteers, what="volunteers", low=1, high=500)
    require_int_range(volunteer_minutes, what="volunteer minutes", low=1, high=100_000)
    with store.write():
        task = get_task(store, ref)
        check_transition("adoption task", str(task["status"]), "done", TASK_STATUSES)
        store.execute(
            "UPDATE adoption_tasks SET status = 'done', completed_on = ?,"
            " volunteers = ?, volunteer_minutes = ? WHERE id = ?",
            (on.isoformat(), volunteers, volunteer_minutes, task["id"]),
        )
        store.audit(
            actor,
            "adoption.task_done",
            "adoption_task",
            int(task["id"]),
            {"code": task["code"], "volunteers": volunteers},
        )
        return _task_view(store, get_task(store, int(task["id"])), on=on)


def cancel_task(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        task = get_task(store, ref)
        check_transition(
            "adoption task", str(task["status"]), "cancelled", TASK_STATUSES
        )
        store.execute(
            "UPDATE adoption_tasks SET status = 'cancelled' WHERE id = ?",
            (task["id"],),
        )
        store.audit(
            actor,
            "adoption.task_cancel",
            "adoption_task",
            int(task["id"]),
            {"code": task["code"]},
        )
        return _task_view(store, get_task(store, int(task["id"])), on=on)


def record_inspection(
    store: Store,
    actor: str | None,
    group_ref: str | int,
    *,
    inspector_ref: str | int,
    score: int,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(score, what="inspection score", low=1, high=5)
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    with store.write():
        group = get_group(store, group_ref)
        if group["status"] == "ended":
            raise ConflictError(f"group {group['code']} has ended")
        inspector = get_person(store, inspector_ref)
        if int(inspector["id"]) == int(group["lead_id"]):
            raise ConflictError(
                "the group lead cannot inspect their own station;"
                " inspections are independent"
            )
        inspection_id = store.execute(
            "INSERT INTO adoption_inspections (group_id, inspector_id,"
            " on_date, score, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (group["id"], inspector["id"], on.isoformat(), score, notes, now_iso()),
        )
        store.audit(
            actor,
            "adoption.inspection",
            "adoption_group",
            int(group["id"]),
            {"code": group["code"], "score": score, "id": inspection_id},
        )
        return _group_view(store, get_group(store, int(group["id"])), on=on)


def list_groups(
    store: Store,
    *,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None and status not in GROUP_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(GROUP_STATUSES)}")
    sql = "SELECT * FROM adoption_groups"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY started_on, id"
    return [_group_view(store, row, on=on) for row in store.all(sql, params)]


def adoption_report(
    store: Store,
    *,
    on: date | None = None,
    stale_inspection_days: int = DEFAULT_STALE_INSPECTION_DAYS,
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(
        stale_inspection_days, what="stale inspection days", low=1, high=730
    )
    groups = list_groups(store, on=on)
    live = [g for g in groups if g["status"] in ("active", "paused")]
    adopted_ids = {
        int(row["station_id"])
        for row in store.all(
            "SELECT station_id FROM adoption_groups"
            " WHERE status IN ('active', 'paused')"
        )
    }
    stations = store.all(
        "SELECT * FROM stations WHERE status != 'closed' ORDER BY milepost_m"
    )
    unadopted = [str(s["code"]) for s in stations if int(s["id"]) not in adopted_ids]
    stale_before = (on - timedelta(days=stale_inspection_days)).isoformat()
    stale = [
        g["code"]
        for g in live
        if g["latest_inspection"] is None
        or str(g["latest_inspection"]["on"]) < stale_before
    ]
    overdue_tasks = []
    group_codes = {int(g["id"]): str(g["code"]) for g in groups}
    for task in store.all(
        "SELECT * FROM adoption_tasks WHERE status = 'planned'"
        " AND due_on < ? ORDER BY due_on, id",
        (on.isoformat(),),
    ):
        overdue_tasks.append(
            {
                "code": task["code"],
                "group": group_codes.get(int(task["group_id"])),
                "title": task["title"],
                "due_on": task["due_on"],
            }
        )
    return {
        "on": on.isoformat(),
        "groups": groups,
        "live_groups": len(live),
        "stations": len(stations),
        "unadopted_stations": unadopted,
        "overdue_tasks": overdue_tasks,
        "stale_inspections": stale,
        "total_volunteer_minutes": sum(int(g["volunteer_minutes"]) for g in groups),
    }
