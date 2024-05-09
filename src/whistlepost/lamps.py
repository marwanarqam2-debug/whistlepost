"""Lamps: the lamp room, its oil, and who took which lamp out.

The tail lamp tells the signalman the train is complete, the
headlamp carries the headcode, signal lamps burn in the spectacle
plates, hand lamps go with the guard, platform lamps light the
station.  Each belongs to a home lamp room, oil or electric.

Fitness is derived, not asserted: in service, a passed service
within its kind's clock (train lamps trimmed weekly, a hand lamp
monthly), no open defect, and enough in the tank or battery at
that service to last a turn; servicing oil means trimming the
wick.  A failed service raises a defect and takes the lamp out of
service, as does a lamp returned damaged; empty or flat waits for
a passed service.  Defects close with a named remedy, after which
the lamp still owes a passed service: repaired is not proved.

Lamps are issued to one named person at a time, optionally for a
dated train, which carries one tail lamp and one headlamp.
Platform lamps stay fixed.  Issuing an oil lamp draws its paraffin
top-up from the home station's millilitre stock ledger: deliveries
in, issues out, never below nothing, low rooms listed early.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .trains import get_service
from .values import normalize_code, require_int_range, require_text

Ref = str | int
KINDS = ("tail", "head", "signal", "hand", "platform")
POWERS = ("oil", "electric")
STATUSES: dict[str, tuple[str, ...]] = {
    "in_service": ("out_of_service", "withdrawn"),
    "out_of_service": ("in_service", "withdrawn"),
    "withdrawn": (),
}
SEVERITIES = ("minor", "major", "critical")
DEFECT_DUE_DAYS = {"minor": 30, "major": 7, "critical": 1}
SERVICE_INTERVAL_DAYS = {"tail": 7, "head": 7, "signal": 14, "hand": 30, "platform": 30}
CAPACITY_ML = {"tail": 1000, "head": 1000, "signal": 750, "hand": 500, "platform": 1500}
MIN_FUEL_ML = {"tail": 200, "head": 200, "signal": 150, "hand": 100, "platform": 300}
ISSUE_FUEL_ML = {"tail": 250, "head": 250, "signal": 200, "hand": 150, "platform": 0}
MIN_BATTERY_PERCENT = 20
LOW_STOCK_ML = 2000
CONDITIONS = ("good", "damaged", "empty", "flat_battery")


def _require_choice(value: str, choices: tuple[str, ...], what: str) -> str:
    if value not in choices:
        raise ValidationError(f"{what} must be one of {', '.join(choices)}")
    return value


def get_lamp(store: Store, ref: Ref) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "lamps", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such lamp: {ref!r}")
    return row


def _last_service(store: Store, lamp_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT s.*, p.code AS serviced_by_code FROM lamp_services s"
        " JOIN people p ON p.id = s.serviced_by_id"
        " WHERE s.lamp_id = ? ORDER BY s.on_date DESC, s.id DESC",
        (lamp_id,),
    )


def _open_defects(store: Store, lamp_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT d.*, p.code AS reported_by_code FROM lamp_defects d"
        " JOIN people p ON p.id = d.reported_by_id"
        " WHERE d.lamp_id = ? AND d.status = 'open' ORDER BY d.due_on, d.id",
        (lamp_id,),
    )


def _open_issue(store: Store, lamp_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT i.*, p.code AS holder_code, s.code AS service_code"
        " FROM lamp_issues i JOIN people p ON p.id = i.holder_id"
        " LEFT JOIN services s ON s.id = i.service_id"
        " WHERE i.lamp_id = ? AND i.returned_on IS NULL"
        " ORDER BY i.out_on DESC, i.id DESC",
        (lamp_id,),
    )


def _pick(row: dict[str, Any], spec: str) -> dict[str, Any]:
    view: dict[str, Any] = {}
    for field in spec.split():
        out, _, src = field.partition(":")
        value = row[src or out]
        view[out] = bool(value) if out == "wick_trimmed" else value
    return view


def _defect_view(row: dict[str, Any], on: date) -> dict[str, Any]:
    view = _pick(
        row,
        "code severity description reported_on"
        " reported_by:reported_by_code due_on status",
    )
    view["overdue"] = str(row["due_on"]) < on.isoformat()
    return view


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    station = get_station(store, int(row["station_id"]))["code"]
    service = _last_service(store, int(row["id"]))
    defects = _open_defects(store, int(row["id"]))
    issue = _open_issue(store, int(row["id"]))
    service_due = None
    if service is not None:
        service_due = date.fromisoformat(str(service["on_date"])) + timedelta(
            days=SERVICE_INTERVAL_DAYS[str(row["kind"])]
        )
    reasons: list[str] = []
    if row["status"] != "in_service":
        reasons.append(f"lamp is {row['status']}")
    if service is None:
        reasons.append("never serviced")
    elif service["result"] != "pass":
        reasons.append(f"last service failed on {service['on_date']}")
    elif service_due is not None and service_due < on:
        reasons.append(f"service fell due {service_due.isoformat()}")
    if service is not None:
        level, floor, wording = (
            (
                service["fuel_level_ml"],
                MIN_FUEL_ML[str(row["kind"])],
                "only {level}ml in the tank at last service; fill it",
            )
            if row["power"] == "oil"
            else (
                service["battery_percent"],
                MIN_BATTERY_PERCENT,
                "battery at {level}% at last service; charge it",
            )
        )
        if level is not None and int(level) < floor:
            reasons.append(wording.format(level=level) + " before a turn")
    for defect in defects:
        reasons.append(f"open {defect['severity']} defect {defect['code']}")
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "power": row["power"],
        "home_station": station,
        "status": row["status"],
        "registered_on": row["registered_on"],
        "last_service": (
            _pick(
                service,
                "code on:on_date by:serviced_by_code result fuel_level_ml"
                " battery_percent wick_trimmed",
            )
            if service
            else None
        ),
        "service_due_on": service_due.isoformat() if service_due else None,
        "open_defects": [_defect_view(d, on) for d in defects],
        "issued_to": (
            _pick(
                issue, "person:holder_code service:service_code" " since:out_on fuel_ml"
            )
            if issue
            else None
        ),
        "fit": not reasons,
        "fitness_reasons": reasons,
    }


def add_lamp(
    store: Store,
    actor: str | None,
    *,
    code: str,
    kind: str,
    power: str,
    station_ref: Ref,
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="lamp code")
    _require_choice(kind, KINDS, "kind")
    _require_choice(power, POWERS, "power")
    registered_on = registered_on or date.today()
    with store.write():
        station_id = int(get_station(store, station_ref)["id"])
        if store.one("SELECT id FROM lamps WHERE code = ?", (code,)):
            raise ConflictError(f"lamp {code} already exists")
        lamp_id = store.execute(
            "INSERT INTO lamps (code, kind, power, station_id,"
            " status, registered_on, created_at)"
            " VALUES (?, ?, ?, ?, 'in_service', ?, ?)",
            (
                code,
                kind,
                power,
                station_id,
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "lamp.add",
            "lamps",
            lamp_id,
            {"code": code, "kind": kind, "power": power},
        )
        return _view(store, get_lamp(store, lamp_id), registered_on)


def set_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="status reason", max_len=300)
    if status == "out_of_service":
        raise ValidationError("report a defect instead of setting the status")
    if status == "in_service":
        raise ValidationError(
            "a lamp returns to service through a remedied defect"
            " and a passed service"
        )
    with store.write():
        row = get_lamp(store, ref)
        check_transition("lamp", str(row["status"]), status, STATUSES)
        if _open_issue(store, int(row["id"])) is not None:
            raise ConflictError(f"{row['code']} is issued out; take it back first")
        if _open_defects(store, int(row["id"])):
            raise ConflictError(
                f"{row['code']} has an open defect; remedy it before withdrawing"
            )
        store.execute("UPDATE lamps SET status = ? WHERE id = ?", (status, row["id"]))
        store.audit(
            actor,
            "lamp.status",
            "lamps",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_lamp(store, int(row["id"])), on)


def _insert_defect(
    store: Store,
    actor: str,
    row: dict[str, Any],
    *,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    service_id: int | None = None,
) -> str:
    code = next_code(store, "lamp_defects", "LDFT")
    due = on + timedelta(days=DEFECT_DUE_DAYS[severity])
    defect_id = store.execute(
        "INSERT INTO lamp_defects (code, lamp_id, service_id, reported_by_id,"
        " severity, description, reported_on, due_on, status, remedied_on,"
        " remedied_by_id, remedy_note, cost_cents, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', NULL, NULL, '', 0, ?)",
        (
            code,
            row["id"],
            service_id,
            reported_by_id,
            severity,
            description,
            on.isoformat(),
            due.isoformat(),
            now_iso(),
        ),
    )
    store.execute(
        "UPDATE lamps SET status = 'out_of_service' WHERE id = ?", (row["id"],)
    )
    store.audit(
        actor,
        "lamp.defect.report",
        "lamp_defects",
        defect_id,
        {"code": code, "lamp": row["code"], "severity": severity},
    )
    return code


def record_service(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    result: str,
    fuel_level_ml: int | None = None,
    battery_percent: int | None = None,
    wick_trimmed: bool = False,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    _require_choice(result, ("pass", "fail"), "service result")
    if fuel_level_ml is not None:
        fuel_level_ml = require_int_range(
            fuel_level_ml, what="fuel_level_ml", low=0, high=100_000
        )
    if battery_percent is not None:
        battery_percent = require_int_range(
            battery_percent, what="battery_percent", low=0, high=100
        )
    on = on or date.today()
    if result == "fail" and not note.strip():
        raise ValidationError("a failed service says what failed")
    with store.write():
        row = get_lamp(store, ref)
        if row["status"] == "withdrawn":
            raise ConflictError(f"{row['code']} is withdrawn")
        for wrong_power, present, message in (
            ("oil", battery_percent is not None, "no battery to record"),
            ("electric", fuel_level_ml is not None, "no tank to record"),
            ("electric", wick_trimmed, "no wick to trim"),
        ):
            if row["power"] == wrong_power and present:
                raise ValidationError(f"an {wrong_power} lamp has {message}")
        if fuel_level_ml is not None and fuel_level_ml > CAPACITY_ML[str(row["kind"])]:
            raise ValidationError(
                f"a {row['kind']} lamp holds {CAPACITY_ML[str(row['kind'])]}ml;"
                f" {fuel_level_ml}ml will not go in"
            )
        if result == "pass" and row["power"] == "oil":
            if not wick_trimmed:
                raise ValidationError(
                    "servicing an oil lamp means trimming the wick;"
                    " record the trim or the failure"
                )
            if fuel_level_ml is None:
                raise ValidationError(
                    "a passed oil service records the fuel level left in the tank"
                )
        if result == "pass" and row["power"] == "electric" and battery_percent is None:
            raise ValidationError(
                "a passed electric service records the battery percent"
            )
        by_id = int(get_person(store, by_ref)["id"])
        code = next_code(store, "lamp_services", "LSRV")
        service_id = store.execute(
            "INSERT INTO lamp_services (code, lamp_id, serviced_by_id, on_date,"
            " result, fuel_level_ml, battery_percent, wick_trimmed, note,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                by_id,
                on.isoformat(),
                result,
                fuel_level_ml,
                battery_percent,
                1 if wick_trimmed else 0,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "lamp.service",
            "lamp_services",
            service_id,
            {"code": code, "lamp": row["code"], "result": result},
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
                service_id=service_id,
            )
        elif row["status"] == "out_of_service" and not _open_defects(
            store, int(row["id"])
        ):
            store.execute(
                "UPDATE lamps SET status = 'in_service' WHERE id = ?", (row["id"],)
            )
        return _view(store, get_lamp(store, int(row["id"])), on)


def report_defect(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    severity: str,
    description: str,
    by_ref: Ref,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    _require_choice(severity, SEVERITIES, "severity")
    description = require_text(description, what="defect description", max_len=500)
    on = on or date.today()
    with store.write():
        row = get_lamp(store, ref)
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
        return _view(store, get_lamp(store, int(row["id"])), on)


def remedy_defect(
    store: Store,
    actor: str | None,
    defect_code: str,
    *,
    by_ref: Ref,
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
            "SELECT * FROM lamp_defects WHERE code = ?",
            (defect_code.strip().upper(),),
        )
        if defect is None:
            raise NotFoundError(f"no such lamp defect: {defect_code!r}")
        if defect["status"] != "open":
            raise ConflictError(f"defect {defect['code']} is already remedied")
        if on.isoformat() < str(defect["reported_on"]):
            raise ValidationError("a defect cannot be remedied before it is reported")
        by_id = int(get_person(store, by_ref)["id"])
        store.execute(
            "UPDATE lamp_defects SET status = 'remedied', remedied_on = ?,"
            " remedied_by_id = ?, remedy_note = ?, cost_cents = ? WHERE id = ?",
            (on.isoformat(), by_id, remedy_note, cost_cents, defect["id"]),
        )
        store.audit(
            actor,
            "lamp.defect.remedy",
            "lamp_defects",
            int(defect["id"]),
            {"code": defect["code"], "cost_cents": cost_cents},
        )
        return _view(store, get_lamp(store, int(defect["lamp_id"])), on)


def fuel_balance_ml(store: Store, station_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(delta_ml), 0) AS balance"
        " FROM lamp_fuel_ledger WHERE station_id = ?",
        (station_id,),
    )
    return int(row["balance"]) if row else 0


def _fuel_view(store: Store, station: dict[str, Any], on: date) -> dict[str, Any]:
    station_id = int(station["id"])
    totals = store.one(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'delivery' THEN delta_ml END), 0)"
        " AS delivered, COALESCE(SUM(CASE WHEN kind = 'issue' THEN -delta_ml"
        " END), 0) AS issued FROM lamp_fuel_ledger"
        " WHERE station_id = ?",
        (station_id,),
    )
    balance = fuel_balance_ml(store, station_id)
    return {
        "station": station["code"],
        "on": on.isoformat(),
        "balance_ml": balance,
        "low_stock": balance < LOW_STOCK_ML,
        "delivered_ml": int(totals["delivered"]) if totals else 0,
        "issued_ml": int(totals["issued"]) if totals else 0,
    }


def _insert_ledger(
    store: Store,
    actor: str,
    *,
    station_id: int,
    kind: str,
    delta_ml: int,
    by_id: int,
    on: date,
    note: str = "",
    cost_cents: int = 0,
    lamp_issue_id: int | None = None,
) -> str:
    code = next_code(store, "lamp_fuel_ledger", "LFUL")
    ledger_id = store.execute(
        "INSERT INTO lamp_fuel_ledger (code, station_id, kind, delta_ml,"
        " lamp_issue_id, recorded_by_id, on_date, cost_cents, note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            station_id,
            kind,
            delta_ml,
            lamp_issue_id,
            by_id,
            on.isoformat(),
            cost_cents,
            note.strip()[:300],
            now_iso(),
        ),
    )
    store.audit(
        actor,
        f"lamp.fuel.{kind}",
        "lamp_fuel_ledger",
        ledger_id,
        {"code": code, "delta_ml": delta_ml, "cost_cents": cost_cents},
    )
    return code


def deliver_fuel(
    store: Store,
    actor: str | None,
    station_ref: Ref,
    *,
    ml: int,
    by_ref: Ref,
    cost_cents: int = 0,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    ml = require_int_range(ml, what="ml", low=1, high=10_000_000)
    cost_cents = require_int_range(
        cost_cents, what="cost_cents", low=0, high=10_000_000
    )
    on = on or date.today()
    with store.write():
        station = get_station(store, station_ref)
        by_id = int(get_person(store, by_ref)["id"])
        _insert_ledger(
            store,
            actor,
            station_id=int(station["id"]),
            kind="delivery",
            delta_ml=ml,
            by_id=by_id,
            on=on,
            note=note,
            cost_cents=cost_cents,
        )
        return _fuel_view(store, station, on)


def fuel_report(
    store: Store,
    station_ref: Ref | None = None,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    on = on or date.today()
    if station_ref is not None:
        return _fuel_view(store, get_station(store, station_ref), on)
    stations = store.all(
        "SELECT * FROM stations WHERE id IN"
        " (SELECT station_id FROM lamps WHERE power = 'oil'"
        "  AND status != 'withdrawn')"
        " OR id IN (SELECT station_id FROM lamp_fuel_ledger) ORDER BY code"
    )
    views = [_fuel_view(store, station, on) for station in stations]
    return {
        "on": on.isoformat(),
        "stations": views,
        "balance_ml": sum(v["balance_ml"] for v in views),
        "low_stock": [v["station"] for v in views if v["low_stock"]],
    }


def issue_lamp(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    holder_ref: Ref,
    service_ref: Ref | None = None,
    fuel_ml: int | None = None,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if fuel_ml is not None:
        fuel_ml = require_int_range(fuel_ml, what="fuel_ml", low=0, high=100_000)
    on = on or date.today()
    with store.write():
        row = get_lamp(store, ref)
        if row["kind"] == "platform":
            raise ValidationError(
                "a platform lamp stays where it is fixed; it is not issued"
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
        service_id: int | None = None
        if service_ref is not None:
            service = get_service(store, service_ref, on=on)
            if service["status"] == "cancelled":
                raise ConflictError(
                    f"service {service['code']} on {on.isoformat()} is cancelled;"
                    " it needs no lamp"
                )
            service_id = int(service["id"])
            if row["kind"] in ("tail", "head"):
                clash = store.one(
                    "SELECT l.code FROM lamp_issues i JOIN lamps l"
                    " ON l.id = i.lamp_id WHERE i.service_id = ?"
                    " AND i.returned_on IS NULL AND l.kind = ?",
                    (service_id, row["kind"]),
                )
                if clash:
                    raise ConflictError(
                        f"service {service['code']} already carries"
                        f" {row['kind']} lamp {clash['code']}; a train has one"
                    )
        if row["power"] == "electric":
            if fuel_ml:
                raise ValidationError("an electric lamp draws no paraffin")
            drawn = 0
        else:
            drawn = ISSUE_FUEL_ML[str(row["kind"])] if fuel_ml is None else fuel_ml
            balance = fuel_balance_ml(store, int(row["station_id"]))
            if drawn > balance:
                station = get_station(store, int(row["station_id"]))["code"]
                raise ConflictError(
                    f"{station} lamp room holds {balance}ml; issuing"
                    f" {row['code']} draws {drawn}ml -- take a delivery first"
                )
        code = next_code(store, "lamp_issues", "LISS")
        issue_id = store.execute(
            "INSERT INTO lamp_issues (code, lamp_id, holder_id, service_id,"
            " fuel_ml, out_on, returned_on, condition_in, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
            (
                code,
                row["id"],
                int(holder["id"]),
                service_id,
                drawn,
                on.isoformat(),
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "lamp.issue",
            "lamp_issues",
            issue_id,
            {
                "code": code,
                "lamp": row["code"],
                "holder": holder["code"],
                "fuel_ml": drawn,
            },
        )
        if drawn:
            _insert_ledger(
                store,
                actor,
                station_id=int(row["station_id"]),
                kind="issue",
                delta_ml=-drawn,
                by_id=int(holder["id"]),
                on=on,
                note=f"top-up for {row['code']} issued to {holder['code']}",
                lamp_issue_id=issue_id,
            )
        return _view(store, get_lamp(store, int(row["id"])), on)


def return_lamp(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    condition_in: str = "good",
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    _require_choice(condition_in, CONDITIONS, "condition")
    on = on or date.today()
    if condition_in == "damaged" and not note.strip():
        raise ValidationError("a lamp returned damaged says what is damaged")
    with store.write():
        row = get_lamp(store, ref)
        if condition_in == "empty" and row["power"] != "oil":
            raise ValidationError("an electric lamp comes back flat, not empty")
        if condition_in == "flat_battery" and row["power"] != "electric":
            raise ValidationError("an oil lamp comes back empty, not flat")
        issue = _open_issue(store, int(row["id"]))
        if issue is None:
            raise ConflictError(f"{row['code']} is not issued out")
        if on.isoformat() < str(issue["out_on"]):
            raise ValidationError("a lamp cannot come back before it went out")
        store.execute(
            "UPDATE lamp_issues SET returned_on = ?, condition_in = ?,"
            " note = CASE WHEN ? = '' THEN note ELSE ? END WHERE id = ?",
            (on.isoformat(), condition_in, note.strip(), note.strip(), issue["id"]),
        )
        store.audit(
            actor,
            "lamp.return",
            "lamp_issues",
            int(issue["id"]),
            {"code": issue["code"], "lamp": row["code"], "condition_in": condition_in},
        )
        if condition_in == "damaged":
            _insert_defect(
                store,
                actor,
                row,
                severity="major",
                description=note.strip()[:300],
                reported_by_id=int(issue["holder_id"]),
                on=on,
            )
        elif condition_in in ("empty", "flat_battery"):
            # Nothing broken, but nothing to burn: waits for a service.
            store.execute(
                "UPDATE lamps SET status = 'out_of_service' WHERE id = ?", (row["id"],)
            )
        return _view(store, get_lamp(store, int(row["id"])), on)


def list_lamps(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    power: str | None = None,
    station_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    for value, column, choices in (
        (status, "status", tuple(STATUSES)),
        (kind, "kind", KINDS),
        (power, "power", POWERS),
    ):
        if value is not None:
            _require_choice(value, choices, column)
            clauses.append(f"{column} = ?")
            params.append(value)
    if station_ref is not None:
        clauses.append("station_id = ?")
        params.append(int(get_station(store, station_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM lamps{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_view(store, row, on) for row in rows]


def _history(store: Store, sql: str, lamp_id: int, spec: str) -> list[dict[str, Any]]:
    return [_pick(row, spec) for row in store.all(sql, (lamp_id,))]


def show_lamp(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_lamp(store, ref)
    view = _view(store, row, on)
    lamp_id = int(row["id"])
    view["services"] = _history(
        store,
        "SELECT * FROM lamp_services WHERE lamp_id = ? ORDER BY on_date, id",
        lamp_id,
        "code on:on_date result fuel_level_ml battery_percent" " wick_trimmed note",
    )
    view["defects"] = _history(
        store,
        "SELECT * FROM lamp_defects WHERE lamp_id = ? ORDER BY reported_on, id",
        lamp_id,
        "code severity description reported_on due_on status remedied_on"
        " remedy_note cost_cents",
    )
    view["issues"] = _history(
        store,
        "SELECT i.*, p.code AS holder_code, s.code AS service_code"
        " FROM lamp_issues i JOIN people p ON p.id = i.holder_id"
        " LEFT JOIN services s ON s.id = i.service_id"
        " WHERE i.lamp_id = ? ORDER BY i.out_on, i.id",
        lamp_id,
        "code holder:holder_code service:service_code fuel_ml out_on"
        " returned_on condition_in",
    )
    return view


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    lamps = list_lamps(store, on=on)
    unfit = [
        {"lamp": v["code"], "kind": v["kind"], "reasons": v["fitness_reasons"]}
        for v in lamps
        if v["status"] != "withdrawn" and not v["fit"]
    ]
    overdue = [
        {"lamp": v["code"], **d}
        for v in lamps
        for d in v["open_defects"]
        if d["overdue"]
    ]
    fuel = fuel_report(store, on=on)
    return {
        "on": on.isoformat(),
        "unfit_lamps": unfit,
        "overdue_defects": overdue,
        "low_fuel_stock": fuel["low_stock"],
        "count": len(unfit) + len(overdue) + len(fuel["low_stock"]),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    lamps = list_lamps(store, on=on)
    counters: dict[str, dict[str, int]] = {"kind": {}, "status": {}}
    for view in lamps:
        for field, counts in counters.items():
            counts[view[field]] = counts.get(view[field], 0) + 1
    defects = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0)"
        " AS cost FROM lamp_defects WHERE status = 'remedied'"
    )
    issues = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(fuel_ml), 0) AS fuel" " FROM lamp_issues"
    )
    fuel = fuel_report(store, on=on)
    return {
        "on": on.isoformat(),
        "lamps": len(lamps),
        "by_kind": counters["kind"],
        "by_status": counters["status"],
        "fit": sum(1 for v in lamps if v["fit"]),
        "issued_out": sum(1 for v in lamps if v["issued_to"] is not None),
        "issues": int(issues["n"]) if issues else 0,
        "fuel_issued_ml": int(issues["fuel"]) if issues else 0,
        "fuel_balance_ml": fuel["balance_ml"],
        "low_fuel_stock": fuel["low_stock"],
        "defects_remedied": int(defects["n"]) if defects else 0,
        "defect_cost_cents": int(defects["cost"]) if defects else 0,
    }
