"""Lineside drainage: culverts, ditches, catchpits and outfalls.

Water is the permanent way's quiet enemy.  A silted culvert backs
up against an embankment, a blocked catchpit sends the cess drain
over the ballast, and the first anyone knows is a washout under a
running line.  This module keeps the drainage asset register --
every culvert, ditch length, catchpit, outfall and drain run,
placed by section and milepost -- together with the inspections
that grade it, the clearance work that keeps it flowing, and the
flood events that show where the system failed.

The rules are the ones a drainage engineer would insist on.  An
asset sits inside the section it is claimed for: its milepost must
fall between that section's two stations.  An inspection records
silt as a share of the bore and a condition grade from 1 (sound)
to 5 (failed); the worse of the two sets how soon the asset must
be looked at again, from three months for a failing or half-silted
asset to two years for a sound one.  Clearance work is planned
once per asset and kind -- two jetting gangs are never booked
against the same culvert -- and completing it clears the silt the
last inspection found, so the risk list reflects work actually
done rather than work intended.  A flood is reported against the
asset that failed (or the section, when nobody yet knows which),
with the depth of water over the rail and the minutes the line
stood closed; a major flood by definition closed the line, and
the record cannot be resolved before it was reported.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .errors import ConflictError, ValidationError
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .store import Store, next_code, now_iso
from .store import get_record as _get
from .values import (
    format_km,
    format_money,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int

ASSET_KINDS = ("culvert", "ditch", "catchpit", "outfall", "drain_run", "siphon")
ASSET_MATERIALS = ("brick", "stone", "concrete", "clay", "plastic", "iron", "earth")
ASSET_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
JOB_KINDS = ("jetting", "rodding", "desilting", "excavation", "repair", "renewal")
JOB_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("done", "cancelled"),
    "done": (),
    "cancelled": (),
}
FLOOD_SEVERITIES = ("minor", "moderate", "major")
# Days until the next inspection, by worst signal at the last one.
INSPECTION_INTERVALS = {"urgent": 90, "watch": 365, "sound": 730}
SILT_URGENT_PERCENT = 50
SILT_WATCH_PERCENT = 25


def get_asset(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "drainage_assets", ref, "drainage asset")


def get_job(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "drainage_jobs", ref, "drainage job")


def get_flood(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "drainage_floods", ref, "flood event")


def _risk_band(condition: int, silt_percent: int) -> str:
    """How urgently an inspected asset wants looking at again."""
    if condition >= 4 or silt_percent >= SILT_URGENT_PERCENT:
        return "urgent"
    if condition == 3 or silt_percent >= SILT_WATCH_PERCENT:
        return "watch"
    return "sound"


def _latest_inspection(store: Store, asset_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM drainage_inspections WHERE asset_id = ?"
        " ORDER BY inspected_on DESC, id DESC LIMIT 1",
        (asset_id,),
    )


def _open_jobs(store: Store, asset_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM drainage_jobs WHERE asset_id = ?"
        " AND status = 'planned' ORDER BY planned_on, id",
        (asset_id,),
    )


def _asset_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    section = (
        get_section(store, int(row["section_id"]))
        if row["section_id"] is not None
        else None
    )
    station = (
        get_station(store, int(row["station_id"]))
        if row["station_id"] is not None
        else None
    )
    latest = _latest_inspection(store, int(row["id"]))
    next_due = None
    overdue_days = None
    if latest is not None:
        band = _risk_band(int(latest["condition"]), int(latest["silt_percent"]))
        due = date.fromisoformat(str(latest["inspected_on"])) + timedelta(
            days=INSPECTION_INTERVALS[band]
        )
        next_due = due.isoformat()
        overdue_days = max((on - due).days, 0)
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "section": section["code"] if section else None,
        "station": station["code"] if station else None,
        "milepost_m": row["milepost_m"],
        "milepost": format_km(int(row["milepost_m"])),
        "diameter_mm": row["diameter_mm"],
        "length_m": row["length_m"],
        "material": row["material"],
        "condition": row["condition"],
        "status": row["status"],
        "last_inspected_on": latest["inspected_on"] if latest else None,
        "last_silt_percent": latest["silt_percent"] if latest else None,
        "risk_band": (
            _risk_band(int(latest["condition"]), int(latest["silt_percent"]))
            if latest
            else None
        ),
        "next_inspection_due": next_due,
        "inspection_overdue_days": overdue_days,
        "open_jobs": [j["code"] for j in _open_jobs(store, int(row["id"]))],
        "notes": row["notes"] or None,
    }


def add_asset(
    store: Store,
    actor: str | None,
    *,
    code: str,
    kind: str,
    milepost_m: int,
    section_ref: Ref | None = None,
    station_ref: Ref | None = None,
    diameter_mm: int | None = None,
    length_m: int | None = None,
    material: str = "brick",
    condition: int = 2,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="drainage asset code")
    require_choice(kind, ASSET_KINDS, "kind")
    require_choice(material, ASSET_MATERIALS, "material")
    require_int_range(milepost_m, what="milepost metres", low=0, high=10_000_000)
    require_int_range(condition, what="condition", low=1, high=5)
    if diameter_mm is not None:
        require_int_range(diameter_mm, what="diameter mm", low=50, high=10_000)
    if length_m is not None:
        require_int_range(length_m, what="length metres", low=1, high=100_000)
    if kind in ("culvert", "siphon") and diameter_mm is None:
        raise ValidationError(f"a {kind} is registered by its bore diameter")
    if kind in ("ditch", "drain_run") and length_m is None:
        raise ValidationError(f"a {kind} is registered by its length")
    if section_ref is None and station_ref is None:
        raise ValidationError("an asset belongs to a section or a station")
    with store.write():
        if store.one("SELECT id FROM drainage_assets WHERE code = ?", (code,)):
            raise ConflictError(f"drainage asset code {code} already exists")
        section = get_section(store, section_ref) if section_ref else None
        station = get_station(store, station_ref) if station_ref else None
        if section is not None:
            ends = sorted(
                int(get_station(store, int(section[key]))["milepost_m"])
                for key in ("from_station_id", "to_station_id")
            )
            if not ends[0] <= milepost_m <= ends[1]:
                raise ConflictError(
                    f"milepost {format_km(milepost_m)} is outside section"
                    f" {section['code']} ({format_km(ends[0])} to"
                    f" {format_km(ends[1])})"
                )
        asset_id = store.execute(
            "INSERT INTO drainage_assets (code, kind, section_id,"
            " station_id, milepost_m, diameter_mm, length_m, material,"
            " condition, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                section["id"] if section else None,
                station["id"] if station else None,
                milepost_m,
                diameter_mm,
                length_m,
                material,
                condition,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor, "drainage.asset_add", "drainage_asset", asset_id, {"code": code}
        )
        return _asset_view(store, get_asset(store, asset_id))


def set_asset_status(
    store: Store, actor: str | None, ref: Ref, *, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_asset(store, ref)
        check_transition("drainage asset", str(row["status"]), status, ASSET_STATUSES)
        if status == "retired" and _open_jobs(store, int(row["id"])):
            raise ConflictError(
                f"asset {row['code']} still has planned work;"
                " finish or cancel it before retiring the asset"
            )
        store.execute(
            "UPDATE drainage_assets SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "drainage.asset_status",
            "drainage_asset",
            int(row["id"]),
            {"code": row["code"], "status": status},
        )
        return _asset_view(store, get_asset(store, int(row["id"])))


def list_assets(
    store: Store,
    *,
    kind: str | None = None,
    section_ref: Ref | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if kind is not None:
        require_choice(kind, ASSET_KINDS, "kind")
    if status is not None:
        require_choice(status, tuple(ASSET_STATUSES), "status")
    rows = store.all("SELECT * FROM drainage_assets ORDER BY milepost_m, code")
    if section_ref is not None:
        section = get_section(store, section_ref)
        rows = [r for r in rows if r["section_id"] == section["id"]]
    if kind is not None:
        rows = [r for r in rows if r["kind"] == kind]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_asset_view(store, r, on) for r in rows]


def show_asset(store: Store, ref: Ref, on: date | None = None) -> dict[str, Any]:
    row = get_asset(store, ref)
    view = _asset_view(store, row, on)
    view["inspections"] = [
        {
            "inspected_on": i["inspected_on"],
            "inspector": i["inspector"],
            "silt_percent": i["silt_percent"],
            "condition": i["condition"],
            "risk_band": _risk_band(int(i["condition"]), int(i["silt_percent"])),
            "findings": i["findings"] or None,
        }
        for i in store.all(
            "SELECT * FROM drainage_inspections WHERE asset_id = ?"
            " ORDER BY inspected_on, id",
            (row["id"],),
        )
    ]
    view["jobs"] = [
        _job_view(store, j)
        for j in store.all(
            "SELECT * FROM drainage_jobs WHERE asset_id = ?" " ORDER BY planned_on, id",
            (row["id"],),
        )
    ]
    view["floods"] = [
        _flood_view(store, f)
        for f in store.all(
            "SELECT * FROM drainage_floods WHERE asset_id = ?"
            " ORDER BY reported_on, id",
            (row["id"],),
        )
    ]
    return view


def inspect_asset(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    inspector: str,
    silt_percent: int,
    condition: int,
    findings: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    inspector = require_text(inspector, what="inspector", max_len=80)
    require_int_range(silt_percent, what="silt percent", low=0, high=100)
    require_int_range(condition, what="condition", low=1, high=5)
    on = on or date.today()
    with store.write():
        row = get_asset(store, ref)
        if row["status"] != "active":
            raise ConflictError(
                f"asset {row['code']} is {row['status']}; it is not inspected"
            )
        latest = _latest_inspection(store, int(row["id"]))
        if latest is not None and on.isoformat() < str(latest["inspected_on"]):
            raise ConflictError(
                f"asset {row['code']} was inspected on"
                f" {latest['inspected_on']}; inspections are not backdated"
                " over a newer one"
            )
        inspection_id = store.execute(
            "INSERT INTO drainage_inspections (asset_id, inspected_on,"
            " inspector, silt_percent, condition, findings, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                on.isoformat(),
                inspector,
                silt_percent,
                condition,
                findings.strip(),
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE drainage_assets SET condition = ? WHERE id = ?",
            (condition, row["id"]),
        )
        band = _risk_band(condition, silt_percent)
        store.audit(
            actor,
            "drainage.inspect",
            "drainage_asset",
            int(row["id"]),
            {"code": row["code"], "silt_percent": silt_percent, "band": band},
        )
        view = _asset_view(store, get_asset(store, int(row["id"])), on)
        view["inspection_id"] = inspection_id
        view["clearance_recommended"] = band == "urgent" and not _open_jobs(
            store, int(row["id"])
        )
        return view


def _job_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    asset = get_asset(store, int(row["asset_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "asset": asset["code"],
        "kind": row["kind"],
        "status": row["status"],
        "planned_on": row["planned_on"],
        "completed_on": row["completed_on"],
        "contractor": row["contractor"] or None,
        "cost_cents": row["cost_cents"],
        "cost": (
            format_money(int(row["cost_cents"]))
            if row["cost_cents"] is not None
            else None
        ),
        "silt_removed_percent": row["silt_removed_percent"],
        "notes": row["notes"] or None,
    }


def plan_job(
    store: Store,
    actor: str | None,
    asset_ref: Ref,
    *,
    kind: str,
    planned_on: date,
    contractor: str = "",
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, JOB_KINDS, "job kind")
    with store.write():
        asset = get_asset(store, asset_ref)
        if asset["status"] != "active":
            raise ConflictError(
                f"asset {asset['code']} is {asset['status']};"
                " no work is planned against it"
            )
        clash = store.one(
            "SELECT code FROM drainage_jobs WHERE asset_id = ?"
            " AND kind = ? AND status = 'planned'",
            (asset["id"], kind),
        )
        if clash is not None:
            raise ConflictError(
                f"{kind} on {asset['code']} is already planned" f" as {clash['code']}"
            )
        code = next_code(store, "drainage_jobs", "DRJ")
        job_id = store.execute(
            "INSERT INTO drainage_jobs (code, asset_id, kind, planned_on,"
            " contractor, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                asset["id"],
                kind,
                planned_on.isoformat(),
                contractor.strip(),
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "drainage.job_plan",
            "drainage_job",
            job_id,
            {"code": code, "asset": asset["code"], "kind": kind},
        )
        return _job_view(store, get_job(store, job_id))


def complete_job(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    cost_cents: int,
    silt_removed_percent: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(cost_cents, what="cost cents", low=0, high=100_000_000)
    if silt_removed_percent is not None:
        require_int_range(
            silt_removed_percent, what="silt removed percent", low=0, high=100
        )
    on = on or date.today()
    with store.write():
        row = get_job(store, ref)
        check_transition("drainage job", str(row["status"]), "done", JOB_STATUSES)
        if on.isoformat() < str(row["planned_on"]):
            raise ConflictError(
                f"job {row['code']} is planned for {row['planned_on']};"
                " it cannot be completed before then"
            )
        store.execute(
            "UPDATE drainage_jobs SET status = 'done', completed_on = ?,"
            " cost_cents = ?, silt_removed_percent = ? WHERE id = ?",
            (on.isoformat(), cost_cents, silt_removed_percent, row["id"]),
        )
        # Clearance changes what the last inspection found: record the
        # asset as re-inspected clear, so risk lists drop it at once.
        if row["kind"] in ("jetting", "rodding", "desilting", "excavation"):
            asset = get_asset(store, int(row["asset_id"]))
            latest = _latest_inspection(store, int(asset["id"]))
            silt_before = int(latest["silt_percent"]) if latest else 0
            removed = (
                silt_removed_percent
                if silt_removed_percent is not None
                else silt_before
            )
            store.execute(
                "INSERT INTO drainage_inspections (asset_id, inspected_on,"
                " inspector, silt_percent, condition, findings, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    asset["id"],
                    on.isoformat(),
                    f"clearance {row['code']}",
                    max(silt_before - removed, 0),
                    int(asset["condition"]),
                    f"silt cleared by {row['kind']} job {row['code']}",
                    now_iso(),
                ),
            )
        store.audit(
            actor,
            "drainage.job_complete",
            "drainage_job",
            int(row["id"]),
            {"code": row["code"], "cost_cents": cost_cents},
        )
        return _job_view(store, get_job(store, int(row["id"])))


def cancel_job(
    store: Store, actor: str | None, ref: Ref, *, reason: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason")
    with store.write():
        row = get_job(store, ref)
        check_transition("drainage job", str(row["status"]), "cancelled", JOB_STATUSES)
        store.execute(
            "UPDATE drainage_jobs SET status = 'cancelled', notes = ?" " WHERE id = ?",
            (f"{row['notes']} cancelled: {reason}".strip(), row["id"]),
        )
        store.audit(
            actor,
            "drainage.job_cancel",
            "drainage_job",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _job_view(store, get_job(store, int(row["id"])))


def list_jobs(
    store: Store, *, status: str | None = None, asset_ref: Ref | None = None
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(JOB_STATUSES), "status")
    rows = store.all("SELECT * FROM drainage_jobs ORDER BY planned_on, id")
    if asset_ref is not None:
        asset = get_asset(store, asset_ref)
        rows = [r for r in rows if r["asset_id"] == asset["id"]]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_job_view(store, r) for r in rows]


def _flood_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    asset = (
        get_asset(store, int(row["asset_id"])) if row["asset_id"] is not None else None
    )
    section = (
        get_section(store, int(row["section_id"]))
        if row["section_id"] is not None
        else None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "asset": asset["code"] if asset else None,
        "section": section["code"] if section else None,
        "reported_on": row["reported_on"],
        "severity": row["severity"],
        "water_depth_mm": row["water_depth_mm"],
        "line_closed_minutes": row["line_closed_minutes"],
        "status": row["status"],
        "resolved_on": row["resolved_on"],
        "cause": row["cause"] or None,
        "notes": row["notes"] or None,
    }


def report_flood(
    store: Store,
    actor: str | None,
    *,
    severity: str,
    water_depth_mm: int,
    line_closed_minutes: int = 0,
    asset_ref: Ref | None = None,
    section_ref: Ref | None = None,
    cause: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(severity, FLOOD_SEVERITIES, "severity")
    require_int_range(water_depth_mm, what="water depth mm", low=0, high=10_000)
    require_int_range(
        line_closed_minutes, what="line closed minutes", low=0, high=100_000
    )
    if severity == "major" and line_closed_minutes == 0:
        raise ValidationError(
            "a major flood closed the line; record the closed minutes"
        )
    if asset_ref is None and section_ref is None:
        raise ValidationError("a flood is reported against an asset or a section")
    on = on or date.today()
    with store.write():
        asset = get_asset(store, asset_ref) if asset_ref else None
        section = get_section(store, section_ref) if section_ref else None
        if (
            asset is not None
            and section is not None
            and asset["section_id"] is not None
            and int(asset["section_id"]) != int(section["id"])
        ):
            raise ConflictError(
                f"asset {asset['code']} is not on section {section['code']}"
            )
        if section is None and asset is not None and asset["section_id"]:
            section = get_section(store, int(asset["section_id"]))
        code = next_code(store, "drainage_floods", "FLD")
        flood_id = store.execute(
            "INSERT INTO drainage_floods (code, asset_id, section_id,"
            " reported_on, severity, water_depth_mm, line_closed_minutes,"
            " cause, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                asset["id"] if asset else None,
                section["id"] if section else None,
                on.isoformat(),
                severity,
                water_depth_mm,
                line_closed_minutes,
                cause.strip(),
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "drainage.flood_report",
            "drainage_flood",
            flood_id,
            {"code": code, "severity": severity},
        )
        return _flood_view(store, get_flood(store, flood_id))


def resolve_flood(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    cause: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    cause = require_text(cause, what="flood cause")
    on = on or date.today()
    with store.write():
        row = get_flood(store, ref)
        if row["status"] != "open":
            raise ConflictError(f"flood {row['code']} is already resolved")
        if on.isoformat() < str(row["reported_on"]):
            raise ConflictError(
                f"flood {row['code']} was reported on {row['reported_on']};"
                " it cannot be resolved before then"
            )
        store.execute(
            "UPDATE drainage_floods SET status = 'resolved',"
            " resolved_on = ?, cause = ? WHERE id = ?",
            (on.isoformat(), cause, row["id"]),
        )
        store.audit(
            actor,
            "drainage.flood_resolve",
            "drainage_flood",
            int(row["id"]),
            {"code": row["code"], "cause": cause},
        )
        return _flood_view(store, get_flood(store, int(row["id"])))


def list_floods(
    store: Store, *, status: str | None = None, severity: str | None = None
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, ("open", "resolved"), "status")
    if severity is not None:
        require_choice(severity, FLOOD_SEVERITIES, "severity")
    rows = store.all("SELECT * FROM drainage_floods ORDER BY reported_on, id")
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    if severity is not None:
        rows = [r for r in rows if r["severity"] == severity]
    return [_flood_view(store, r) for r in rows]


def drainage_due(
    store: Store, *, on: date | None = None, within_days: int = 90
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=730)
    horizon = on + timedelta(days=within_days)
    assets = [
        _asset_view(store, r, on)
        for r in store.all(
            "SELECT * FROM drainage_assets WHERE status = 'active'"
            " ORDER BY milepost_m, code"
        )
    ]
    never = [a for a in assets if a["last_inspected_on"] is None]
    overdue = [
        a
        for a in assets
        if a["inspection_overdue_days"] and int(a["inspection_overdue_days"]) > 0
    ]
    due_soon = [
        a
        for a in assets
        if a["next_inspection_due"]
        and on.isoformat() <= str(a["next_inspection_due"]) <= horizon.isoformat()
    ]
    urgent = [a for a in assets if a["risk_band"] == "urgent" and not a["open_jobs"]]
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "never_inspected": never,
        "inspection_overdue": overdue,
        "inspection_due_soon": due_soon,
        "urgent_without_work_planned": urgent,
        "open_floods": list_floods(store, status="open"),
    }


def drainage_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    assets = list_assets(store, status="active", on=to_date)
    by_kind: dict[str, int] = {}
    by_condition: dict[str, int] = {}
    for asset in assets:
        by_kind[str(asset["kind"])] = by_kind.get(str(asset["kind"]), 0) + 1
        key = str(asset["condition"])
        by_condition[key] = by_condition.get(key, 0) + 1
    jobs = [
        _job_view(store, r)
        for r in store.all(
            "SELECT * FROM drainage_jobs WHERE status = 'done'"
            " AND completed_on BETWEEN ? AND ? ORDER BY completed_on, id",
            (from_date.isoformat(), to_date.isoformat()),
        )
    ]
    floods = [
        _flood_view(store, r)
        for r in store.all(
            "SELECT * FROM drainage_floods"
            " WHERE reported_on BETWEEN ? AND ? ORDER BY reported_on, id",
            (from_date.isoformat(), to_date.isoformat()),
        )
    ]
    inspections = store.one(
        "SELECT COUNT(*) AS n FROM drainage_inspections"
        " WHERE inspected_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "assets": len(assets),
        "assets_by_kind": by_kind,
        "assets_by_condition": by_condition,
        "urgent_assets": sum(1 for a in assets if a["risk_band"] == "urgent"),
        "inspections": int(inspections["n"]) if inspections else 0,
        "jobs_completed": len(jobs),
        "clearance_spend_cents": sum(int(j["cost_cents"] or 0) for j in jobs),
        "floods": len(floods),
        "major_floods": sum(1 for f in floods if f["severity"] == "major"),
        "line_closed_minutes": sum(int(f["line_closed_minutes"]) for f in floods),
        "job_list": jobs,
        "flood_list": floods,
    }
