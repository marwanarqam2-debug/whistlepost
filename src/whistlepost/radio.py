"""Radios: the sets, who holds them, and where they can be heard.

Single-line working runs on voice.  The signalman, the guard, the
driver and the shunter talk on handsets and base sets, and when a
train is in a cutting with no signal the book should already have
known.  Every set is registered with its kind -- handset, base set
fixed at a station, mobile set in a locomotive cab, or the repeater
on the hill -- its channel, and its home.  A base set and a repeater
stay where they are plumbed in; only handsets are issued, to one
named person at a time, and only when the set is fit.

Fitness is derived, not asserted.  A set is fit when it is in
service, has passed a check within the week, carries no open fault,
and -- for a handset -- showed a battery worth starting a shift
with at that check.  A failed check raises a fault at once and
takes the set out of service; a set returned damaged does the same.
Faults carry a severity with a due date derived from it and close
only with a named remedy, after which the set still owes a passed
check before it is issued again: repaired is not the same as proved.

Coverage is tested section by section, because that is where trains
are.  A coverage test records the signal strength heard on a
section; one bar or none is a dead spot, and the latest test is the
verdict until a newer one replaces it.  A section with no test in
half a year, or a dead spot nobody has retested since the repeater
moved, is listed as owing a test -- the railway finds its dead
spots by looking, not by a driver failing to get through.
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

KINDS = ("handset", "base", "mobile", "repeater")
STATUSES: dict[str, tuple[str, ...]] = {
    "in_service": ("faulty", "withdrawn"),
    "faulty": ("in_service", "withdrawn"),
    "withdrawn": (),
}
SEVERITIES = ("minor", "major", "critical")
FAULT_DUE_DAYS = {"minor": 30, "major": 7, "critical": 1}
CHECK_INTERVAL_DAYS = 7
COVERAGE_INTERVAL_DAYS = 182
MIN_BATTERY_PERCENT = 20
DEAD_SPOT_MAX_BARS = 1


def _require_choice(value: str, choices: tuple[str, ...], what: str) -> str:
    if value not in choices:
        raise ValidationError(f"{what} must be one of {', '.join(choices)}")
    return value


def get_set(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "radio_sets", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such radio set: {ref!r}")
    return row


def _last_check(store: Store, set_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT c.*, p.code AS checked_by_code FROM radio_checks c"
        " JOIN people p ON p.id = c.checked_by_id"
        " WHERE c.set_id = ? ORDER BY c.on_date DESC, c.id DESC",
        (set_id,),
    )


def _open_faults(store: Store, set_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT f.*, p.code AS reported_by_code FROM radio_faults f"
        " JOIN people p ON p.id = f.reported_by_id"
        " WHERE f.set_id = ? AND f.status = 'open' ORDER BY f.due_on, f.id",
        (set_id,),
    )


def _open_issue(store: Store, set_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT i.*, p.code AS holder_code FROM radio_issues i"
        " JOIN people p ON p.id = i.holder_id"
        " WHERE i.set_id = ? AND i.returned_on IS NULL"
        " ORDER BY i.out_on DESC, i.id DESC",
        (set_id,),
    )


def _fault_view(row: dict[str, Any], on: date) -> dict[str, Any]:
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
    station = None
    if row["station_id"] is not None:
        station = get_station(store, int(row["station_id"]))["code"]
    check = _last_check(store, int(row["id"]))
    faults = _open_faults(store, int(row["id"]))
    issue = _open_issue(store, int(row["id"]))
    check_due = None
    if check is not None:
        check_due = date.fromisoformat(str(check["on_date"])) + timedelta(
            days=CHECK_INTERVAL_DAYS
        )
    reasons: list[str] = []
    if row["status"] != "in_service":
        reasons.append(f"set is {row['status']}")
    if check is None:
        reasons.append("never checked")
    elif check["result"] != "pass":
        reasons.append(f"last check failed on {check['on_date']}")
    elif check_due is not None and check_due < on:
        reasons.append(f"check fell due {check_due.isoformat()}")
    if (
        check is not None
        and row["kind"] == "handset"
        and check["battery_percent"] is not None
        and int(check["battery_percent"]) < MIN_BATTERY_PERCENT
    ):
        reasons.append(
            f"battery at {check['battery_percent']}% at last check;"
            " charge it before a shift"
        )
    for fault in faults:
        reasons.append(f"open {fault['severity']} fault {fault['code']}")
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "station": station,
        "channel": row["channel"],
        "serial": row["serial"],
        "status": row["status"],
        "registered_on": row["registered_on"],
        "last_check": (
            {
                "code": check["code"],
                "on": check["on_date"],
                "by": check["checked_by_code"],
                "result": check["result"],
                "signal_bars": check["signal_bars"],
                "battery_percent": check["battery_percent"],
            }
            if check
            else None
        ),
        "check_due_on": check_due.isoformat() if check_due else None,
        "open_faults": [_fault_view(f, on) for f in faults],
        "issued_to": (
            {"person": issue["holder_code"], "since": issue["out_on"]}
            if issue
            else None
        ),
        "fit": not reasons,
        "fitness_reasons": reasons,
    }


def add_set(
    store: Store,
    actor: str | None,
    *,
    code: str,
    kind: str,
    station_ref: str | int | None = None,
    channel: int = 1,
    serial: str = "",
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="radio set code")
    _require_choice(kind, KINDS, "kind")
    channel = require_int_range(channel, what="channel", low=1, high=16)
    if kind in ("base", "repeater") and station_ref is None:
        raise ValidationError(f"a {kind} set is fixed at a station; name it")
    registered_on = registered_on or date.today()
    with store.write():
        station_id = (
            int(get_station(store, station_ref)["id"])
            if station_ref is not None
            else None
        )
        if store.one("SELECT id FROM radio_sets WHERE code = ?", (code,)):
            raise ConflictError(f"radio set {code} already exists")
        if kind == "base" and station_id is not None:
            clash = store.one(
                "SELECT code FROM radio_sets WHERE kind = 'base'"
                " AND station_id = ? AND channel = ? AND status != 'withdrawn'",
                (station_id, channel),
            )
            if clash:
                raise ConflictError(
                    f"base set {clash['code']} already works channel {channel}"
                    " at that station; two base sets on one channel talk"
                    " over each other"
                )
        set_id = store.execute(
            "INSERT INTO radio_sets (code, kind, station_id, channel, serial,"
            " status, registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'in_service', ?, ?)",
            (
                code,
                kind,
                station_id,
                channel,
                serial.strip()[:60],
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "radio.set.add",
            "radio_sets",
            set_id,
            {"code": code, "kind": kind, "channel": channel},
        )
        return _view(store, get_set(store, set_id), registered_on)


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
        raise ValidationError("report a fault instead of setting the status")
    if status == "in_service":
        raise ValidationError(
            "a set returns to service through a remedied fault and a passed check"
        )
    with store.write():
        row = get_set(store, ref)
        check_transition("radio set", str(row["status"]), status, STATUSES)
        if _open_issue(store, int(row["id"])) is not None:
            raise ConflictError(f"{row['code']} is issued out; take it back first")
        if _open_faults(store, int(row["id"])):
            raise ConflictError(
                f"{row['code']} has an open fault; remedy it before withdrawing"
            )
        store.execute(
            "UPDATE radio_sets SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "radio.set.status",
            "radio_sets",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_set(store, int(row["id"])), on)


def _insert_fault(
    store: Store,
    actor: str,
    row: dict[str, Any],
    *,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    check_id: int | None = None,
) -> str:
    code = next_code(store, "radio_faults", "RFLT")
    due = on + timedelta(days=FAULT_DUE_DAYS[severity])
    fault_id = store.execute(
        "INSERT INTO radio_faults (code, set_id, check_id, reported_by_id,"
        " severity, description, reported_on, due_on, status, remedied_on,"
        " remedied_by_id, remedy_note, cost_cents, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', NULL, NULL, '', 0, ?)",
        (
            code,
            row["id"],
            check_id,
            reported_by_id,
            severity,
            description,
            on.isoformat(),
            due.isoformat(),
            now_iso(),
        ),
    )
    store.execute("UPDATE radio_sets SET status = 'faulty' WHERE id = ?", (row["id"],))
    store.audit(
        actor,
        "radio.fault.report",
        "radio_faults",
        fault_id,
        {"code": code, "set": row["code"], "severity": severity},
    )
    return code


def record_check(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    result: str,
    signal_bars: int | None = None,
    battery_percent: int | None = None,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    _require_choice(result, ("pass", "fail"), "check result")
    if signal_bars is not None:
        signal_bars = require_int_range(signal_bars, what="signal_bars", low=0, high=5)
    if battery_percent is not None:
        battery_percent = require_int_range(
            battery_percent, what="battery_percent", low=0, high=100
        )
    on = on or date.today()
    if result == "fail" and not note.strip():
        raise ValidationError("a failed check says what failed")
    if result == "pass" and signal_bars is not None and signal_bars == 0:
        raise ValidationError(
            "a set hearing no signal has not passed; record the failure"
        )
    with store.write():
        row = get_set(store, ref)
        if row["status"] == "withdrawn":
            raise ConflictError(f"{row['code']} is withdrawn")
        by_id = int(get_person(store, by_ref)["id"])
        code = next_code(store, "radio_checks", "RCHK")
        check_id = store.execute(
            "INSERT INTO radio_checks (code, set_id, checked_by_id, on_date,"
            " result, signal_bars, battery_percent, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                by_id,
                on.isoformat(),
                result,
                signal_bars,
                battery_percent,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "radio.check",
            "radio_checks",
            check_id,
            {"code": code, "set": row["code"], "result": result},
        )
        if result == "fail":
            _insert_fault(
                store,
                actor,
                row,
                severity="major",
                description=note.strip()[:300],
                reported_by_id=by_id,
                on=on,
                check_id=check_id,
            )
        elif row["status"] == "faulty" and not _open_faults(store, int(row["id"])):
            # Repaired and now proved: back into service.
            store.execute(
                "UPDATE radio_sets SET status = 'in_service' WHERE id = ?",
                (row["id"],),
            )
        return _view(store, get_set(store, int(row["id"])), on)


def report_fault(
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
    description = require_text(description, what="fault description", max_len=500)
    on = on or date.today()
    with store.write():
        row = get_set(store, ref)
        if row["status"] == "withdrawn":
            raise ConflictError(f"{row['code']} is withdrawn")
        by_id = int(get_person(store, by_ref)["id"])
        _insert_fault(
            store,
            actor,
            row,
            severity=severity,
            description=description,
            reported_by_id=by_id,
            on=on,
        )
        return _view(store, get_set(store, int(row["id"])), on)


def remedy_fault(
    store: Store,
    actor: str | None,
    fault_code: str,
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
        fault = store.one(
            "SELECT * FROM radio_faults WHERE code = ?",
            (fault_code.strip().upper(),),
        )
        if fault is None:
            raise NotFoundError(f"no such radio fault: {fault_code!r}")
        if fault["status"] != "open":
            raise ConflictError(f"fault {fault['code']} is already remedied")
        if on.isoformat() < str(fault["reported_on"]):
            raise ValidationError("a fault cannot be remedied before it is reported")
        by_id = int(get_person(store, by_ref)["id"])
        store.execute(
            "UPDATE radio_faults SET status = 'remedied', remedied_on = ?,"
            " remedied_by_id = ?, remedy_note = ?, cost_cents = ? WHERE id = ?",
            (on.isoformat(), by_id, remedy_note, cost_cents, fault["id"]),
        )
        store.audit(
            actor,
            "radio.fault.remedy",
            "radio_faults",
            int(fault["id"]),
            {"code": fault["code"], "cost_cents": cost_cents},
        )
        # The set stays faulty until a check proves the repair.
        return _view(store, get_set(store, int(fault["set_id"])), on)


def issue_set(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    holder_ref: str | int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_set(store, ref)
        if row["kind"] != "handset":
            raise ValidationError(
                f"a {row['kind']} set stays where it is; only handsets are issued"
            )
        holder = get_person(store, holder_ref)
        existing = _open_issue(store, int(row["id"]))
        if existing is not None:
            raise ConflictError(
                f"{row['code']} is already issued to {existing['holder_code']}"
            )
        view = _view(store, row, on)
        if not view["fit"]:
            raise ConflictError(
                f"{row['code']} is not fit to issue: "
                + "; ".join(view["fitness_reasons"])
            )
        code = next_code(store, "radio_issues", "RISS")
        issue_id = store.execute(
            "INSERT INTO radio_issues (code, set_id, holder_id, out_on,"
            " returned_on, condition_in, note, created_at)"
            " VALUES (?, ?, ?, ?, NULL, NULL, ?, ?)",
            (
                code,
                row["id"],
                int(holder["id"]),
                on.isoformat(),
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "radio.issue",
            "radio_issues",
            issue_id,
            {"code": code, "set": row["code"], "holder": holder["code"]},
        )
        return _view(store, get_set(store, int(row["id"])), on)


def return_set(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    condition_in: str = "good",
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    _require_choice(condition_in, ("good", "damaged", "flat_battery"), "condition")
    on = on or date.today()
    if condition_in == "damaged" and not note.strip():
        raise ValidationError("a set returned damaged says what is damaged")
    with store.write():
        row = get_set(store, ref)
        issue = _open_issue(store, int(row["id"]))
        if issue is None:
            raise ConflictError(f"{row['code']} is not issued out")
        if on.isoformat() < str(issue["out_on"]):
            raise ValidationError("a set cannot come back before it went out")
        store.execute(
            "UPDATE radio_issues SET returned_on = ?, condition_in = ?,"
            " note = CASE WHEN ? = '' THEN note ELSE ? END WHERE id = ?",
            (on.isoformat(), condition_in, note.strip(), note.strip(), issue["id"]),
        )
        store.audit(
            actor,
            "radio.return",
            "radio_issues",
            int(issue["id"]),
            {"code": issue["code"], "set": row["code"], "condition_in": condition_in},
        )
        if condition_in == "damaged":
            _insert_fault(
                store,
                actor,
                row,
                severity="major",
                description=note.strip()[:300],
                reported_by_id=int(issue["holder_id"]),
                on=on,
            )
        return _view(store, get_set(store, int(row["id"])), on)


def record_coverage(
    store: Store,
    actor: str | None,
    section_ref: str | int,
    *,
    by_ref: str | int,
    signal_bars: int,
    set_ref: str | int | None = None,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    signal_bars = require_int_range(signal_bars, what="signal_bars", low=0, high=5)
    on = on or date.today()
    if signal_bars <= DEAD_SPOT_MAX_BARS and not note.strip():
        raise ValidationError(
            "a dead spot is recorded with where exactly the signal died"
        )
    with store.write():
        section = get_section(store, section_ref)
        by_id = int(get_person(store, by_ref)["id"])
        set_id = int(get_set(store, set_ref)["id"]) if set_ref is not None else None
        code = next_code(store, "radio_coverage", "RCOV")
        coverage_id = store.execute(
            "INSERT INTO radio_coverage (code, section_id, set_id, tested_by_id,"
            " on_date, signal_bars, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                int(section["id"]),
                set_id,
                by_id,
                on.isoformat(),
                signal_bars,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "radio.coverage",
            "radio_coverage",
            coverage_id,
            {"code": code, "section": section["code"], "signal_bars": signal_bars},
        )
        return coverage_view(store, section, on)


def coverage_view(store: Store, section: dict[str, Any], on: date) -> dict[str, Any]:
    latest = store.one(
        "SELECT c.*, p.code AS tested_by_code FROM radio_coverage c"
        " JOIN people p ON p.id = c.tested_by_id"
        " WHERE c.section_id = ? ORDER BY c.on_date DESC, c.id DESC",
        (section["id"],),
    )
    if latest is None:
        return {
            "section": section["code"],
            "tested": False,
            "signal_bars": None,
            "dead_spot": False,
            "last_test_on": None,
            "test_due_on": None,
            "test_overdue": True,
        }
    due = date.fromisoformat(str(latest["on_date"])) + timedelta(
        days=COVERAGE_INTERVAL_DAYS
    )
    return {
        "section": section["code"],
        "tested": True,
        "signal_bars": latest["signal_bars"],
        "dead_spot": int(latest["signal_bars"]) <= DEAD_SPOT_MAX_BARS,
        "last_test_on": latest["on_date"],
        "tested_by": latest["tested_by_code"],
        "note": latest["note"],
        "test_due_on": due.isoformat(),
        "test_overdue": due < on,
    }


def list_sets(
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
        f"SELECT * FROM radio_sets{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_view(store, row, on) for row in rows]


def show_set(store: Store, ref: str | int, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_set(store, ref)
    view = _view(store, row, on)
    view["checks"] = [
        {
            "code": c["code"],
            "on": c["on_date"],
            "result": c["result"],
            "signal_bars": c["signal_bars"],
            "battery_percent": c["battery_percent"],
            "note": c["note"],
        }
        for c in store.all(
            "SELECT * FROM radio_checks WHERE set_id = ? ORDER BY on_date, id",
            (row["id"],),
        )
    ]
    view["faults"] = [
        {
            "code": f["code"],
            "severity": f["severity"],
            "description": f["description"],
            "reported_on": f["reported_on"],
            "due_on": f["due_on"],
            "status": f["status"],
            "remedied_on": f["remedied_on"],
            "remedy_note": f["remedy_note"],
            "cost_cents": f["cost_cents"],
        }
        for f in store.all(
            "SELECT * FROM radio_faults WHERE set_id = ? ORDER BY reported_on, id",
            (row["id"],),
        )
    ]
    view["issues"] = [
        {
            "code": i["code"],
            "holder": i["holder_code"],
            "out_on": i["out_on"],
            "returned_on": i["returned_on"],
            "condition_in": i["condition_in"],
        }
        for i in store.all(
            "SELECT i.*, p.code AS holder_code FROM radio_issues i"
            " JOIN people p ON p.id = i.holder_id"
            " WHERE i.set_id = ? ORDER BY i.out_on, i.id",
            (row["id"],),
        )
    ]
    return view


def coverage_report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    sections = store.all("SELECT * FROM sections ORDER BY code")
    views = [coverage_view(store, section, on) for section in sections]
    return {
        "on": on.isoformat(),
        "sections": views,
        "dead_spots": [v["section"] for v in views if v["dead_spot"]],
        "tests_overdue": [v["section"] for v in views if v["test_overdue"]],
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    sets = list_sets(store, on=on)
    unfit = [
        {"set": v["code"], "kind": v["kind"], "reasons": v["fitness_reasons"]}
        for v in sets
        if v["status"] != "withdrawn" and not v["fit"]
    ]
    overdue_faults = [
        {"set": v["code"], **fault}
        for v in sets
        for fault in v["open_faults"]
        if fault["overdue"]
    ]
    coverage = coverage_report(store, on=on)
    return {
        "on": on.isoformat(),
        "unfit_sets": unfit,
        "overdue_faults": overdue_faults,
        "dead_spots": coverage["dead_spots"],
        "coverage_tests_overdue": coverage["tests_overdue"],
        "count": (
            len(unfit)
            + len(overdue_faults)
            + len(coverage["dead_spots"])
            + len(coverage["tests_overdue"])
        ),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    sets = list_sets(store, on=on)
    by_kind: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for view in sets:
        by_kind[view["kind"]] = by_kind.get(view["kind"], 0) + 1
        by_status[view["status"]] = by_status.get(view["status"], 0) + 1
    faults = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cost"
        " FROM radio_faults WHERE status = 'remedied'"
    )
    issues = store.one("SELECT COUNT(*) AS n FROM radio_issues")
    coverage = coverage_report(store, on=on)
    return {
        "on": on.isoformat(),
        "sets": len(sets),
        "by_kind": by_kind,
        "by_status": by_status,
        "fit": sum(1 for v in sets if v["fit"]),
        "issued_out": sum(1 for v in sets if v["issued_to"] is not None),
        "issues": int(issues["n"]) if issues else 0,
        "faults_remedied": int(faults["n"]) if faults else 0,
        "fault_cost_cents": int(faults["cost"]) if faults else 0,
        "dead_spots": coverage["dead_spots"],
        "coverage_tests_overdue": coverage["tests_overdue"],
    }
