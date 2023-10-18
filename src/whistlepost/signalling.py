"""Signalling assets: boxes, frames, signals, points, track circuits.

The block register records movements and the crossing book its own
faults; this is the asset book underneath both.  Every asset stands
at a station or on a section at a milepost, a signal box belongs at
a station, and only boxes and frames carry levers.  Each kind is
tested on its own clock -- signals and points quarterly, track
circuits half-yearly, frames and boxes yearly -- by a signalling
technician, except that a signalman may test a signal.  A failed
test is not a shrug: it raises a fault on the asset at once.

Faults are reported against an asset with a severity and may be
tied to the incident or disruption they caused, checked against
the asset's place where the incident names one.  Restoration needs
a signalling technician and a note saying what was done; downtime
is derived from the reported and restored times.

Reliance is derived, never flagged: an asset may be relied on only
while it is in use, its last test passed inside its interval with
no failure since, and no major or safety fault stands open against
it.  The section view answers whether everything signalling a
section may be relied on, which is the question the signalman
actually asks.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person, require_competency
from .errors import ConflictError, NotFoundError, ValidationError
from .incidents import get_incident
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_time, normalize_code, require_int_range, require_text

KINDS = (
    "signal_box",
    "frame",
    "semaphore_signal",
    "colour_light",
    "points",
    "track_circuit",
)
SIGNAL_KINDS = ("semaphore_signal", "colour_light")
LEVER_KINDS = ("signal_box", "frame")
# Days between periodic tests, by asset kind.
TEST_INTERVALS = {
    "signal_box": 365,
    "frame": 365,
    "semaphore_signal": 90,
    "colour_light": 90,
    "points": 90,
    "track_circuit": 180,
}
STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("out_of_use", "removed"),
    "out_of_use": ("active", "removed"),
    "removed": (),
}
FAULT_KINDS = (
    "lamp_failure",
    "mechanical",
    "electrical",
    "wire_break",
    "track_circuit_failure",
    "points_failure",
    "other",
)
SEVERITIES = ("minor", "major", "safety")
# Which fault kinds make sense on which assets; "other" fits all.
_FAULT_FITS = {
    "lamp_failure": SIGNAL_KINDS,
    "wire_break": ("semaphore_signal", "points", "frame"),
    "track_circuit_failure": ("track_circuit",),
    "points_failure": ("points",),
}


def get_asset(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "signal_assets",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such signalling asset: {ref!r}")
    return row


def _open_faults(store: Store, asset_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT f.*, p.code AS reported_by_code,"
        " i.code AS incident_code FROM signal_faults f"
        " JOIN people p ON p.id = f.reported_by_id"
        " LEFT JOIN incidents i ON i.id = f.incident_id"
        " WHERE f.asset_id = ? AND f.status = 'open'"
        " ORDER BY f.reported_on, f.reported_min, f.id",
        (asset_id,),
    )


def _last_test(store: Store, asset_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT t.*, p.code AS tester_code FROM signal_tests t"
        " JOIN people p ON p.id = t.tester_id"
        " WHERE t.asset_id = ? ORDER BY t.on_date DESC, t.id DESC",
        (asset_id,),
    )


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    if row["station_id"] is not None:
        place = f"station {get_station(store, int(row['station_id']))['code']}"
    else:
        place = f"section {get_section(store, int(row['section_id']))['code']}"
    test = _last_test(store, int(row["id"]))
    interval = TEST_INTERVALS[str(row["kind"])]
    base = (
        date.fromisoformat(str(test["on_date"]))
        if test
        else date.fromisoformat(str(row["registered_on"]))
    )
    due_on = base + timedelta(days=interval)
    faults = _open_faults(store, int(row["id"]))
    blocking = [f for f in faults if f["severity"] in ("major", "safety")]
    reasons: list[str] = []
    if row["status"] != "active":
        reasons.append(f"asset is {row['status']}")
    if test is None:
        reasons.append("never tested")
    elif test["result"] != "pass":
        reasons.append(f"last test {test['code']} failed")
    elif due_on < on:
        reasons.append(f"test fell due {due_on.isoformat()}")
    if blocking:
        reasons.append(f"open {blocking[0]['severity']} fault {blocking[0]['code']}")
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "place": place,
        "milepost_m": row["milepost_m"],
        "levers": row["levers"],
        "installed_year": row["installed_year"],
        "status": row["status"],
        "registered_on": row["registered_on"],
        "test_interval_days": interval,
        "last_test": (
            {
                "code": test["code"],
                "on": test["on_date"],
                "tester": test["tester_code"],
                "result": test["result"],
            }
            if test
            else None
        ),
        "test_due_on": due_on.isoformat(),
        "test_overdue": row["status"] == "active" and due_on < on,
        "open_faults": [
            {
                "code": f["code"],
                "kind": f["kind"],
                "severity": f["severity"],
                "description": f["description"],
                "reported_on": f["reported_on"],
                "reported_at": format_time(int(f["reported_min"])),
                "incident": f["incident_code"],
            }
            for f in faults
        ],
        "reliable": not reasons,
        "reliance_reasons": reasons,
    }


def add_asset(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    kind: str,
    station_ref: str | int | None = None,
    section_ref: str | int | None = None,
    milepost_m: int,
    levers: int = 0,
    installed_year: int | None = None,
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="asset code")
    name = require_text(name, what="asset name", max_len=120)
    if kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    if (station_ref is None) == (section_ref is None):
        raise ValidationError("name exactly one of a station or a section")
    if kind == "signal_box" and station_ref is None:
        raise ValidationError("a signal box stands at a station")
    require_int_range(milepost_m, what="milepost", low=0, high=10_000_000)
    require_int_range(levers, what="levers", low=0, high=200)
    if kind in LEVER_KINDS and levers == 0:
        raise ValidationError(f"a {kind} carries levers; say how many")
    if kind not in LEVER_KINDS and levers != 0:
        raise ValidationError(f"a {kind} has no levers")
    if installed_year is not None:
        require_int_range(installed_year, what="installed year", low=1800, high=2100)
    registered_on = registered_on or date.today()
    with store.write():
        station_id = section_id = None
        if station_ref is not None:
            station = get_station(store, station_ref)
            if abs(milepost_m - int(station["milepost_m"])) > 1000:
                raise ConflictError(
                    f"milepost {milepost_m}m is over a kilometre from"
                    f" station {station['code']}"
                )
            station_id = int(station["id"])
        else:
            section = get_section(store, section_ref)  # type: ignore[arg-type]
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
        if store.one("SELECT id FROM signal_assets WHERE code = ?", (code,)):
            raise ConflictError(f"signalling asset {code} already exists")
        asset_id = store.execute(
            "INSERT INTO signal_assets (code, name, kind, station_id,"
            " section_id, milepost_m, levers, installed_year, status,"
            " registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                kind,
                station_id,
                section_id,
                milepost_m,
                levers,
                installed_year,
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "signalling.asset.add",
            "signal_asset",
            asset_id,
            {"code": code, "kind": kind},
        )
        return _view(store, get_asset(store, asset_id), registered_on)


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
    if status != "active":
        reason = require_text(reason, what="status reason", max_len=300)
    with store.write():
        row = get_asset(store, ref)
        check_transition("signalling asset", str(row["status"]), status, STATUSES)
        if status == "removed":
            open_faults = _open_faults(store, int(row["id"]))
            if open_faults:
                raise ConflictError(
                    f"{row['code']} has open fault {open_faults[0]['code']};"
                    " restore or record it before removal"
                )
        if status == "active":
            view = _view(store, row, on)
            test = view["last_test"]
            if test is None or test["result"] != "pass":
                raise ConflictError(
                    f"{row['code']} returns to use only on a passed test"
                )
            if view["test_due_on"] < on.isoformat():
                raise ConflictError(
                    f"{row['code']}'s test fell due {view['test_due_on']};"
                    " test it before returning it to use"
                )
        store.execute(
            "UPDATE signal_assets SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "signalling.asset.status",
            "signal_asset",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _view(store, get_asset(store, int(row["id"])), on)


def _require_tester(
    store: Store, asset: dict[str, Any], tester: dict[str, Any], on: date
) -> None:
    if asset["kind"] in SIGNAL_KINDS:
        try:
            require_competency(store, tester, "signalling_technician", on)
            return
        except ConflictError:
            require_competency(store, tester, "signalman", on)
            return
    require_competency(store, tester, "signalling_technician", on)


def _insert_fault(
    store: Store,
    asset: dict[str, Any],
    *,
    kind: str,
    severity: str,
    description: str,
    reported_by_id: int,
    on: date,
    at_min: int,
    incident_id: int | None = None,
    disruption_id: int | None = None,
) -> str:
    code = next_code(store, "signal_faults", "SFT")
    store.execute(
        "INSERT INTO signal_faults (code, asset_id, reported_by_id,"
        " incident_id, disruption_id, kind, severity, description,"
        " reported_on, reported_min, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (
            code,
            asset["id"],
            reported_by_id,
            incident_id,
            disruption_id,
            kind,
            severity,
            description,
            on.isoformat(),
            at_min,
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
    passed: bool = True,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if not passed:
        note = require_text(note, what="failure note", max_len=300)
    with store.write():
        row = get_asset(store, ref)
        if row["status"] == "removed":
            raise ConflictError(f"{row['code']} has been removed")
        if on < date.fromisoformat(str(row["registered_on"])):
            raise ValidationError("a test cannot predate registration")
        tester = get_person(store, tester_ref)
        _require_tester(store, row, tester, on)
        code = next_code(store, "signal_tests", "STT")
        store.execute(
            "INSERT INTO signal_tests (code, asset_id, tester_id, on_date,"
            " result, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                tester["id"],
                on.isoformat(),
                "pass" if passed else "fail",
                note.strip()[:300],
                now_iso(),
            ),
        )
        fault_code = None
        if not passed:
            fault_code = _insert_fault(
                store,
                row,
                kind="other",
                severity="major",
                description=f"Failed periodic test {code}: {note}",
                reported_by_id=int(tester["id"]),
                on=on,
                at_min=0,
            )
        store.audit(
            actor,
            "signalling.test",
            "signal_asset",
            int(row["id"]),
            {"code": row["code"], "test": code, "passed": passed, "fault": fault_code},
        )
        view = _view(store, get_asset(store, int(row["id"])), on)
        view["test"] = {
            "code": code,
            "result": "pass" if passed else "fail",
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
    at_min: int = 0,
    incident_ref: str | int | None = None,
    disruption_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if kind not in FAULT_KINDS:
        raise ValidationError(f"fault kind must be one of {', '.join(FAULT_KINDS)}")
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {', '.join(SEVERITIES)}")
    description = require_text(description, what="fault description", max_len=300)
    require_int_range(at_min, what="reported time", low=0, high=1439)
    with store.write():
        row = get_asset(store, ref)
        if row["status"] == "removed":
            raise ConflictError(f"{row['code']} has been removed")
        fits = _FAULT_FITS.get(kind)
        if fits is not None and row["kind"] not in fits:
            raise ConflictError(f"a {kind} cannot be reported against a {row['kind']}")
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
            ) or (
                incident["station_id"] is not None
                and row["station_id"] is not None
                and int(incident["station_id"]) != int(row["station_id"])
            ):
                raise ConflictError(
                    f"incident {incident['code']} happened elsewhere;"
                    f" it is not {row['code']}'s fault"
                )
            incident_id = int(incident["id"])
        disruption_id = None
        if disruption_ref is not None:
            disruption = lookup_code_or_id(
                store,
                "disruptions",
                "code",
                disruption_ref,
                normalize=lambda v: v.strip().upper(),
            )
            if disruption is None:
                raise NotFoundError(f"no such disruption: {disruption_ref!r}")
            disruption_id = int(disruption["id"])
        code = _insert_fault(
            store,
            row,
            kind=kind,
            severity=severity,
            description=description,
            reported_by_id=int(reporter["id"]),
            on=on,
            at_min=at_min,
            incident_id=incident_id,
            disruption_id=disruption_id,
        )
        store.audit(
            actor,
            "signalling.fault",
            "signal_asset",
            int(row["id"]),
            {"code": row["code"], "fault": code, "severity": severity},
        )
        view = _view(store, get_asset(store, int(row["id"])), on)
        view["fault"] = {"code": code, "kind": kind, "severity": severity}
        return view


def restore_fault(
    store: Store,
    actor: str | None,
    fault_ref: str | int,
    *,
    restored_by_ref: str | int,
    note: str,
    on: date | None = None,
    at_min: int = 0,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    note = require_text(note, what="restoration note", max_len=300)
    require_int_range(at_min, what="restored time", low=0, high=1439)
    with store.write():
        fault = lookup_code_or_id(
            store,
            "signal_faults",
            "code",
            fault_ref,
            normalize=lambda v: v.strip().upper(),
        )
        if fault is None:
            raise NotFoundError(f"no such signalling fault: {fault_ref!r}")
        if fault["status"] != "open":
            raise ConflictError(f"fault {fault['code']} is already restored")
        reported = date.fromisoformat(
            str(fault["reported_on"])
        ).toordinal() * 1440 + int(fault["reported_min"])
        restored = on.toordinal() * 1440 + at_min
        if restored < reported:
            raise ValidationError("a fault cannot be restored before it was reported")
        person = get_person(store, restored_by_ref)
        require_competency(store, person, "signalling_technician", on)
        store.execute(
            "UPDATE signal_faults SET status = 'restored', restored_on = ?,"
            " restored_min = ?, restored_by_id = ?, restoration_note = ?"
            " WHERE id = ?",
            (on.isoformat(), at_min, person["id"], note, fault["id"]),
        )
        store.audit(
            actor,
            "signalling.fault.restore",
            "signal_asset",
            int(fault["asset_id"]),
            {"fault": fault["code"], "downtime_minutes": restored - reported},
        )
        view = _view(store, get_asset(store, int(fault["asset_id"])), on)
        view["fault"] = {
            "code": fault["code"],
            "status": "restored",
            "downtime_minutes": restored - reported,
        }
        return view


def list_assets(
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
    sql = "SELECT * FROM signal_assets WHERE 1 = 1"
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
    sql += " ORDER BY milepost_m, code"
    return [_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_asset(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_asset(store, ref), on or date.today())


def section_reliance(
    store: Store, section_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Whether everything signalling a section may be relied on."""
    on = on or date.today()
    section = get_section(store, section_ref)
    views = [
        v
        for v in list_assets(store, section_ref=section["id"], on=on)
        if v["status"] != "removed"
    ]
    unreliable = [v for v in views if not v["reliable"]]
    return {
        "section": section["code"],
        "on": on.isoformat(),
        "assets": [v["code"] for v in views],
        "reliable": not unreliable,
        "unreliable": [
            {"asset": v["code"], "reasons": v["reliance_reasons"]} for v in unreliable
        ],
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = [v for v in list_assets(store, on=on) if v["status"] == "active"]
    return {
        "on": on.isoformat(),
        "test_overdue": [
            {"asset": v["code"], "due_on": v["test_due_on"]}
            for v in views
            if v["test_overdue"]
        ],
        "never_tested": [v["code"] for v in views if v["last_test"] is None],
        "open_faults": [
            {"asset": v["code"], **f} for v in views for f in v["open_faults"]
        ],
        "unreliable": [
            {"asset": v["code"], "reasons": v["reliance_reasons"]}
            for v in views
            if not v["reliable"]
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_assets(store, on=on)
    by_kind: dict[str, int] = {}
    for view in views:
        kind = str(view["kind"])
        by_kind[kind] = by_kind.get(kind, 0) + 1
    restored = store.all(
        "SELECT reported_on, reported_min, restored_on, restored_min"
        " FROM signal_faults WHERE status = 'restored'"
    )
    downtime = sum(
        (
            date.fromisoformat(str(r["restored_on"])).toordinal() * 1440
            + int(r["restored_min"])
        )
        - (
            date.fromisoformat(str(r["reported_on"])).toordinal() * 1440
            + int(r["reported_min"])
        )
        for r in restored
    )
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "assets": len(views),
        "by_kind": by_kind,
        "reliable": sum(1 for v in views if v["reliable"]),
        "unreliable": due["unreliable"],
        "open_faults": due["open_faults"],
        "restored_faults": len(restored),
        "downtime_minutes": downtime,
        "test_overdue": due["test_overdue"],
        "never_tested": due["never_tested"],
    }
