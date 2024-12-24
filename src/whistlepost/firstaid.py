"""First aid: defibrillators, kits, checks and qualified people.

When a visitor collapses on the platform, the railway has minutes.
The defibrillator on the station wall is only useful if its pads
are in date, its battery is alive, somebody checked it this week,
and -- after the last time it was used -- somebody replaced the
pads.  This module keeps that chain honest.

Units are AEDs, first-aid kits, burns kits and eyewash stations,
placed at a station or in a building.  An AED is registered by
serial number with pad and battery expiry dates; a kit by the
date its contents were last made complete.  Checks run on the
interval the unit demands -- weekly for an AED, monthly for a
kit -- and a check that finds a fault takes the unit out of
service until a later check passes it.  Using an AED records the
shocks delivered and puts the unit into ``awaiting_pads``: it does
not return to the wall, on paper or in fact, until new pads with
a future expiry are recorded.  Using a kit records what was taken
and flags the restock it needs.

People carry first-aid qualifications with expiry dates, and the
coverage report names the stations with no AED, the units whose
checks are overdue, the pads and batteries expiring soon, and
the qualified first aiders whose certificates are running out --
the list the safety officer works from each month.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ConflictError, ValidationError
from .line import get_station, list_stations
from .mutations import require_actor
from .store import Store, now_iso
from .store import get_record as _get
from .values import normalize_code, require_choice, require_int_range, require_text

Ref = str | int

UNIT_KINDS = ("aed", "first_aid_kit", "burns_kit", "eyewash")
CHECK_INTERVAL_DAYS = {
    "aed": 7,
    "first_aid_kit": 30,
    "burns_kit": 30,
    "eyewash": 30,
}
UNIT_STATUSES = ("in_service", "fault", "awaiting_pads", "retired")
CHECK_RESULTS = ("ok", "fault")
QUALIFICATIONS = (
    "emergency_first_aid",
    "first_aid_at_work",
    "paediatric",
    "mental_health",
)
QUALIFICATION_YEARS = 3


def get_unit(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "firstaid_units", ref, "first-aid unit")


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def _latest_check(store: Store, unit_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM firstaid_checks WHERE unit_id = ?"
        " ORDER BY checked_on DESC, id DESC LIMIT 1",
        (unit_id,),
    )


def _unit_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    station = (
        get_station(store, int(row["station_id"]))
        if row["station_id"] is not None
        else None
    )
    latest = _latest_check(store, int(row["id"]))
    interval = CHECK_INTERVAL_DAYS[str(row["kind"])]
    next_due = None
    overdue_days = None
    if latest is not None:
        due = date.fromisoformat(str(latest["checked_on"])) + timedelta(days=interval)
        next_due = due.isoformat()
        overdue_days = max((on - due).days, 0)
    pads_expired = bool(
        row["pads_expires_on"] and str(row["pads_expires_on"]) < on.isoformat()
    )
    battery_expired = bool(
        row["battery_expires_on"] and str(row["battery_expires_on"]) < on.isoformat()
    )
    ready = (
        row["status"] == "in_service"
        and not pads_expired
        and not battery_expired
        and overdue_days == 0
        and latest is not None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "station": station["code"] if station else None,
        "location": row["location"],
        "serial_no": row["serial_no"] or None,
        "status": row["status"],
        "pads_expires_on": row["pads_expires_on"],
        "battery_expires_on": row["battery_expires_on"],
        "contents_complete_on": row["contents_complete_on"],
        "last_checked_on": latest["checked_on"] if latest else None,
        "last_check_result": latest["result"] if latest else None,
        "next_check_due": next_due,
        "check_overdue_days": overdue_days,
        "pads_expired": pads_expired,
        "battery_expired": battery_expired,
        "ready": ready,
        "notes": row["notes"] or None,
    }


def add_unit(
    store: Store,
    actor: str | None,
    *,
    code: str,
    kind: str,
    location: str,
    station_ref: Ref | None = None,
    serial_no: str = "",
    pads_expires_on: date | None = None,
    battery_expires_on: date | None = None,
    contents_complete_on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="first-aid unit code")
    require_choice(kind, UNIT_KINDS, "kind")
    location = require_text(location, what="location", max_len=120)
    if kind == "aed":
        if not serial_no.strip():
            raise ValidationError("an AED is registered by its serial number")
        if pads_expires_on is None or battery_expires_on is None:
            raise ValidationError(
                "an AED is registered with pad and battery expiry dates"
            )
    elif pads_expires_on is not None or battery_expires_on is not None:
        raise ValidationError(f"a {kind} has no pads or battery to expire")
    with store.write():
        if store.one("SELECT id FROM firstaid_units WHERE code = ?", (code,)):
            raise ConflictError(f"first-aid unit code {code} already exists")
        if serial_no.strip() and store.one(
            "SELECT id FROM firstaid_units WHERE serial_no = ?",
            (serial_no.strip(),),
        ):
            raise ConflictError(
                f"serial number {serial_no.strip()} is already registered"
            )
        station = get_station(store, station_ref) if station_ref else None
        unit_id = store.execute(
            "INSERT INTO firstaid_units (code, kind, station_id, location,"
            " serial_no, pads_expires_on, battery_expires_on,"
            " contents_complete_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                station["id"] if station else None,
                location,
                serial_no.strip(),
                pads_expires_on.isoformat() if pads_expires_on else None,
                battery_expires_on.isoformat() if battery_expires_on else None,
                contents_complete_on.isoformat() if contents_complete_on else None,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor, "firstaid.unit_add", "firstaid_unit", unit_id, {"code": code}
        )
        return _unit_view(store, get_unit(store, unit_id))


def list_units(
    store: Store,
    *,
    kind: str | None = None,
    station_ref: Ref | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if kind is not None:
        require_choice(kind, UNIT_KINDS, "kind")
    if status is not None:
        require_choice(status, UNIT_STATUSES, "status")
    rows = store.all("SELECT * FROM firstaid_units ORDER BY code")
    if station_ref is not None:
        station = get_station(store, station_ref)
        rows = [r for r in rows if r["station_id"] == station["id"]]
    if kind is not None:
        rows = [r for r in rows if r["kind"] == kind]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_unit_view(store, r, on) for r in rows]


def show_unit(store: Store, ref: Ref, on: date | None = None) -> dict[str, Any]:
    row = get_unit(store, ref)
    view = _unit_view(store, row, on)
    view["checks"] = [
        {
            "checked_on": c["checked_on"],
            "checker": c["checker"],
            "result": c["result"],
            "notes": c["notes"] or None,
        }
        for c in store.all(
            "SELECT * FROM firstaid_checks WHERE unit_id = ?"
            " ORDER BY checked_on, id",
            (row["id"],),
        )
    ]
    view["uses"] = [
        {
            "used_on": u["used_on"],
            "summary": u["summary"],
            "shocks_delivered": u["shocks_delivered"],
            "items_taken": u["items_taken"] or None,
            "restocked_on": u["restocked_on"],
        }
        for u in store.all(
            "SELECT * FROM firstaid_uses WHERE unit_id = ?" " ORDER BY used_on, id",
            (row["id"],),
        )
    ]
    return view


def check_unit(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    checker: str,
    result: str,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    checker = require_text(checker, what="checker", max_len=80)
    require_choice(result, CHECK_RESULTS, "check result")
    if result == "fault" and not notes.strip():
        raise ValidationError("a fault check says what is wrong")
    on = on or date.today()
    with store.write():
        row = get_unit(store, ref)
        if row["status"] == "retired":
            raise ConflictError(f"unit {row['code']} is retired; it is not checked")
        if row["status"] == "awaiting_pads" and result == "ok":
            raise ConflictError(
                f"unit {row['code']} is awaiting pads; a check cannot pass"
                " it back into service -- record the new pads"
            )
        latest = _latest_check(store, int(row["id"]))
        if latest is not None and on.isoformat() < str(latest["checked_on"]):
            raise ConflictError(
                f"unit {row['code']} was checked on {latest['checked_on']};"
                " checks are not backdated over a newer one"
            )
        check_id = store.execute(
            "INSERT INTO firstaid_checks (unit_id, checked_on, checker,"
            " result, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (row["id"], on.isoformat(), checker, result, notes.strip(), now_iso()),
        )
        new_status = "in_service" if result == "ok" else "fault"
        if row["status"] != "awaiting_pads":
            store.execute(
                "UPDATE firstaid_units SET status = ? WHERE id = ?",
                (new_status, row["id"]),
            )
        store.audit(
            actor,
            "firstaid.check",
            "firstaid_unit",
            int(row["id"]),
            {"code": row["code"], "result": result},
        )
        view = _unit_view(store, get_unit(store, int(row["id"])), on)
        view["check_id"] = check_id
        return view


def record_use(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    summary: str,
    shocks_delivered: int | None = None,
    items_taken: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    summary = require_text(summary, what="use summary", max_len=500)
    if shocks_delivered is not None:
        require_int_range(shocks_delivered, what="shocks delivered", low=0, high=100)
    on = on or date.today()
    with store.write():
        row = get_unit(store, ref)
        if row["status"] != "in_service":
            raise ConflictError(
                f"unit {row['code']} is {row['status']};"
                " only an in-service unit is used"
            )
        if row["kind"] == "aed" and shocks_delivered is None:
            raise ValidationError(
                "an AED use records the shocks delivered (zero counts)"
            )
        if row["kind"] != "aed" and shocks_delivered is not None:
            raise ValidationError(f"a {row['kind']} delivers no shocks")
        if row["kind"] != "aed" and not items_taken.strip():
            raise ValidationError("a kit use records what was taken from it")
        use_id = store.execute(
            "INSERT INTO firstaid_uses (unit_id, used_on, summary,"
            " shocks_delivered, items_taken, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                on.isoformat(),
                summary,
                shocks_delivered,
                items_taken.strip(),
                now_iso(),
            ),
        )
        if row["kind"] == "aed":
            store.execute(
                "UPDATE firstaid_units SET status = 'awaiting_pads'" " WHERE id = ?",
                (row["id"],),
            )
        store.audit(
            actor,
            "firstaid.use",
            "firstaid_unit",
            int(row["id"]),
            {"code": row["code"], "shocks": shocks_delivered},
        )
        view = _unit_view(store, get_unit(store, int(row["id"])), on)
        view["use_id"] = use_id
        view["restock_needed"] = row["kind"] != "aed"
        return view


def replace_pads(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    pads_expires_on: date,
    battery_expires_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if pads_expires_on <= on:
        raise ValidationError("the new pads expire before they are fitted")
    if battery_expires_on is not None and battery_expires_on <= on:
        raise ValidationError("the new battery expires before it is fitted")
    with store.write():
        row = get_unit(store, ref)
        if row["kind"] != "aed":
            raise ConflictError(
                f"unit {row['code']} is a {row['kind']}; it has no pads"
            )
        if row["status"] == "retired":
            raise ConflictError(f"unit {row['code']} is retired")
        store.execute(
            "UPDATE firstaid_units SET pads_expires_on = ?,"
            " battery_expires_on = COALESCE(?, battery_expires_on),"
            " status = 'in_service' WHERE id = ?",
            (
                pads_expires_on.isoformat(),
                battery_expires_on.isoformat() if battery_expires_on else None,
                row["id"],
            ),
        )
        store.audit(
            actor,
            "firstaid.pads_replace",
            "firstaid_unit",
            int(row["id"]),
            {"code": row["code"], "pads_expires_on": pads_expires_on.isoformat()},
        )
        return _unit_view(store, get_unit(store, int(row["id"])), on)


def restock_kit(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_unit(store, ref)
        if row["kind"] == "aed":
            raise ConflictError(
                f"unit {row['code']} is an AED; it is returned to service"
                " by replacing its pads, not restocking"
            )
        open_uses = store.all(
            "SELECT id FROM firstaid_uses WHERE unit_id = ?"
            " AND restocked_on IS NULL",
            (row["id"],),
        )
        for use in open_uses:
            store.execute(
                "UPDATE firstaid_uses SET restocked_on = ? WHERE id = ?",
                (on.isoformat(), use["id"]),
            )
        store.execute(
            "UPDATE firstaid_units SET contents_complete_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "firstaid.restock",
            "firstaid_unit",
            int(row["id"]),
            {"code": row["code"], "uses_restocked": len(open_uses)},
        )
        view = _unit_view(store, get_unit(store, int(row["id"])), on)
        view["uses_restocked"] = len(open_uses)
        return view


def retire_unit(
    store: Store, actor: str | None, ref: Ref, *, reason: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="retirement reason")
    with store.write():
        row = get_unit(store, ref)
        if row["status"] == "retired":
            raise ConflictError(f"unit {row['code']} is already retired")
        store.execute(
            "UPDATE firstaid_units SET status = 'retired', notes = ?" " WHERE id = ?",
            (f"{row['notes']} retired: {reason}".strip(), row["id"]),
        )
        store.audit(
            actor,
            "firstaid.retire",
            "firstaid_unit",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _unit_view(store, get_unit(store, int(row["id"])))


def record_qualification(
    store: Store,
    actor: str | None,
    person_ref: Ref,
    *,
    qualification: str,
    completed_on: date,
    expires_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(qualification, QUALIFICATIONS, "qualification")
    expires = expires_on or _add_years(completed_on, QUALIFICATION_YEARS)
    if expires <= completed_on:
        raise ValidationError("the qualification expires before it was earned")
    with store.write():
        person = get_person(store, person_ref)
        qual_id = store.execute(
            "INSERT INTO firstaid_qualifications (person_id, qualification,"
            " completed_on, expires_on, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                person["id"],
                qualification,
                completed_on.isoformat(),
                expires.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "firstaid.qualification",
            "firstaid_qualification",
            qual_id,
            {"person": person["code"], "qualification": qualification},
        )
        return {
            "id": qual_id,
            "person": person["code"],
            "person_name": person["name"],
            "qualification": qualification,
            "completed_on": completed_on.isoformat(),
            "expires_on": expires.isoformat(),
        }


def list_first_aiders(
    store: Store, *, on: date | None = None, current_only: bool = True
) -> list[dict[str, Any]]:
    on = on or date.today()
    rows = store.all("SELECT * FROM firstaid_qualifications ORDER BY expires_on, id")
    views = []
    for row in rows:
        person = get_person(store, int(row["person_id"]))
        current = str(row["expires_on"]) >= on.isoformat()
        if current_only and not current:
            continue
        views.append(
            {
                "person": person["code"],
                "person_name": person["name"],
                "qualification": row["qualification"],
                "completed_on": row["completed_on"],
                "expires_on": row["expires_on"],
                "current": current,
            }
        )
    return views


def firstaid_due(
    store: Store, *, on: date | None = None, within_days: int = 90
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=730)
    horizon = (on + timedelta(days=within_days)).isoformat()
    units = [
        _unit_view(store, r, on)
        for r in store.all(
            "SELECT * FROM firstaid_units WHERE status != 'retired'" " ORDER BY code"
        )
    ]
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "never_checked": [u for u in units if u["last_checked_on"] is None],
        "check_overdue": [
            u
            for u in units
            if u["check_overdue_days"] and int(u["check_overdue_days"]) > 0
        ],
        "not_ready": [u for u in units if not u["ready"]],
        "pads_expiring": [
            u
            for u in units
            if u["pads_expires_on"]
            and on.isoformat() <= str(u["pads_expires_on"]) <= horizon
        ],
        "batteries_expiring": [
            u
            for u in units
            if u["battery_expires_on"]
            and on.isoformat() <= str(u["battery_expires_on"]) <= horizon
        ],
        "qualifications_expiring": [
            q
            for q in list_first_aiders(store, on=on, current_only=False)
            if on.isoformat() <= str(q["expires_on"]) <= horizon
        ],
    }


def firstaid_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    units = list_units(store, on=to_date)
    live = [u for u in units if u["status"] != "retired"]
    by_kind: dict[str, int] = {}
    for unit in live:
        by_kind[str(unit["kind"])] = by_kind.get(str(unit["kind"]), 0) + 1
    aed_stations = {
        str(u["station"]) for u in live if u["kind"] == "aed" and u["station"]
    }
    stations = list_stations(store)
    uses = store.all(
        "SELECT u.*, un.code AS unit_code, un.kind AS unit_kind"
        " FROM firstaid_uses u JOIN firstaid_units un ON un.id = u.unit_id"
        " WHERE u.used_on BETWEEN ? AND ? ORDER BY u.used_on, u.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    checks = store.one(
        "SELECT COUNT(*) AS n FROM firstaid_checks" " WHERE checked_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    faults = store.one(
        "SELECT COUNT(*) AS n FROM firstaid_checks"
        " WHERE result = 'fault' AND checked_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "units": len(live),
        "units_by_kind": by_kind,
        "units_ready": sum(1 for u in live if u["ready"]),
        "stations_without_aed": [
            s["code"] for s in stations if s["code"] not in aed_stations
        ],
        "checks": int(checks["n"]) if checks else 0,
        "fault_checks": int(faults["n"]) if faults else 0,
        "uses": len(uses),
        "aed_uses": sum(1 for u in uses if u["unit_kind"] == "aed"),
        "shocks_delivered": sum(int(u["shocks_delivered"] or 0) for u in uses),
        "current_first_aiders": len(list_first_aiders(store, on=to_date)),
        "use_list": [
            {
                "unit": u["unit_code"],
                "used_on": u["used_on"],
                "summary": u["summary"],
                "shocks_delivered": u["shocks_delivered"],
            }
            for u in uses
        ],
    }
