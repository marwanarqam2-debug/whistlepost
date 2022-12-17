"""Steamings and boiler washouts: the shed book.

A steaming is one locomotive in steam for one day: lit up by a
named driver and fireman holding their competencies in date, worked
for a stated purpose, and disposed with the coal, water and miles
actually used, so consumption per mile is arithmetic rather than
folklore.  Only a steam locomotive that is fit on the day -- status,
boiler certificate, exam -- and free of open blocking defects may
be lit up, and one live steaming per locomotive per day is enforced
by a partial unique index.

Boilers are washed out on a cycle counted two ways, whichever bites
first: a number of steaming days, and a number of calendar days
since the last washout.  The first washout on the book is the
baseline; a locomotive with no washout recorded does not steam
until one is, because nobody knows when it was last done.  A
steaming that would run past either limit is refused with the
reason, ``steaming check`` answers the same question without
writing, and ``steaming due`` is the shed foreman's washout list.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .maintenance import open_blocking_defects
from .mutations import require_actor
from .stock import get_locomotive, locomotive_fitness
from .store import Store, lookup_code_or_id, now_iso
from .values import format_time, require_int_range, require_text

PURPOSES = ("service", "charter", "test", "light_engine", "footplate")
STATUSES = ("lit", "disposed", "cancelled")
# Washout cycle: steaming days or calendar days, whichever first.
MAX_STEAMING_DAYS = 28
MAX_CALENDAR_DAYS = 42
# Warn this many steaming days before the limit.
WARN_STEAMING_DAYS = 5


def get_steaming(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "steamings", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such steaming: {ref!r}")
    return row


def _last_washout(store: Store, locomotive_id: int, on: date) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM boiler_washouts WHERE locomotive_id = ?"
        " AND washed_on <= ? ORDER BY washed_on DESC, id DESC",
        (locomotive_id, on.isoformat()),
    )


def _steamings_since(store: Store, locomotive_id: int, washout: dict[str, Any]) -> int:
    row = store.one(
        "SELECT COUNT(*) AS n FROM steamings WHERE locomotive_id = ?"
        " AND status != 'cancelled' AND steaming_date > ?",
        (locomotive_id, washout["washed_on"]),
    )
    return int(row["n"]) if row else 0


def washout_state(store: Store, locomotive: dict[str, Any], on: date) -> dict[str, Any]:
    """Where a locomotive stands in its washout cycle on ``on``."""
    washout = _last_washout(store, int(locomotive["id"]), on)
    if washout is None:
        return {
            "last_washout_on": None,
            "steamings_since_washout": None,
            "calendar_days_since": None,
            "washout_due": True,
            "washout_overdue": True,
            "reason": "no washout on the book; record one before" " steaming",
        }
    steamings = _steamings_since(store, int(locomotive["id"]), washout)
    calendar = (on - date.fromisoformat(str(washout["washed_on"]))).days
    overdue = steamings >= MAX_STEAMING_DAYS or calendar > MAX_CALENDAR_DAYS
    due = (
        overdue
        or steamings >= MAX_STEAMING_DAYS - WARN_STEAMING_DAYS
        or calendar > MAX_CALENDAR_DAYS - 7
    )
    reason = None
    if steamings >= MAX_STEAMING_DAYS:
        reason = (
            f"{steamings} steaming days since washout"
            f" {washout['washed_on']} (limit {MAX_STEAMING_DAYS})"
        )
    elif calendar > MAX_CALENDAR_DAYS:
        reason = (
            f"{calendar} days since washout {washout['washed_on']}"
            f" (limit {MAX_CALENDAR_DAYS})"
        )
    return {
        "last_washout_on": washout["washed_on"],
        "steamings_since_washout": steamings,
        "calendar_days_since": calendar,
        "washout_due": due,
        "washout_overdue": overdue,
        "reason": reason,
    }


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    loco = get_locomotive(store, int(row["locomotive_id"]))
    driver = get_person(store, int(row["driver_id"]))
    fireman = get_person(store, int(row["fireman_id"]))
    miles = int(row["distance_m"]) / 1609.344 if row["distance_m"] else None
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": loco["number"],
        "locomotive_name": loco["name"],
        "steaming_date": row["steaming_date"],
        "purpose": row["purpose"],
        "status": row["status"],
        "driver": driver["code"],
        "fireman": fireman["code"],
        "lit_up": format_time(int(row["lit_up_min"])),
        "disposed": (
            format_time(int(row["disposed_min"]))
            if row["disposed_min"] is not None
            else None
        ),
        "hours_in_steam": (
            round((int(row["disposed_min"]) - int(row["lit_up_min"])) / 60, 2)
            if row["disposed_min"] is not None
            else None
        ),
        "distance_m": row["distance_m"],
        "miles": round(miles, 1) if miles else None,
        "coal_kg": row["coal_kg"],
        "water_litres": row["water_litres"],
        "coal_kg_per_mile": (
            round(int(row["coal_kg"]) / miles, 1) if miles and row["coal_kg"] else None
        ),
        "notes": row["notes"] or None,
        "cancel_reason": row["cancel_reason"] or None,
    }


def _require_crew(store: Store, person: dict[str, Any], role: str, on: date) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['name']} is {person['status']}; the footplate"
            " is worked by active crew"
        )
    row = store.one(
        "SELECT expires_on FROM competencies" " WHERE person_id = ? AND role = ?",
        (person["id"], role),
    )
    if row is None or str(row["expires_on"]) < on.isoformat():
        raise ConflictError(
            f"{person['name']} holds no {role} competency in date"
            f" on {on.isoformat()}"
        )


def steaming_problems(store: Store, locomotive: dict[str, Any], on: date) -> list[str]:
    """Every reason this locomotive may not steam on ``on``."""
    problems: list[str] = []
    if locomotive["kind"] != "steam":
        problems.append(
            f"{locomotive['number']} is a {locomotive['kind']}"
            " locomotive; only steam is lit up"
        )
        return problems
    problems.extend(
        f"{locomotive['number']}: {reason}"
        for reason in locomotive_fitness(locomotive, on)
    )
    for defect in open_blocking_defects(store, "locomotive", int(locomotive["id"])):
        problems.append(
            f"open {defect['severity']} defect #{defect['id']}:" f" {defect['title']}"
        )
    state = washout_state(store, locomotive, on)
    if state["washout_overdue"]:
        problems.append(f"boiler washout overdue: {state['reason']}")
    live = store.one(
        "SELECT code FROM steamings WHERE locomotive_id = ?"
        " AND steaming_date = ? AND status != 'cancelled'",
        (locomotive["id"], on.isoformat()),
    )
    if live is not None:
        problems.append(f"already steamed on {on.isoformat()} ({live['code']})")
    return problems


def check_steaming(
    store: Store, locomotive_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    loco = get_locomotive(store, locomotive_ref)
    problems = steaming_problems(store, loco, on)
    return {
        "locomotive": loco["number"],
        "on": on.isoformat(),
        "may_steam": not problems,
        "problems": problems,
        **(washout_state(store, loco, on) if loco["kind"] == "steam" else {}),
    }


def light_up(
    store: Store,
    actor: str | None,
    *,
    locomotive_ref: str | int,
    driver_ref: str | int,
    fireman_ref: str | int,
    purpose: str = "service",
    lit_up_min: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if purpose not in PURPOSES:
        raise ValidationError(f"purpose must be one of {', '.join(PURPOSES)}")
    require_int_range(lit_up_min, what="lit_up_min", low=0, high=1439)
    on = on or date.today()
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        driver = get_person(store, driver_ref)
        fireman = get_person(store, fireman_ref)
        if driver["id"] == fireman["id"]:
            raise ValidationError(
                "driver and fireman are two people; one pair of"
                " hands cannot do both jobs"
            )
        _require_crew(store, driver, "driver", on)
        _require_crew(store, fireman, "fireman", on)
        problems = steaming_problems(store, loco, on)
        if problems:
            raise ConflictError("; ".join(problems))
        code = next_code(store, "steamings", "STM")
        try:
            steaming_id = store.execute(
                "INSERT INTO steamings (code, locomotive_id,"
                " driver_id, fireman_id, steaming_date, purpose,"
                " lit_up_min, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    loco["id"],
                    driver["id"],
                    fireman["id"],
                    on.isoformat(),
                    purpose,
                    lit_up_min,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"{loco['number']} is already in steam on" f" {on.isoformat()}"
            ) from exc
        store.audit(
            actor,
            "steaming.light_up",
            "steaming",
            steaming_id,
            {"code": code, "locomotive": loco["number"], "purpose": purpose},
        )
        return _view(store, get_steaming(store, steaming_id))


def dispose(
    store: Store,
    actor: str | None,
    *,
    steaming_ref: str | int,
    disposed_min: int,
    distance_m: int,
    coal_kg: int,
    water_litres: int,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(disposed_min, what="disposed_min", low=0, high=1439)
    require_int_range(distance_m, what="distance_m", low=0, high=1_000_000)
    require_int_range(coal_kg, what="coal_kg", low=0, high=100_000)
    require_int_range(water_litres, what="water_litres", low=0, high=1_000_000)
    with store.write():
        row = get_steaming(store, steaming_ref)
        if row["status"] != "lit":
            raise ConflictError(
                f"steaming {row['code']} is {row['status']}; only a"
                " lit locomotive is disposed"
            )
        if disposed_min <= int(row["lit_up_min"]):
            raise ValidationError(
                "disposal is after lighting up; the shed book runs" " forwards"
            )
        if distance_m and not coal_kg:
            raise ValidationError(
                "a locomotive that ran burned coal; record it, or"
                " the miles are fiction"
            )
        store.execute(
            "UPDATE steamings SET status = 'disposed',"
            " disposed_min = ?, distance_m = ?, coal_kg = ?,"
            " water_litres = ?, notes = ? WHERE id = ?",
            (
                disposed_min,
                distance_m,
                coal_kg,
                water_litres,
                notes.strip(),
                row["id"],
            ),
        )
        store.audit(
            actor,
            "steaming.dispose",
            "steaming",
            int(row["id"]),
            {"code": row["code"], "coal_kg": coal_kg, "distance_m": distance_m},
        )
        return _view(store, get_steaming(store, int(row["id"])))


def cancel_steaming(
    store: Store,
    actor: str | None,
    *,
    steaming_ref: str | int,
    reason: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancellation reason")
    with store.write():
        row = get_steaming(store, steaming_ref)
        if row["status"] != "lit":
            raise ConflictError(
                f"steaming {row['code']} is {row['status']}; a"
                " disposed day happened and stays on the book"
            )
        store.execute(
            "UPDATE steamings SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "steaming.cancel",
            "steaming",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _view(store, get_steaming(store, int(row["id"])))


def record_washout(
    store: Store,
    actor: str | None,
    *,
    locomotive_ref: str | int,
    washed_by_ref: str | int,
    washed_on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    washed_on = washed_on or date.today()
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        if loco["kind"] != "steam":
            raise ConflictError(
                f"{loco['number']} is a {loco['kind']} locomotive;"
                " it has no boiler to wash out"
            )
        person = get_person(store, washed_by_ref)
        if person["status"] != "active":
            raise ConflictError(
                f"{person['name']} is {person['status']}; washouts"
                " are signed by active shed staff"
            )
        live = store.one(
            "SELECT code FROM steamings WHERE locomotive_id = ?"
            " AND steaming_date = ? AND status = 'lit'",
            (loco["id"], washed_on.isoformat()),
        )
        if live is not None:
            raise ConflictError(
                f"{loco['number']} is in steam today ({live['code']});"
                " a boiler is washed out cold"
            )
        last = _last_washout(store, int(loco["id"]), washed_on)
        if last is not None and str(last["washed_on"]) == washed_on.isoformat():
            raise ConflictError(
                f"{loco['number']} was already washed out on"
                f" {washed_on.isoformat()}"
            )
        washout_id = store.execute(
            "INSERT INTO boiler_washouts (locomotive_id, washed_by_id,"
            " washed_on, notes, created_at) VALUES (?, ?, ?, ?, ?)",
            (loco["id"], person["id"], washed_on.isoformat(), notes.strip(), now_iso()),
        )
        store.audit(
            actor,
            "steaming.washout",
            "locomotive",
            int(loco["id"]),
            {"locomotive": loco["number"], "washed_on": washed_on.isoformat()},
        )
        return {
            "id": washout_id,
            "locomotive": loco["number"],
            "washed_on": washed_on.isoformat(),
            "washed_by": person["code"],
            "notes": notes.strip() or None,
            **washout_state(store, loco, washed_on),
        }


def washouts_due(store: Store, *, on: date | None = None) -> list[dict[str, Any]]:
    on = on or date.today()
    due = []
    for loco in store.all(
        "SELECT * FROM locomotives WHERE kind = 'steam'"
        " AND status != 'withdrawn' ORDER BY number"
    ):
        state = washout_state(store, loco, on)
        if state["washout_due"]:
            due.append(
                {
                    "locomotive": loco["number"],
                    "name": loco["name"],
                    "status": loco["status"],
                    **state,
                }
            )
    return due


def list_steamings(
    store: Store,
    *,
    locomotive_ref: str | int | None = None,
    on: date | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    rows = store.all("SELECT * FROM steamings ORDER BY steaming_date, lit_up_min, id")
    if locomotive_ref is not None:
        loco = get_locomotive(store, locomotive_ref)
        rows = [r for r in rows if int(r["locomotive_id"]) == int(loco["id"])]
    if on is not None:
        rows = [r for r in rows if r["steaming_date"] == on.isoformat()]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_view(store, r) for r in rows]


def steamings_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM steamings WHERE steaming_date BETWEEN ? AND ?" " ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    disposed = [r for r in rows if r["status"] == "disposed"]
    by_loco: dict[str, dict[str, Any]] = {}
    for row in disposed:
        view = _view(store, row)
        bucket = by_loco.setdefault(
            str(view["locomotive"]),
            {
                "locomotive": view["locomotive"],
                "steamings": 0,
                "distance_m": 0,
                "coal_kg": 0,
                "water_litres": 0,
                "hours_in_steam": 0.0,
            },
        )
        bucket["steamings"] += 1
        bucket["distance_m"] += int(row["distance_m"] or 0)
        bucket["coal_kg"] += int(row["coal_kg"] or 0)
        bucket["water_litres"] += int(row["water_litres"] or 0)
        bucket["hours_in_steam"] = round(
            float(bucket["hours_in_steam"]) + float(view["hours_in_steam"] or 0),
            2,
        )
    for bucket in by_loco.values():
        miles = int(bucket["distance_m"]) / 1609.344
        bucket["miles"] = round(miles, 1)
        bucket["coal_kg_per_mile"] = (
            round(int(bucket["coal_kg"]) / miles, 1) if miles else None
        )
    washouts = store.one(
        "SELECT COUNT(*) AS n FROM boiler_washouts" " WHERE washed_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    total_m = sum(int(r["distance_m"] or 0) for r in disposed)
    total_coal = sum(int(r["coal_kg"] or 0) for r in disposed)
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "steamings": len(rows),
        "disposed": len(disposed),
        "cancelled": sum(1 for r in rows if r["status"] == "cancelled"),
        "still_lit": sum(1 for r in rows if r["status"] == "lit"),
        "distance_m": total_m,
        "miles": round(total_m / 1609.344, 1),
        "coal_kg": total_coal,
        "water_litres": sum(int(r["water_litres"] or 0) for r in disposed),
        "coal_kg_per_mile": (
            round(total_coal / (total_m / 1609.344), 1) if total_m else None
        ),
        "washouts": int(washouts["n"]) if washouts else 0,
        "washouts_due": len(washouts_due(store, on=to_date)),
        "by_locomotive": sorted(by_loco.values(), key=lambda b: b["locomotive"]),
    }


def next_washout_deadline(
    store: Store, locomotive_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Calendar deadline for the next washout, for planning."""
    on = on or date.today()
    loco = get_locomotive(store, locomotive_ref)
    state = washout_state(store, loco, on)
    deadline = None
    if state["last_washout_on"]:
        deadline = (
            date.fromisoformat(str(state["last_washout_on"]))
            + timedelta(days=MAX_CALENDAR_DAYS)
        ).isoformat()
    return {
        "locomotive": loco["number"],
        "on": on.isoformat(),
        "calendar_deadline": deadline,
        **state,
    }
