"""Lineside telegraph and telephone circuits: the wires beside the line.

Block bells, telephones and telegraph circuits run between two
stations on stated pairs.  A circuit is only as good as its last
test: insulation resistance, loop resistance and battery volts are
measured, not opined, and the verdict is derived per kind -- a block
bell circuit that leaks to earth is a signalling failure, not a
maintenance nicety.  A failed test raises a fault at once; faults
carry severity-derived due dates, may tie to the incident they
caused, and are restored only by a signalling technician.

Reliance is derived, never flagged: a circuit may be relied on when
it is in use, its last test passed inside its interval, and no major
or safety fault is open.  ``pair_reliance`` answers the operating
question -- is there a working block bell (or telephone) between
these two signal boxes today? -- because single-line working is
only as safe as the bell that protects it.  A circuit with open
faults cannot be decommissioned out from under them.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person, require_competency
from .errors import ConflictError, NotFoundError, ValidationError
from .incidents import get_incident
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import normalize_code, require_choice, require_int_range, require_text

KINDS = ("block_bell", "telephone", "telegraph", "omnibus", "data")
STATUSES: dict[str, tuple[str, ...]] = {
    "in_use": ("out_of_use", "decommissioned"),
    "out_of_use": ("in_use", "decommissioned"),
    "decommissioned": (),
}
TEST_INTERVAL_DAYS = {
    "block_bell": 90,
    "telephone": 182,
    "telegraph": 182,
    "omnibus": 90,
    "data": 365,
}
# Minimum insulation (Mohm) and battery (tenths of a volt) per kind.
MIN_INSULATION_MOHM = {
    "block_bell": 2,
    "telephone": 1,
    "telegraph": 2,
    "omnibus": 1,
    "data": 5,
}
MIN_BATTERY_TENTHS = {
    "block_bell": 90,
    "telephone": 240,
    "telegraph": 90,
    "omnibus": 120,
    "data": 0,
}
MAX_LOOP_OHMS_PER_KM = 120
FAULT_KINDS = (
    "open_circuit",
    "earth_fault",
    "crossed_pair",
    "battery_failure",
    "instrument_failure",
    "storm_damage",
    "other",
)
SEVERITIES = ("minor", "major", "safety")
FAULT_DUE_DAYS = {"minor": 90, "major": 14, "safety": 1}


def get_circuit(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "wire_circuits",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such wire circuit: {ref!r}")
    return row


def _verdict(
    row: dict[str, Any],
    insulation_mohm: int,
    loop_ohms: int,
    battery_tenths: int,
    length_m: int,
) -> str:
    kind = str(row["kind"])
    max_loop = MAX_LOOP_OHMS_PER_KM * max(length_m, 1) // 1000 + 20
    if insulation_mohm < MIN_INSULATION_MOHM[kind]:
        return "fail"
    if loop_ohms > max_loop:
        return "fail"
    if battery_tenths < MIN_BATTERY_TENTHS[kind]:
        return "fail"
    if insulation_mohm < MIN_INSULATION_MOHM[kind] * 3:
        return "advisory"
    if loop_ohms > max_loop * 3 // 4:
        return "advisory"
    return "pass"


def _last_test(store: Store, circuit_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT t.*, p.code AS tester_code FROM wire_tests t"
        " JOIN people p ON p.id = t.tester_id"
        " WHERE t.circuit_id = ? ORDER BY t.on_date DESC, t.id DESC",
        (circuit_id,),
    )


def _open_faults(store: Store, circuit_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT f.*, p.code AS reported_by_code, i.code AS incident_code"
        " FROM wire_faults f JOIN people p ON p.id = f.reported_by_id"
        " LEFT JOIN incidents i ON i.id = f.incident_id"
        " WHERE f.circuit_id = ? AND f.status = 'open'"
        " ORDER BY f.due_on, f.id",
        (circuit_id,),
    )


def _fault_view(row: dict[str, Any], on: date) -> dict[str, Any]:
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
    }


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    a = get_station(store, int(row["station_a_id"]))
    b = get_station(store, int(row["station_b_id"]))
    length_m = abs(int(b["milepost_m"]) - int(a["milepost_m"]))
    test = _last_test(store, int(row["id"]))
    interval = TEST_INTERVAL_DAYS[str(row["kind"])]
    base = (
        date.fromisoformat(str(test["on_date"]))
        if test
        else date.fromisoformat(str(row["commissioned_on"]))
    )
    due_on = base + timedelta(days=interval)
    faults = _open_faults(store, int(row["id"]))
    blocking = [f for f in faults if f["severity"] in ("major", "safety")]
    reasons: list[str] = []
    if row["status"] != "in_use":
        reasons.append(f"circuit is {row['status']}")
    if test is None:
        reasons.append("never tested")
    elif test["verdict"] == "fail":
        reasons.append(f"last test {test['code']} failed")
    elif due_on < on:
        reasons.append(f"test fell due {due_on.isoformat()}")
    if blocking:
        reasons.append(f"open {blocking[0]['severity']} fault {blocking[0]['code']}")
    restored = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(restoration_cost_cents), 0) AS cost"
        " FROM wire_faults WHERE circuit_id = ? AND status = 'restored'",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "station_a": a["code"],
        "station_b": b["code"],
        "length_m": length_m,
        "pairs": row["pairs"],
        "spare_pairs": row["spare_pairs"],
        "status": row["status"],
        "commissioned_on": row["commissioned_on"],
        "test_interval_days": interval,
        "last_test": (
            {
                "code": test["code"],
                "on": test["on_date"],
                "tester": test["tester_code"],
                "insulation_mohm": test["insulation_mohm"],
                "loop_ohms": test["loop_ohms"],
                "battery_tenths": test["battery_tenths"],
                "verdict": test["verdict"],
            }
            if test
            else None
        ),
        "test_due_on": due_on.isoformat(),
        "test_overdue": row["status"] == "in_use" and due_on < on,
        "open_faults": [_fault_view(f, on) for f in faults],
        "restored_faults": int(restored["n"]) if restored else 0,
        "restoration_cost_cents": int(restored["cost"]) if restored else 0,
        "reliable": not reasons,
        "reliance_reasons": reasons,
    }


def add_circuit(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    kind: str,
    station_a_ref: str | int,
    station_b_ref: str | int,
    pairs: int = 1,
    spare_pairs: int = 0,
    commissioned_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="circuit code")
    name = require_text(name, what="circuit name", max_len=120)
    kind = require_choice(kind, KINDS, "kind")
    require_int_range(pairs, what="pairs", low=1, high=200)
    require_int_range(spare_pairs, what="spare pairs", low=0, high=200)
    if spare_pairs > pairs:
        raise ValidationError("spare pairs cannot exceed the pairs there are")
    commissioned_on = commissioned_on or date.today()
    with store.write():
        a = get_station(store, station_a_ref)
        b = get_station(store, station_b_ref)
        if a["id"] == b["id"]:
            raise ValidationError("a circuit joins two different stations")
        if kind == "block_bell" and (
            a["status"] == "closed" or b["status"] == "closed"
        ):
            raise ConflictError("a block bell needs two open signal boxes")
        if store.one("SELECT id FROM wire_circuits WHERE code = ?", (code,)):
            raise ConflictError(f"wire circuit {code} already exists")
        circuit_id = store.execute(
            "INSERT INTO wire_circuits (code, name, kind, station_a_id,"
            " station_b_id, pairs, spare_pairs, status, commissioned_on,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'in_use', ?, ?)",
            (
                code,
                name,
                kind,
                a["id"],
                b["id"],
                pairs,
                spare_pairs,
                commissioned_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "telegraph.circuit.add",
            "wire_circuit",
            circuit_id,
            {"code": code, "kind": kind},
        )
        return _view(store, get_circuit(store, circuit_id), commissioned_on)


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
        row = get_circuit(store, ref)
        check_transition("wire circuit", str(row["status"]), status, STATUSES)
        if status == "decommissioned":
            faults = _open_faults(store, int(row["id"]))
            if faults:
                raise ConflictError(
                    f"{row['code']} has open fault {faults[0]['code']};"
                    " restore it before decommissioning"
                )
        if status == "in_use":
            test = _last_test(store, int(row["id"]))
            if test is None or test["verdict"] == "fail":
                raise ConflictError(
                    f"{row['code']} needs a passing test before returning" " to use"
                )
        store.execute(
            "UPDATE wire_circuits SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "telegraph.circuit.status",
            "wire_circuit",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_circuit(store, int(row["id"])), on)


def _insert_fault(
    store: Store,
    row: dict[str, Any],
    *,
    kind: str,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    incident_id: int | None = None,
) -> str:
    code = next_code(store, "wire_faults", "WFT")
    due = on + timedelta(days=FAULT_DUE_DAYS[severity])
    store.execute(
        "INSERT INTO wire_faults (code, circuit_id, incident_id,"
        " reported_by_id, kind, severity, description, reported_on, due_on,"
        " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (
            code,
            row["id"],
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


def record_test(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    tester_ref: str | int,
    insulation_mohm: int,
    loop_ohms: int,
    battery_tenths: int = 0,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(insulation_mohm, what="insulation", low=0, high=100_000)
    require_int_range(loop_ohms, what="loop resistance", low=0, high=1_000_000)
    require_int_range(battery_tenths, what="battery", low=0, high=1000)
    with store.write():
        row = get_circuit(store, ref)
        if row["status"] == "decommissioned":
            raise ConflictError(f"{row['code']} is decommissioned")
        if on < date.fromisoformat(str(row["commissioned_on"])):
            raise ValidationError("a test cannot predate commissioning")
        tester = get_person(store, tester_ref)
        require_competency(store, tester, "signalling_technician", on)
        view = _view(store, row, on)
        verdict = _verdict(
            row, insulation_mohm, loop_ohms, battery_tenths, int(view["length_m"])
        )
        if verdict == "fail":
            note = require_text(note, what="failure note", max_len=300)
        code = next_code(store, "wire_tests", "WTS")
        store.execute(
            "INSERT INTO wire_tests (code, circuit_id, tester_id, on_date,"
            " insulation_mohm, loop_ohms, battery_tenths, verdict, note,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                tester["id"],
                on.isoformat(),
                insulation_mohm,
                loop_ohms,
                battery_tenths,
                verdict,
                note.strip()[:300],
                now_iso(),
            ),
        )
        fault_code = None
        if verdict == "fail":
            fault_code = _insert_fault(
                store,
                row,
                kind="earth_fault",
                severity="safety" if row["kind"] == "block_bell" else "major",
                description=f"Failed test {code}: {note}",
                reported_by_id=int(tester["id"]),
                on=on,
            )
        store.audit(
            actor,
            "telegraph.test",
            "wire_circuit",
            int(row["id"]),
            {
                "code": row["code"],
                "test": code,
                "verdict": verdict,
                "fault": fault_code,
            },
        )
        view = _view(store, get_circuit(store, int(row["id"])), on)
        view["test"] = {
            "code": code,
            "verdict": verdict,
            "fault": fault_code,
            "on": on.isoformat(),
        }
        return view


def report_fault(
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
    kind = require_choice(kind, FAULT_KINDS, "fault kind")
    severity = require_choice(severity, SEVERITIES, "severity")
    description = require_text(description, what="fault description", max_len=300)
    with store.write():
        row = get_circuit(store, ref)
        if row["status"] == "decommissioned":
            raise ConflictError(f"{row['code']} is decommissioned")
        reporter = get_person(store, reported_by_ref)
        if reporter["status"] != "active":
            raise ConflictError(f"reporter {reporter['code']} is not active")
        incident_id = None
        if incident_ref is not None:
            incident = get_incident(store, incident_ref)
            ends = {int(row["station_a_id"]), int(row["station_b_id"])}
            if (
                incident["station_id"] is not None
                and int(incident["station_id"]) not in ends
            ):
                raise ConflictError(
                    f"incident {incident['code']} happened at neither end"
                    f" of {row['code']}"
                )
            incident_id = int(incident["id"])
        code = _insert_fault(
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
            "telegraph.fault",
            "wire_circuit",
            int(row["id"]),
            {"code": row["code"], "fault": code, "severity": severity},
        )
        view = _view(store, get_circuit(store, int(row["id"])), on)
        view["fault"] = {"code": code, "kind": kind, "severity": severity}
        return view


def restore_fault(
    store: Store,
    actor: str | None,
    fault_ref: str | int,
    *,
    restored_by_ref: str | int,
    note: str,
    cost_cents: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    note = require_text(note, what="restoration note", max_len=300)
    require_int_range(cost_cents, what="cost", low=0, high=10**12)
    with store.write():
        fault = lookup_code_or_id(
            store,
            "wire_faults",
            "code",
            fault_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if fault is None:
            raise NotFoundError(f"no such wire fault: {fault_ref!r}")
        if fault["status"] != "open":
            raise ConflictError(f"fault {fault['code']} is {fault['status']}")
        if on < date.fromisoformat(str(fault["reported_on"])):
            raise ValidationError("a restoration cannot predate the fault")
        person = get_person(store, restored_by_ref)
        require_competency(store, person, "signalling_technician", on)
        store.execute(
            "UPDATE wire_faults SET status = 'restored', restored_on = ?,"
            " restored_by_id = ?, restoration_note = ?,"
            " restoration_cost_cents = ? WHERE id = ?",
            (on.isoformat(), person["id"], note, cost_cents, fault["id"]),
        )
        store.audit(
            actor,
            "telegraph.fault.restore",
            "wire_circuit",
            int(fault["circuit_id"]),
            {"fault": fault["code"], "cost_cents": cost_cents},
        )
        view = _view(store, get_circuit(store, int(fault["circuit_id"])), on)
        view["fault"] = {
            "code": fault["code"],
            "status": "restored",
            "days_open": (on - date.fromisoformat(str(fault["reported_on"]))).days,
            "cost_cents": cost_cents,
        }
        return view


def list_circuits(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    station_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if kind is not None:
        require_choice(kind, KINDS, "kind")
    if status is not None:
        require_choice(status, tuple(STATUSES), "status")
    sql = "SELECT * FROM wire_circuits WHERE 1 = 1"
    params: list[Any] = []
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if station_ref is not None:
        station_id = get_station(store, station_ref)["id"]
        sql += " AND (station_a_id = ? OR station_b_id = ?)"
        params.extend([station_id, station_id])
    sql += " ORDER BY code"
    return [_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_circuit(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_circuit(store, ref), on or date.today())


def pair_reliance(
    store: Store,
    station_a_ref: str | int,
    station_b_ref: str | int,
    *,
    kind: str = "block_bell",
    on: date | None = None,
) -> dict[str, Any]:
    """Is there a working circuit of this kind between the two boxes?"""
    on = on or date.today()
    kind = require_choice(kind, KINDS, "kind")
    a = get_station(store, station_a_ref)
    b = get_station(store, station_b_ref)
    if a["id"] == b["id"]:
        raise ValidationError("reliance is between two different stations")
    views = [
        v
        for v in list_circuits(store, kind=kind, on=on)
        if {v["station_a"], v["station_b"]} == {a["code"], b["code"]}
    ]
    reliable = [v for v in views if v["reliable"]]
    return {
        "station_a": a["code"],
        "station_b": b["code"],
        "kind": kind,
        "on": on.isoformat(),
        "circuits": [v["code"] for v in views],
        "reliable": bool(reliable),
        "reliable_circuits": [v["code"] for v in reliable],
        "reasons": [
            {"circuit": v["code"], "reasons": v["reliance_reasons"]}
            for v in views
            if not v["reliable"]
        ],
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = [v for v in list_circuits(store, on=on) if v["status"] != "decommissioned"]
    return {
        "on": on.isoformat(),
        "test_overdue": [
            {"circuit": v["code"], "due_on": v["test_due_on"]}
            for v in views
            if v["test_overdue"]
        ],
        "never_tested": [v["code"] for v in views if v["last_test"] is None],
        "open_faults": [
            {"circuit": v["code"], **f} for v in views for f in v["open_faults"]
        ],
        "overdue_faults": [
            {"circuit": v["code"], **f}
            for v in views
            for f in v["open_faults"]
            if f["overdue"]
        ],
        "unreliable": [
            {"circuit": v["code"], "reasons": v["reliance_reasons"]}
            for v in views
            if not v["reliable"] and v["status"] == "in_use"
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_circuits(store, on=on)
    by_kind: dict[str, int] = {}
    for v in views:
        by_kind[str(v["kind"])] = by_kind.get(str(v["kind"]), 0) + 1
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "circuits": len(views),
        "by_kind": by_kind,
        "total_length_m": sum(int(v["length_m"]) for v in views),
        "pairs": sum(int(v["pairs"]) for v in views),
        "spare_pairs": sum(int(v["spare_pairs"]) for v in views),
        "reliable": sum(1 for v in views if v["reliable"]),
        "open_faults": due["open_faults"],
        "overdue_faults": due["overdue_faults"],
        "test_overdue": due["test_overdue"],
        "restored_faults": sum(int(v["restored_faults"]) for v in views),
        "restoration_cost_cents": sum(int(v["restoration_cost_cents"]) for v in views),
    }
