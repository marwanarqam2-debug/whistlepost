"""Wheelsets and tyres: the wheelset book.

A wheelset -- axle and its two wheels -- decides whether a
locomotive, carriage or wagon may run.  Tyres wear thin at the
flange, hollow in the tread and tall at the flange tip; a wheel
lathe turns the profile true but takes diameter with every cut,
and below the condemning diameter there is no metal left to
give.  Axles crack unseen (hence ultrasonic testing) and
axleboxes run hot on worn bearings.

Each wheelset carries its own condemning limits.  A profile
measurement (both sides, integer tenths of a millimetre) is
judged against them in the transaction that stores it: breaches
raise sourced restrictions, an out-of-band back-to-back
quarantines, a below-minimum diameter condemns.  Restrictions
clear only through the answering work -- a turning with a
restored profile, a passing axle test, a passing bearing exam,
or a named manual clearance.  Fitting is an assignment ledger
(one open assignment per wheelset, one per host position, both
partial unique indexes); swaps close and open assignments
atomically.  Turnings refuse a below-minimum or still-breaching
after-profile.  Condemning and disposal need a station master /
fitter plus a different witness and a certificate.  Wear rates,
remaining mileage and forecast dates are derived integer
arithmetic over the measurement and mileage ledgers.  Money is
integer USD cents, mileage integer metres, dimensions integer
tenths of a millimetre; no float is ever stored.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .crew import get_person, require_competency
from .errors import (
    ConflictError,
    FitnessError,
    TransitionError,
    ValidationError,
    conflict_or_validation,
)
from .lookups import child_rows, person_code
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, get_record, next_code, now_iso, parse_stored_date
from .values import (
    format_money,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int

WHEELSET_KINDS = (
    "driving",
    "coupled",
    "pony",
    "trailing",
    "tender",
    "carriage",
    "wagon",
)
TYRE_KINDS = ("tyred", "solid", "monobloc")
# Which host each wheelset kind may be fitted under.  A carriage
# set under a wagon (or a driving set under a carriage) is a
# booking error the book refuses, not a workshop surprise.
LOCO_KINDS = ("driving", "coupled", "pony", "trailing", "tender")
VEHICLE_KIND_FOR = {
    "carriage": ("carriage", "brake_van"),
    "wagon": ("wagon", "van", "brake_van"),
}
WHEELSET_STATUSES: dict[str, tuple[str, ...]] = {
    "spare": ("fitted", "restricted", "quarantined", "workshop", "condemned"),
    "fitted": ("spare", "restricted", "quarantined"),
    "restricted": ("spare", "fitted", "quarantined", "workshop", "condemned"),
    "quarantined": ("spare", "restricted", "workshop", "condemned"),
    "workshop": ("spare", "restricted", "quarantined", "condemned"),
    "condemned": ("scrapped",),
    "scrapped": (),
}
HOST_KINDS = ("locomotive", "vehicle")
VERDICTS = ("pass", "monitor", "restricted", "quarantined", "condemned")
# Worst-last ordering so a verdict is the maximum severity breach.
_VERDICT_RANK = {name: rank for rank, name in enumerate(VERDICTS)}
RESTRICTION_KINDS = ("monitor", "speed_limit", "withdrawn", "quarantine")
RESTRICTION_SOURCES = ("measurement", "axle_test", "bearing_exam", "manual")
TURNING_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
AXLE_METHODS = ("ultrasonic", "magnetic_particle", "dye_penetrant")
AXLE_RESULTS = ("pass", "monitor", "fail")
BEARING_KINDS = ("plain", "roller")
BEARING_SIDES = ("left", "right", "both")
BEARING_RESULTS = ("pass", "adjust", "replace", "fail")
COST_KINDS = (
    "purchase",
    "turning",
    "axle_test",
    "bearing_exam",
    "swap",
    "transport",
    "tyre",
    "scrap_proceeds",
    "other",
)
DISPOSAL_METHODS = ("cut_up", "scrap_merchant", "sold", "museum", "return_to_supplier")
FITTER_ROLES = ("fitter",)
AUTHORISER_ROLES = ("station_master",)
# A measurement this close to a limit is watched, not yet acted on.
MONITOR_DIAMETER_MARGIN_TENTHS = 100  # 10.0mm of diameter left
MONITOR_FLANGE_MARGIN_TENTHS = 20  # 2.0mm of flange left
# Breaches this far past a limit quarantine rather than restrict:
# the profile is no longer a matter of turning at leisure.
QUARANTINE_FLANGE_SHORTFALL_TENTHS = 40
QUARANTINE_HEIGHT_EXCESS_TENTHS = 40
QUARANTINE_HOLLOW_EXCESS_TENTHS = 30
# Fitting needs current evidence, not a measurement from years ago.
FIT_MEASUREMENT_MAX_AGE_DAYS = 365
# Axle-test next-due horizons: a monitored defect is re-examined
# soon; a clean axle may run years between ultrasonic tests.
AXLE_MONITOR_MAX_DAYS = 180
AXLE_PASS_MAX_DAYS = 1826
BEARING_MONITOR_MAX_DAYS = 180
BEARING_PASS_MAX_DAYS = 1096
# Speed cap imposed by a restricted (not quarantined) profile.
RESTRICTED_MAX_SPEED_KMH = 25
NEAR_LIMIT_DAYS = 180


def _pick(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    """Copy named columns of ``row`` into a view dict, in order."""
    return {key: row[key] for key in keys}


def _audit(
    store: Store, actor: str, action: str, wheelset_id: int, details: dict[str, Any]
) -> None:
    store.audit(actor, action, "wheelset", wheelset_id, details)


def format_tenths(tenths: int) -> str:
    """Tenths of a millimetre as a millimetre string, exactly."""
    sign = "-" if tenths < 0 else ""
    whole, part = divmod(abs(tenths), 10)
    return f"{sign}{whole}.{part}mm"


def _today(on: date | None) -> date:
    return on or date.today()


def get_wheelset(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "wheelset_units", ref, "wheelset")


def get_assignment(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "wheelset_assignments", ref, "wheelset assignment")


def get_measurement(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "wheelset_measurements", ref, "wheelset measurement")


def get_restriction(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "wheelset_restrictions", ref, "wheelset restriction")


def get_turning(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "wheelset_turnings", ref, "wheel lathe turning")


def get_axle_test(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "wheelset_axle_tests", ref, "axle test")


def get_bearing_exam(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "wheelset_bearing_exams", ref, "bearing exam")


def get_swap(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "wheelset_swaps", ref, "wheelset swap")


def get_condemnation(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "wheelset_condemnations", ref, "condemnation")


def _require_active(person: dict[str, Any], what: str) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['code']} is {person['status']}; {what} is done" " by active staff"
        )


def _require_fitter(store: Store, person: dict[str, Any], on: date) -> None:
    _require_active(person, "wheelset work")
    require_competency(store, person, "fitter", on)


def _require_station_master(store: Store, person: dict[str, Any], on: date) -> None:
    _require_active(person, "condemning a wheelset")
    require_competency(store, person, "station_master", on)


def _tenths(value: int, what: str, low: int, high: int) -> int:
    return require_int_range(value, what=what, low=low, high=high)


def _money(value: int, what: str = "cost_cents") -> int:
    return require_int_range(value, what=what, low=0, high=100_000_000)


def _open_assignment(store: Store, wheelset_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM wheelset_assignments"
        " WHERE wheelset_id = ? AND removed_on IS NULL",
        (wheelset_id,),
    )


def _host_view(
    store: Store, assignment: dict[str, Any] | None
) -> dict[str, Any] | None:
    if assignment is None:
        return None
    if assignment["host_kind"] == "locomotive":
        host = get_locomotive(store, int(assignment["locomotive_id"]))
    else:
        host = get_vehicle(store, int(assignment["vehicle_id"]))
    return {
        "host_kind": assignment["host_kind"],
        "host_number": host["number"],
        "host_status": host["status"],
        "position": assignment["position"],
        "assignment": assignment["code"],
        "fitted_on": assignment["fitted_on"],
        "fitted_mileage_m": assignment["fitted_mileage_m"],
    }


def _latest(
    store: Store, table: str, wheelset_id: int, order: str
) -> dict[str, Any] | None:
    rows = child_rows(store, table, "wheelset_id", wheelset_id, order)
    return rows[-1] if rows else None


def _latest_measurement(store: Store, wheelset_id: int) -> dict[str, Any] | None:
    return _latest(store, "wheelset_measurements", wheelset_id, "measured_on, id")


def _latest_axle_test(store: Store, wheelset_id: int) -> dict[str, Any] | None:
    return _latest(store, "wheelset_axle_tests", wheelset_id, "tested_on, id")


def _latest_bearing_exam(store: Store, wheelset_id: int) -> dict[str, Any] | None:
    return _latest(store, "wheelset_bearing_exams", wheelset_id, "examined_on, id")


def _open_restrictions(store: Store, wheelset_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM wheelset_restrictions"
        " WHERE wheelset_id = ? AND status = 'open'"
        " ORDER BY raised_on, id",
        (wheelset_id,),
    )


def _restriction_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        **_pick(
            row,
            "id",
            "code",
            "kind",
            "source_kind",
            "source_code",
            "reason",
            "max_speed_kmh",
            "raised_on",
            "status",
            "cleared_on",
            "clearance",
        ),
        "wheelset": get_wheelset(store, int(row["wheelset_id"]))["code"],
        "raised_by": person_code(store, row["raised_by_id"]),
        "cleared_by": person_code(store, row["cleared_by_id"]),
    }


def _derived_status(store: Store, row: dict[str, Any]) -> str:
    """Status the open restrictions and assignment imply.

    Condemned/scrapped/workshop are deliberate states and are not
    recomputed; everything else follows the worst open restriction
    and whether the set is under a vehicle.
    """
    if row["status"] in ("condemned", "scrapped", "workshop"):
        return str(row["status"])
    kinds = {r["kind"] for r in _open_restrictions(store, int(row["id"]))}
    if "quarantine" in kinds:
        return "quarantined"
    if kinds & {"withdrawn", "speed_limit"}:
        return "restricted"
    if _open_assignment(store, int(row["id"])) is not None:
        return "fitted"
    return "spare"


def _refresh_status(store: Store, wheelset_id: int) -> dict[str, Any]:
    row = get_wheelset(store, wheelset_id)
    derived = _derived_status(store, row)
    if derived != row["status"]:
        store.execute(
            "UPDATE wheelset_units SET status = ? WHERE id = ?",
            (derived, wheelset_id),
        )
        row = get_wheelset(store, wheelset_id)
    return row


def _set_status(store: Store, wheelset_id: int, status: str) -> None:
    store.execute(
        "UPDATE wheelset_units SET status = ? WHERE id = ?",
        (status, wheelset_id),
    )


def _raise_restriction(
    store: Store,
    *,
    wheelset_id: int,
    kind: str,
    source_kind: str,
    source_code: str,
    reason: str,
    raised_on: date,
    raised_by_id: int,
    max_speed_kmh: int | None = None,
) -> dict[str, Any]:
    """Open a restriction, reusing an identical open one.

    The same breach measured twice is one restriction with one
    history, not a pile of duplicates to clear one by one.
    """
    existing = store.one(
        "SELECT * FROM wheelset_restrictions WHERE wheelset_id = ?"
        " AND status = 'open' AND kind = ? AND source_kind = ?"
        " AND reason = ? ORDER BY id",
        (wheelset_id, kind, source_kind, reason),
    )
    if existing is not None:
        return existing
    restriction_id = store.execute(
        "INSERT INTO wheelset_restrictions (code, wheelset_id, kind,"
        " source_kind, source_code, reason, max_speed_kmh, raised_on,"
        " raised_by_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            next_code(store, "wheelset_restrictions", "WSR"),
            wheelset_id,
            kind,
            source_kind,
            source_code,
            reason,
            max_speed_kmh,
            raised_on.isoformat(),
            raised_by_id,
            now_iso(),
        ),
    )
    return get_restriction(store, restriction_id)


def _clear_restrictions(
    store: Store,
    *,
    wheelset_id: int,
    source_kind: str,
    cleared_on: date,
    cleared_by_id: int,
    clearance: str,
) -> list[str]:
    cleared: list[str] = []
    for row in _open_restrictions(store, wheelset_id):
        if row["source_kind"] != source_kind:
            continue
        store.execute(
            "UPDATE wheelset_restrictions SET status = 'cleared',"
            " cleared_on = ?, cleared_by_id = ?, clearance = ?"
            " WHERE id = ?",
            (cleared_on.isoformat(), cleared_by_id, clearance, row["id"]),
        )
        cleared.append(str(row["code"]))
    return cleared


def _post_cost(
    store: Store,
    *,
    wheelset_id: int,
    kind: str,
    incurred_on: date,
    amount_cents: int,
    source_code: str,
    description: str,
    recorded_by_id: int,
) -> None:
    """Post a job's cost once; a zero cost posts nothing."""
    if amount_cents == 0:
        return
    store.execute(
        "INSERT INTO wheelset_costs (code, wheelset_id, kind,"
        " incurred_on, amount_cents, source_code, description,"
        " recorded_by_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            next_code(store, "wheelset_costs", "WSCOST"),
            wheelset_id,
            kind,
            incurred_on.isoformat(),
            amount_cents,
            source_code,
            description,
            recorded_by_id,
            now_iso(),
        ),
    )


def _cost_totals(store: Store, wheelset_id: int) -> dict[str, Any]:
    rows = store.all(
        "SELECT kind, COALESCE(SUM(amount_cents), 0) AS total,"
        " COUNT(*) AS n FROM wheelset_costs WHERE wheelset_id = ?"
        " GROUP BY kind ORDER BY kind",
        (wheelset_id,),
    )
    by_kind = {str(r["kind"]): int(r["total"]) for r in rows}
    total = sum(by_kind.values())
    return {
        "by_kind_cents": by_kind,
        "total_cents": total,
        "total": format_money(total),
        "entries": sum(int(r["n"]) for r in rows),
    }


def _measurement_due(store: Store, row: dict[str, Any]) -> str | None:
    latest = _latest_measurement(store, int(row["id"]))
    if latest is None:
        return None
    due = parse_stored_date(latest["measured_on"]) + timedelta(
        days=int(row["measurement_interval_days"])
    )
    return due.isoformat()


def fitness_reasons(store: Store, row: dict[str, Any], on: date) -> list[str]:
    """Reasons this wheelset may not run on ``on`` (empty = fit).

    Derived at read time from status, open restrictions, the
    latest measurement and the axle/bearing due dates, so a set
    that was fit when fitted stops being fit the day its axle
    test expires or a measurement quarantines it.
    """
    reasons: list[str] = []
    if row["status"] in ("condemned", "scrapped"):
        reasons.append(f"wheelset is {row['status']}")
        return reasons
    if row["status"] == "quarantined":
        reasons.append("wheelset is quarantined")
    if row["status"] == "workshop":
        reasons.append("wheelset is in the workshop")
    for restriction in _open_restrictions(store, int(row["id"])):
        if restriction["kind"] == "quarantine":
            reasons.append(f"quarantine: {restriction['reason']}")
        elif restriction["kind"] == "withdrawn":
            reasons.append(f"withdrawn: {restriction['reason']}")
        elif restriction["kind"] == "speed_limit":
            reasons.append(
                f"speed limited to {restriction['max_speed_kmh']}km/h:"
                f" {restriction['reason']}"
            )
    if int(row["current_diameter_tenths"]) < int(row["min_diameter_tenths"]):
        reasons.append("diameter below condemning minimum")
    latest = _latest_measurement(store, int(row["id"]))
    if latest is None:
        reasons.append("no profile measurement recorded")
    else:
        if latest["verdict"] in ("restricted", "quarantined", "condemned"):
            reasons.append(f"latest measurement verdict is {latest['verdict']}")
        due = _measurement_due(store, row)
        if due is not None and due < on.isoformat():
            reasons.append(f"profile measurement overdue since {due}")
        if not (
            int(row["back_to_back_min_tenths"])
            <= int(latest["back_to_back_tenths"])
            <= int(row["back_to_back_max_tenths"])
        ):
            reasons.append("back-to-back outside limits")
    axle = _latest_axle_test(store, int(row["id"]))
    if axle is None:
        reasons.append("no axle test recorded")
    elif axle["result"] == "fail":
        reasons.append("latest axle test failed")
    elif axle["next_due_on"] is not None and str(axle["next_due_on"]) < on.isoformat():
        reasons.append(f"axle test overdue since {axle['next_due_on']}")
    bearing = _latest_bearing_exam(store, int(row["id"]))
    if bearing is None:
        reasons.append("no bearing exam recorded")
    elif bearing["result"] == "fail":
        reasons.append("latest bearing exam failed")
    elif (
        bearing["next_due_on"] is not None
        and str(bearing["next_due_on"]) < on.isoformat()
    ):
        reasons.append(f"bearing exam overdue since {bearing['next_due_on']}")
    return reasons


def _wheelset_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    assignment = _open_assignment(store, int(row["id"]))
    latest = _latest_measurement(store, int(row["id"]))
    axle = _latest_axle_test(store, int(row["id"]))
    bearing = _latest_bearing_exam(store, int(row["id"]))
    reasons = fitness_reasons(store, row, on)
    diameter_margin = int(row["current_diameter_tenths"]) - int(
        row["min_diameter_tenths"]
    )
    flange_margin: int | None = None
    if latest is not None:
        flange_margin = min(
            int(latest["left_flange_thickness_tenths"]),
            int(latest["right_flange_thickness_tenths"]),
        ) - int(row["flange_thickness_min_tenths"])
    return {
        "id": row["id"],
        "code": row["code"],
        "serial": row["serial"],
        "kind": row["kind"],
        "tyre_kind": row["tyre_kind"],
        "manufacturer": row["manufacturer"],
        "built_year": row["built_year"],
        "acquired_on": row["acquired_on"],
        "location": row["location"],
        "status": row["status"],
        "nominal_diameter_tenths": row["nominal_diameter_tenths"],
        "nominal_diameter": format_tenths(int(row["nominal_diameter_tenths"])),
        "min_diameter_tenths": row["min_diameter_tenths"],
        "min_diameter": format_tenths(int(row["min_diameter_tenths"])),
        "current_diameter_tenths": row["current_diameter_tenths"],
        "current_diameter": format_tenths(int(row["current_diameter_tenths"])),
        "diameter_margin_tenths": diameter_margin,
        "diameter_margin": format_tenths(diameter_margin),
        "diameter_used_percent": _diameter_used_percent(row),
        "flange_thickness_min_tenths": row["flange_thickness_min_tenths"],
        "flange_height_max_tenths": row["flange_height_max_tenths"],
        "tread_hollow_max_tenths": row["tread_hollow_max_tenths"],
        "back_to_back_min_tenths": row["back_to_back_min_tenths"],
        "back_to_back_max_tenths": row["back_to_back_max_tenths"],
        "diameter_diff_max_tenths": row["diameter_diff_max_tenths"],
        "measurement_interval_days": row["measurement_interval_days"],
        "mileage_m": row["mileage_m"],
        "mileage_km": int(row["mileage_m"]) // 1000,
        "purchase_cost_cents": row["purchase_cost_cents"],
        "purchase_cost": format_money(int(row["purchase_cost_cents"])),
        "fitted_to": _host_view(store, assignment),
        "latest_measurement": latest["code"] if latest else None,
        "latest_measurement_on": latest["measured_on"] if latest else None,
        "latest_verdict": latest["verdict"] if latest else None,
        "measurement_due_on": _measurement_due(store, row),
        "flange_margin_tenths": flange_margin,
        "axle_test_due_on": axle["next_due_on"] if axle else None,
        "axle_test_result": axle["result"] if axle else None,
        "bearing_exam_due_on": bearing["next_due_on"] if bearing else None,
        "bearing_exam_result": bearing["result"] if bearing else None,
        "open_restrictions": [
            _restriction_view(store, r)
            for r in _open_restrictions(store, int(row["id"]))
        ],
        "fit": not reasons,
        "unfit_reasons": reasons,
        "costs": _cost_totals(store, int(row["id"])),
        "notes": row["notes"],
    }


def _diameter_used_percent(row: dict[str, Any]) -> int:
    """Share of the turnable diameter band already consumed."""
    band = int(row["nominal_diameter_tenths"]) - int(row["min_diameter_tenths"])
    used = int(row["nominal_diameter_tenths"]) - int(row["current_diameter_tenths"])
    if band <= 0:
        return 100
    return max(0, min(100, used * 100 // band))


# Registration and the register itself.


def register_wheelset(
    store: Store,
    actor: str | None,
    *,
    serial: str,
    kind: str,
    nominal_diameter_tenths: int,
    min_diameter_tenths: int,
    acquired_on: date,
    tyre_kind: str = "tyred",
    current_diameter_tenths: int | None = None,
    manufacturer: str = "",
    built_year: int | None = None,
    location: str = "",
    flange_thickness_min_tenths: int = 220,
    flange_height_max_tenths: int = 360,
    tread_hollow_max_tenths: int = 50,
    back_to_back_min_tenths: int = 13570,
    back_to_back_max_tenths: int = 13650,
    diameter_diff_max_tenths: int = 20,
    measurement_interval_days: int = 180,
    mileage_m: int = 0,
    purchase_cost_cents: int = 0,
    recorded_by_ref: Ref | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Register a wheelset into the spare pool with its limits."""
    actor = require_actor(actor)
    serial = require_text(serial, what="wheelset serial", max_len=40)
    if any(ch.isspace() for ch in serial):
        raise ValidationError(f"wheelset serial must not contain spaces: {serial!r}")
    require_choice(kind, WHEELSET_KINDS, "wheelset kind")
    require_choice(tyre_kind, TYRE_KINDS, "tyre kind")
    _tenths(nominal_diameter_tenths, "nominal_diameter_tenths", 3000, 22000)
    _tenths(min_diameter_tenths, "min_diameter_tenths", 2500, 22000)
    if min_diameter_tenths >= nominal_diameter_tenths:
        raise ValidationError(
            "minimum diameter must be below nominal diameter"
            f" ({format_tenths(min_diameter_tenths)} is not below"
            f" {format_tenths(nominal_diameter_tenths)})"
        )
    current = (
        nominal_diameter_tenths
        if current_diameter_tenths is None
        else _tenths(current_diameter_tenths, "current_diameter_tenths", 2500, 23000)
    )
    if current < min_diameter_tenths:
        raise ValidationError(
            "current diameter is below the condemning minimum:"
            f" {format_tenths(current)} < {format_tenths(min_diameter_tenths)}"
        )
    if current > nominal_diameter_tenths + 100:
        raise ValidationError(
            "current diameter exceeds nominal by more than 10.0mm:"
            f" {format_tenths(current)}"
        )
    _tenths(flange_thickness_min_tenths, "flange_thickness_min_tenths", 100, 400)
    _tenths(flange_height_max_tenths, "flange_height_max_tenths", 200, 500)
    _tenths(tread_hollow_max_tenths, "tread_hollow_max_tenths", 10, 200)
    _tenths(back_to_back_min_tenths, "back_to_back_min_tenths", 10000, 16000)
    _tenths(back_to_back_max_tenths, "back_to_back_max_tenths", 10000, 16000)
    if back_to_back_min_tenths >= back_to_back_max_tenths:
        raise ValidationError("back-to-back minimum must be below its maximum")
    _tenths(diameter_diff_max_tenths, "diameter_diff_max_tenths", 5, 100)
    require_int_range(
        measurement_interval_days, what="measurement_interval_days", low=7, high=730
    )
    require_int_range(mileage_m, what="mileage_m", low=0, high=1_000_000_000)
    _money(purchase_cost_cents, "purchase_cost_cents")
    if built_year is not None:
        require_int_range(built_year, what="built_year", low=1800, high=2100)
    on = _today(on)
    if acquired_on > on:
        raise ValidationError("acquired_on is in the future")
    with store.write():
        recorder_id: int | None = None
        if recorded_by_ref is not None:
            recorder = get_person(store, recorded_by_ref)
            _require_fitter(store, recorder, on)
            recorder_id = int(recorder["id"])
        try:
            wheelset_id = store.execute(
                "INSERT INTO wheelset_units (code, serial, kind, tyre_kind,"
                " manufacturer, built_year, acquired_on, location,"
                " nominal_diameter_tenths, min_diameter_tenths,"
                " current_diameter_tenths, flange_thickness_min_tenths,"
                " flange_height_max_tenths, tread_hollow_max_tenths,"
                " back_to_back_min_tenths, back_to_back_max_tenths,"
                " diameter_diff_max_tenths, measurement_interval_days,"
                " mileage_m, purchase_cost_cents, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?, ?, ?, ?, ?)",
                (
                    next_code(store, "wheelset_units", "WS"),
                    serial,
                    kind,
                    tyre_kind,
                    manufacturer.strip(),
                    built_year,
                    acquired_on.isoformat(),
                    location.strip(),
                    nominal_diameter_tenths,
                    min_diameter_tenths,
                    current,
                    flange_thickness_min_tenths,
                    flange_height_max_tenths,
                    tread_hollow_max_tenths,
                    back_to_back_min_tenths,
                    back_to_back_max_tenths,
                    diameter_diff_max_tenths,
                    measurement_interval_days,
                    mileage_m,
                    purchase_cost_cents,
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"wheelset serial already registered: {serial}"
            ) from exc
        if purchase_cost_cents and recorder_id is not None:
            _post_cost(
                store,
                wheelset_id=wheelset_id,
                kind="purchase",
                incurred_on=acquired_on,
                amount_cents=purchase_cost_cents,
                source_code="",
                description=f"purchase of {serial}",
                recorded_by_id=recorder_id,
            )
        _audit(
            store,
            actor,
            "wheelset.register",
            wheelset_id,
            {"serial": serial, "kind": kind},
        )
        return _wheelset_view(store, get_wheelset(store, wheelset_id), on)


def list_wheelsets(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    host_kind: str | None = None,
    fit_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = _today(on)
    if status is not None and status not in WHEELSET_STATUSES:
        raise ValidationError(f"unknown wheelset status: {status!r}")
    if kind is not None:
        require_choice(kind, WHEELSET_KINDS, "wheelset kind")
    if host_kind is not None:
        require_choice(host_kind, HOST_KINDS, "host kind")
    sql = "SELECT * FROM wheelset_units WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY code"
    views = [_wheelset_view(store, r, on) for r in store.all(sql, tuple(params))]
    if host_kind is not None:
        views = [
            v
            for v in views
            if v["fitted_to"] is not None and v["fitted_to"]["host_kind"] == host_kind
        ]
    if fit_only:
        views = [v for v in views if v["fit"]]
    return views


def show_wheelset(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    return _wheelset_view(store, get_wheelset(store, ref), _today(on))


def set_location(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    location: str,
    by_ref: Ref,
    on: date | None = None,
) -> dict[str, Any]:
    """Move a spare/workshop set's recorded storage location."""
    actor = require_actor(actor)
    location = require_text(location, what="location", max_len=120)
    on = _today(on)
    with store.write():
        row = get_wheelset(store, ref)
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        if _open_assignment(store, int(row["id"])) is not None:
            raise ConflictError(
                f"{row['code']} is fitted under a vehicle; its location"
                " is that vehicle, not a store road"
            )
        if row["status"] in ("condemned", "scrapped"):
            raise ConflictError(f"{row['code']} is {row['status']}; it does not move")
        store.execute(
            "UPDATE wheelset_units SET location = ? WHERE id = ?",
            (location, row["id"]),
        )
        _audit(
            store,
            actor,
            "wheelset.location",
            int(row["id"]),
            {"from": row["location"], "to": location, "by": by["code"]},
        )
        return _wheelset_view(store, get_wheelset(store, row["id"]), on)


def revise_limits(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    reason: str,
    flange_thickness_min_tenths: int | None = None,
    flange_height_max_tenths: int | None = None,
    tread_hollow_max_tenths: int | None = None,
    back_to_back_min_tenths: int | None = None,
    back_to_back_max_tenths: int | None = None,
    diameter_diff_max_tenths: int | None = None,
    measurement_interval_days: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Revise condemning limits (never the diameter minimum).

    Tightening a limit re-judges nothing retroactively, but the
    next measurement is judged against the new limit and fitness
    reads the back-to-back band live, so a tightened band can
    unfit a set at once.  The diameter minimum is the tyre's
    scrap line and is fixed at registration.
    """
    actor = require_actor(actor)
    reason = require_text(reason, what="reason", max_len=300)
    on = _today(on)
    updates: dict[str, int] = {}
    ranges = {
        "flange_thickness_min_tenths": (flange_thickness_min_tenths, 100, 400),
        "flange_height_max_tenths": (flange_height_max_tenths, 200, 500),
        "tread_hollow_max_tenths": (tread_hollow_max_tenths, 10, 200),
        "back_to_back_min_tenths": (back_to_back_min_tenths, 10000, 16000),
        "back_to_back_max_tenths": (back_to_back_max_tenths, 10000, 16000),
        "diameter_diff_max_tenths": (diameter_diff_max_tenths, 5, 100),
        "measurement_interval_days": (measurement_interval_days, 7, 730),
    }
    for column, (value, low, high) in ranges.items():
        if value is not None:
            updates[column] = require_int_range(value, what=column, low=low, high=high)
    if not updates:
        raise ValidationError("no limit revision was supplied")
    with store.write():
        row = get_wheelset(store, ref)
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        if row["status"] in ("condemned", "scrapped"):
            raise ConflictError(f"{row['code']} is {row['status']}; limits are moot")
        merged = {**row, **updates}
        if int(merged["back_to_back_min_tenths"]) >= int(
            merged["back_to_back_max_tenths"]
        ):
            raise ValidationError("back-to-back minimum must be below its maximum")
        assignments = ", ".join(f"{column} = ?" for column in updates)
        store.execute(
            f"UPDATE wheelset_units SET {assignments} WHERE id = ?",  # noqa: S608
            (*updates.values(), row["id"]),
        )
        _audit(
            store,
            actor,
            "wheelset.limits",
            int(row["id"]),
            {"updates": updates, "reason": reason, "by": by["code"]},
        )
        return _wheelset_view(store, get_wheelset(store, row["id"]), on)


# Fitting, removal and swaps: the assignment ledger.


def _resolve_host(store: Store, host_kind: str, host_ref: Ref) -> dict[str, Any]:
    if host_kind == "locomotive":
        return get_locomotive(store, host_ref)
    return get_vehicle(store, host_ref)


def _check_kind_for_host(
    row: dict[str, Any], host_kind: str, host: dict[str, Any]
) -> None:
    kind = str(row["kind"])
    if kind in LOCO_KINDS:
        if host_kind != "locomotive":
            raise ConflictError(
                f"{row['code']} is a {kind} wheelset; it fits a locomotive,"
                f" not a {host['kind']}"
            )
        return
    if host_kind != "vehicle":
        raise ConflictError(
            f"{row['code']} is a {kind} wheelset; it fits a vehicle,"
            " not a locomotive"
        )
    allowed = VEHICLE_KIND_FOR[kind]
    if host["kind"] not in allowed:
        raise ConflictError(
            f"{row['code']} is a {kind} wheelset; it does not fit"
            f" a {host['kind']} (allowed: {', '.join(allowed)})"
        )


def _fit_problems(store: Store, row: dict[str, Any], on: date) -> list[str]:
    """Why this set cannot be fitted today, beyond its status."""
    problems: list[str] = []
    if row["status"] == "condemned":
        problems.append("wheelset is condemned")
    elif row["status"] == "scrapped":
        problems.append("wheelset is scrapped")
    elif row["status"] == "quarantined":
        problems.append("wheelset is quarantined")
    elif row["status"] == "workshop":
        problems.append("wheelset is in the workshop")
    elif row["status"] == "restricted":
        problems.append("wheelset is restricted")
    if _open_assignment(store, int(row["id"])) is not None:
        problems.append("wheelset is already fitted to a vehicle")
    latest = _latest_measurement(store, int(row["id"]))
    if latest is None:
        problems.append("no profile measurement recorded")
    else:
        age = (on - parse_stored_date(latest["measured_on"])).days
        if age < 0:
            problems.append("latest measurement is dated in the future")
        elif age > FIT_MEASUREMENT_MAX_AGE_DAYS:
            problems.append(
                f"latest measurement is {age} days old"
                f" (fitting needs one within {FIT_MEASUREMENT_MAX_AGE_DAYS})"
            )
        if latest["verdict"] in ("restricted", "quarantined", "condemned"):
            problems.append(f"latest measurement verdict is {latest['verdict']}")
        if not (
            int(row["back_to_back_min_tenths"])
            <= int(latest["back_to_back_tenths"])
            <= int(row["back_to_back_max_tenths"])
        ):
            problems.append(
                "back-to-back "
                f"{format_tenths(int(latest['back_to_back_tenths']))}"
                " is outside limits"
            )
    if int(row["current_diameter_tenths"]) < int(row["min_diameter_tenths"]):
        problems.append("diameter below condemning minimum")
    axle = _latest_axle_test(store, int(row["id"]))
    if axle is None:
        problems.append("no axle test recorded")
    elif axle["result"] == "fail":
        problems.append("latest axle test failed")
    elif axle["next_due_on"] is not None and str(axle["next_due_on"]) < on.isoformat():
        problems.append(f"axle test overdue since {axle['next_due_on']}")
    bearing = _latest_bearing_exam(store, int(row["id"]))
    if bearing is None:
        problems.append("no bearing exam recorded")
    elif bearing["result"] in ("fail", "replace"):
        problems.append(f"latest bearing exam result is {bearing['result']}")
    elif (
        bearing["next_due_on"] is not None
        and str(bearing["next_due_on"]) < on.isoformat()
    ):
        problems.append(f"bearing exam overdue since {bearing['next_due_on']}")
    for restriction in _open_restrictions(store, int(row["id"])):
        if restriction["kind"] in ("quarantine", "withdrawn"):
            problems.append(f"{restriction['kind']}: {restriction['reason']}")
    return problems


def _position(value: str) -> str:
    position = require_text(value, what="position", max_len=40).lower()
    if any(ch.isspace() for ch in position):
        raise ValidationError(f"position must not contain spaces: {value!r}")
    return position


def _open_assignment_for_position(
    store: Store, host_kind: str, host_id: int, position: str
) -> dict[str, Any] | None:
    column = "locomotive_id" if host_kind == "locomotive" else "vehicle_id"
    return store.one(
        f"SELECT * FROM wheelset_assignments WHERE {column} = ?"  # noqa: S608
        " AND position = ? AND removed_on IS NULL",
        (host_id, position),
    )


def _assignment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    host = _host_view(store, row)
    run_m = (
        int(row["removed_mileage_m"]) - int(row["fitted_mileage_m"])
        if row["removed_mileage_m"] is not None
        else None
    )
    return {
        **_pick(
            row,
            "id",
            "code",
            "host_kind",
            "position",
            "fitted_on",
            "fitted_mileage_m",
            "removed_on",
            "removed_mileage_m",
            "removal_reason",
            "notes",
        ),
        "wheelset": get_wheelset(store, int(row["wheelset_id"]))["code"],
        "host_number": host["host_number"] if host else None,
        "fitted_by": person_code(store, row["fitted_by_id"]),
        "removed_by": person_code(store, row["removed_by_id"]),
        "run_m": run_m,
        "open": row["removed_on"] is None,
    }


def _create_assignment(
    store: Store,
    *,
    row: dict[str, Any],
    host_kind: str,
    host: dict[str, Any],
    position: str,
    fitted_on: date,
    fitted_by_id: int,
    notes: str,
) -> dict[str, Any]:
    try:
        assignment_id = store.execute(
            "INSERT INTO wheelset_assignments (code, wheelset_id,"
            " host_kind, locomotive_id, vehicle_id, position, fitted_on,"
            " fitted_by_id, fitted_mileage_m, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                next_code(store, "wheelset_assignments", "WSA"),
                row["id"],
                host_kind,
                host["id"] if host_kind == "locomotive" else None,
                host["id"] if host_kind == "vehicle" else None,
                position,
                fitted_on.isoformat(),
                fitted_by_id,
                row["mileage_m"],
                notes.strip(),
                now_iso(),
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise conflict_or_validation(
            exc,
            f"position {position} on {host['number']} is already"
            " occupied, or the wheelset is already fitted",
        ) from exc
    return get_assignment(store, assignment_id)


def fit_wheelset(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    host_kind: str,
    host_ref: Ref,
    position: str,
    by_ref: Ref,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Fit a spare, evidenced wheelset under a vehicle position."""
    actor = require_actor(actor)
    require_choice(host_kind, HOST_KINDS, "host kind")
    position = _position(position)
    on = _today(on)
    with store.write():
        row = get_wheelset(store, ref)
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        host = _resolve_host(store, host_kind, host_ref)
        _check_kind_for_host(row, host_kind, host)
        if host["status"] == "withdrawn":
            raise ConflictError(
                f"{host['number']} is withdrawn; wheelsets are not"
                " fitted under withdrawn stock"
            )
        if on.isoformat() < str(row["acquired_on"]):
            raise ValidationError("cannot fit a wheelset before it was acquired")
        problems = _fit_problems(store, row, on)
        if problems:
            raise FitnessError(
                f"{row['code']} cannot be fitted: " + "; ".join(problems)
            )
        occupant = _open_assignment_for_position(
            store, host_kind, int(host["id"]), position
        )
        if occupant is not None:
            raise ConflictError(
                f"position {position} on {host['number']} already carries"
                f" {get_wheelset(store, int(occupant['wheelset_id']))['code']}"
            )
        assignment = _create_assignment(
            store,
            row=row,
            host_kind=host_kind,
            host=host,
            position=position,
            fitted_on=on,
            fitted_by_id=int(by["id"]),
            notes=notes,
        )
        _refresh_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "wheelset.fit",
            int(row["id"]),
            {
                "assignment": assignment["code"],
                "host_kind": host_kind,
                "host": host["number"],
                "position": position,
                "by": by["code"],
            },
        )
        view = _wheelset_view(store, get_wheelset(store, row["id"]), on)
        view["assignment"] = _assignment_view(store, assignment)
        return view


def remove_wheelset(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    reason: str,
    mileage_m: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Remove a fitted wheelset, closing its assignment.

    ``mileage_m`` is the wheelset odometer at removal; it may not
    run backwards, and the run under this host is the difference
    from the fitted mileage.
    """
    actor = require_actor(actor)
    reason = require_text(reason, what="removal reason", max_len=300)
    on = _today(on)
    with store.write():
        row = get_wheelset(store, ref)
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        assignment = _open_assignment(store, int(row["id"]))
        if assignment is None:
            raise ConflictError(f"{row['code']} is not fitted to any vehicle")
        if on.isoformat() < str(assignment["fitted_on"]):
            raise ValidationError("removal date is before the fitting date")
        odometer = int(row["mileage_m"]) if mileage_m is None else mileage_m
        require_int_range(odometer, what="mileage_m", low=0, high=1_000_000_000)
        if odometer < int(row["mileage_m"]):
            raise ValidationError(
                f"mileage runs backwards: {odometer}m is below the"
                f" recorded {row['mileage_m']}m"
            )
        if odometer < int(assignment["fitted_mileage_m"]):
            raise ValidationError("removal mileage is below the fitted mileage")
        store.execute(
            "UPDATE wheelset_assignments SET removed_on = ?,"
            " removed_by_id = ?, removed_mileage_m = ?,"
            " removal_reason = ? WHERE id = ?",
            (on.isoformat(), by["id"], odometer, reason, assignment["id"]),
        )
        store.execute(
            "UPDATE wheelset_units SET mileage_m = ? WHERE id = ?",
            (odometer, row["id"]),
        )
        _refresh_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "wheelset.remove",
            int(row["id"]),
            {
                "assignment": assignment["code"],
                "reason": reason,
                "mileage_m": odometer,
                "by": by["code"],
            },
        )
        view = _wheelset_view(store, get_wheelset(store, row["id"]), on)
        view["assignment"] = _assignment_view(
            store, get_assignment(store, int(assignment["id"]))
        )
        return view


def list_assignments(
    store: Store,
    *,
    wheelset_ref: Ref | None = None,
    host_kind: str | None = None,
    host_ref: Ref | None = None,
    open_only: bool = False,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM wheelset_assignments WHERE 1 = 1"
    params: list[Any] = []
    if wheelset_ref is not None:
        sql += " AND wheelset_id = ?"
        params.append(get_wheelset(store, wheelset_ref)["id"])
    if host_kind is not None:
        require_choice(host_kind, HOST_KINDS, "host kind")
        sql += " AND host_kind = ?"
        params.append(host_kind)
    if host_ref is not None:
        if host_kind is None:
            raise ValidationError("host_kind is required with a host reference")
        host = _resolve_host(store, host_kind, host_ref)
        column = "locomotive_id" if host_kind == "locomotive" else "vehicle_id"
        sql += f" AND {column} = ?"  # noqa: S608
        params.append(host["id"])
    if open_only:
        sql += " AND removed_on IS NULL"
    sql += " ORDER BY fitted_on, id"
    return [_assignment_view(store, r) for r in store.all(sql, tuple(params))]


def show_assignment(store: Store, ref: Ref) -> dict[str, Any]:
    return _assignment_view(store, get_assignment(store, ref))


def host_wheelsets(
    store: Store, host_kind: str, host_ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Every position under one locomotive or vehicle, with fitness."""
    require_choice(host_kind, HOST_KINDS, "host kind")
    on = _today(on)
    host = _resolve_host(store, host_kind, host_ref)
    assignments = list_assignments(
        store, host_kind=host_kind, host_ref=host_ref, open_only=True
    )
    positions: list[dict[str, Any]] = []
    for assignment in assignments:
        wheelset = show_wheelset(store, str(assignment["wheelset"]), on=on)
        positions.append(
            {
                "position": assignment["position"],
                "assignment": assignment["code"],
                "wheelset": wheelset["code"],
                "serial": wheelset["serial"],
                "status": wheelset["status"],
                "fit": wheelset["fit"],
                "unfit_reasons": wheelset["unfit_reasons"],
                "current_diameter": wheelset["current_diameter"],
                "measurement_due_on": wheelset["measurement_due_on"],
            }
        )
    positions.sort(key=lambda p: str(p["position"]))
    return {
        "host_kind": host_kind,
        "host_number": host["number"],
        "host_status": host["status"],
        "on": on.isoformat(),
        "positions": positions,
        "count": len(positions),
        "all_fit": all(p["fit"] for p in positions),
        "unfit_positions": [p["position"] for p in positions if not p["fit"]],
    }


# Profile measurements: judged against the wheelset's own limits.


def judge_profile(
    row: dict[str, Any],
    *,
    left_diameter_tenths: int,
    right_diameter_tenths: int,
    left_flange_thickness_tenths: int,
    right_flange_thickness_tenths: int,
    left_flange_height_tenths: int,
    right_flange_height_tenths: int,
    left_tread_hollow_tenths: int,
    right_tread_hollow_tenths: int,
    back_to_back_tenths: int,
) -> tuple[str, list[dict[str, Any]]]:
    """Verdict and breaches for one profile against ``row`` limits.

    Pure integer arithmetic, shared by measurement recording and
    by turning completion so the two judgements cannot drift.
    Each breach names the dimension, side, measured value, limit
    and severity; the verdict is the worst severity present.
    """
    breaches: list[dict[str, Any]] = []

    def breach(
        dimension: str, side: str, measured: int, limit: int, severity: str
    ) -> None:
        breaches.append(
            {
                "dimension": dimension,
                "side": side,
                "measured_tenths": measured,
                "measured": format_tenths(measured),
                "limit_tenths": limit,
                "limit": format_tenths(limit),
                "severity": severity,
            }
        )

    min_diameter = int(row["min_diameter_tenths"])
    for side, diameter in (
        ("left", left_diameter_tenths),
        ("right", right_diameter_tenths),
    ):
        if diameter < min_diameter:
            breach("diameter", side, diameter, min_diameter, "condemned")
        elif diameter - min_diameter <= MONITOR_DIAMETER_MARGIN_TENTHS:
            breach("diameter_margin", side, diameter, min_diameter, "monitor")
    flange_min = int(row["flange_thickness_min_tenths"])
    for side, thickness in (
        ("left", left_flange_thickness_tenths),
        ("right", right_flange_thickness_tenths),
    ):
        if thickness < flange_min - QUARANTINE_FLANGE_SHORTFALL_TENTHS:
            breach("flange_thickness", side, thickness, flange_min, "quarantined")
        elif thickness < flange_min:
            breach("flange_thickness", side, thickness, flange_min, "restricted")
        elif thickness - flange_min <= MONITOR_FLANGE_MARGIN_TENTHS:
            breach("flange_margin", side, thickness, flange_min, "monitor")
    height_max = int(row["flange_height_max_tenths"])
    for side, height in (
        ("left", left_flange_height_tenths),
        ("right", right_flange_height_tenths),
    ):
        if height > height_max + QUARANTINE_HEIGHT_EXCESS_TENTHS:
            breach("flange_height", side, height, height_max, "quarantined")
        elif height > height_max:
            breach("flange_height", side, height, height_max, "restricted")
    hollow_max = int(row["tread_hollow_max_tenths"])
    for side, hollow in (
        ("left", left_tread_hollow_tenths),
        ("right", right_tread_hollow_tenths),
    ):
        if hollow > hollow_max + QUARANTINE_HOLLOW_EXCESS_TENTHS:
            breach("tread_hollow", side, hollow, hollow_max, "quarantined")
        elif hollow > hollow_max:
            breach("tread_hollow", side, hollow, hollow_max, "restricted")
    diff = abs(left_diameter_tenths - right_diameter_tenths)
    diff_max = int(row["diameter_diff_max_tenths"])
    if diff > 2 * diff_max:
        breach("diameter_difference", "both", diff, diff_max, "quarantined")
    elif diff > diff_max:
        breach("diameter_difference", "both", diff, diff_max, "restricted")
    back_min = int(row["back_to_back_min_tenths"])
    back_max = int(row["back_to_back_max_tenths"])
    if back_to_back_tenths < back_min:
        breach("back_to_back", "both", back_to_back_tenths, back_min, "quarantined")
    elif back_to_back_tenths > back_max:
        breach("back_to_back", "both", back_to_back_tenths, back_max, "quarantined")
    if not breaches:
        return "pass", breaches
    verdict = max(
        (str(b["severity"]) for b in breaches),
        key=lambda severity: _VERDICT_RANK[severity],
    )
    return verdict, breaches


def _breach_reason(breach: dict[str, Any]) -> str:
    return (
        f"{breach['dimension']} ({breach['side']})"
        f" {breach['measured']} against limit {breach['limit']}"
    )


def _measurement_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        **_pick(
            row,
            "id",
            "code",
            "measured_on",
            "mileage_m",
            "left_diameter_tenths",
            "right_diameter_tenths",
            "left_flange_thickness_tenths",
            "right_flange_thickness_tenths",
            "left_flange_height_tenths",
            "right_flange_height_tenths",
            "left_tread_hollow_tenths",
            "right_tread_hollow_tenths",
            "back_to_back_tenths",
            "verdict",
            "notes",
        ),
        "wheelset": get_wheelset(store, int(row["wheelset_id"]))["code"],
        "measured_by": person_code(store, row["measured_by_id"]),
        "diameter_difference_tenths": abs(
            int(row["left_diameter_tenths"]) - int(row["right_diameter_tenths"])
        ),
        "min_flange_thickness_tenths": min(
            int(row["left_flange_thickness_tenths"]),
            int(row["right_flange_thickness_tenths"]),
        ),
        "back_to_back": format_tenths(int(row["back_to_back_tenths"])),
        "breaches": [b for b in str(row["breaches"]).split("; ") if b],
    }


def record_measurement(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    measured_by_ref: Ref,
    left_diameter_tenths: int,
    right_diameter_tenths: int,
    left_flange_thickness_tenths: int,
    right_flange_thickness_tenths: int,
    left_flange_height_tenths: int,
    right_flange_height_tenths: int,
    left_tread_hollow_tenths: int,
    right_tread_hollow_tenths: int,
    back_to_back_tenths: int,
    mileage_m: int | None = None,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record and judge a profile measurement.

    Out-of-tolerance dimensions raise restrictions in the same
    transaction; a diameter below the minimum condemns the set
    (authorisation and disposal still follow through the
    condemnation book).  A clean or monitor measurement clears
    earlier measurement restrictions it has answered.
    """
    actor = require_actor(actor)
    on = _today(on)
    _tenths(left_diameter_tenths, "left_diameter_tenths", 2500, 23000)
    _tenths(right_diameter_tenths, "right_diameter_tenths", 2500, 23000)
    _tenths(left_flange_thickness_tenths, "left_flange_thickness_tenths", 50, 500)
    _tenths(right_flange_thickness_tenths, "right_flange_thickness_tenths", 50, 500)
    _tenths(left_flange_height_tenths, "left_flange_height_tenths", 100, 600)
    _tenths(right_flange_height_tenths, "right_flange_height_tenths", 100, 600)
    _tenths(left_tread_hollow_tenths, "left_tread_hollow_tenths", 0, 300)
    _tenths(right_tread_hollow_tenths, "right_tread_hollow_tenths", 0, 300)
    _tenths(back_to_back_tenths, "back_to_back_tenths", 10000, 16000)
    with store.write():
        row = get_wheelset(store, ref)
        by = get_person(store, measured_by_ref)
        _require_fitter(store, by, on)
        if row["status"] in ("condemned", "scrapped"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; it is not measured"
                " back into the book"
            )
        if on.isoformat() < str(row["acquired_on"]):
            raise ValidationError("measurement date is before acquisition")
        latest = _latest_measurement(store, int(row["id"]))
        if latest is not None and on.isoformat() < str(latest["measured_on"]):
            raise ValidationError(
                "measurement date is before the latest measurement"
                f" ({latest['measured_on']}); the book runs forwards"
            )
        odometer = int(row["mileage_m"]) if mileage_m is None else mileage_m
        require_int_range(odometer, what="mileage_m", low=0, high=1_000_000_000)
        if odometer < int(row["mileage_m"]):
            raise ValidationError(
                f"mileage runs backwards: {odometer}m is below the"
                f" recorded {row['mileage_m']}m"
            )
        verdict, breaches = judge_profile(
            row,
            left_diameter_tenths=left_diameter_tenths,
            right_diameter_tenths=right_diameter_tenths,
            left_flange_thickness_tenths=left_flange_thickness_tenths,
            right_flange_thickness_tenths=right_flange_thickness_tenths,
            left_flange_height_tenths=left_flange_height_tenths,
            right_flange_height_tenths=right_flange_thickness_tenths,
            left_tread_hollow_tenths=left_tread_hollow_tenths,
            right_tread_hollow_tenths=right_tread_hollow_tenths,
            back_to_back_tenths=back_to_back_tenths,
        )
        breach_text = "; ".join(_breach_reason(b) for b in breaches)
        measurement_id = store.execute(
            "INSERT INTO wheelset_measurements (code, wheelset_id,"
            " measured_on, measured_by_id, mileage_m,"
            " left_diameter_tenths, right_diameter_tenths,"
            " left_flange_thickness_tenths,"
            " right_flange_thickness_tenths,"
            " left_flange_height_tenths, right_flange_height_tenths,"
            " left_tread_hollow_tenths, right_tread_hollow_tenths,"
            " back_to_back_tenths, verdict, breaches, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                next_code(store, "wheelset_measurements", "WSM"),
                row["id"],
                on.isoformat(),
                by["id"],
                odometer,
                left_diameter_tenths,
                right_diameter_tenths,
                left_flange_thickness_tenths,
                right_flange_thickness_tenths,
                left_flange_height_tenths,
                right_flange_height_tenths,
                left_tread_hollow_tenths,
                right_tread_hollow_tenths,
                back_to_back_tenths,
                verdict,
                breach_text,
                notes.strip(),
                now_iso(),
            ),
        )
        measurement = get_measurement(store, measurement_id)
        current = min(left_diameter_tenths, right_diameter_tenths)
        # The stored current diameter never drops below the scrap
        # line in the register column (CHECK); a condemned reading
        # is kept in full on the measurement row itself.
        stored_current = max(current, int(row["min_diameter_tenths"]))
        store.execute(
            "UPDATE wheelset_units SET current_diameter_tenths = ?,"
            " mileage_m = ? WHERE id = ?",
            (stored_current, odometer, row["id"]),
        )
        raised: list[str] = []
        if verdict in ("pass", "monitor"):
            _clear_restrictions(
                store,
                wheelset_id=int(row["id"]),
                source_kind="measurement",
                cleared_on=on,
                cleared_by_id=int(by["id"]),
                clearance=f"measurement {measurement['code']} verdict {verdict}",
            )
        for breach in breaches:
            severity = str(breach["severity"])
            if severity == "monitor":
                kind = "monitor"
                speed: int | None = None
            elif severity == "restricted":
                kind = "speed_limit"
                speed = RESTRICTED_MAX_SPEED_KMH
            elif severity == "quarantined":
                kind = "quarantine"
                speed = None
            else:  # condemned
                kind = "quarantine"
                speed = None
            restriction = _raise_restriction(
                store,
                wheelset_id=int(row["id"]),
                kind=kind,
                source_kind="measurement",
                source_code=str(measurement["code"]),
                reason=_breach_reason(breach),
                raised_on=on,
                raised_by_id=int(by["id"]),
                max_speed_kmh=speed,
            )
            raised.append(str(restriction["code"]))
        if verdict == "condemned":
            _set_status(store, int(row["id"]), "condemned")
        else:
            _refresh_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "wheelset.measure",
            int(row["id"]),
            {
                "measurement": measurement["code"],
                "verdict": verdict,
                "breaches": breach_text,
                "by": by["code"],
            },
        )
        view = _measurement_view(store, measurement)
        view["wheelset_status"] = get_wheelset(store, row["id"])["status"]
        view["restrictions_raised"] = raised
        view["breach_detail"] = breaches
        return view


def list_measurements(
    store: Store, ref: Ref, *, verdict: str | None = None
) -> list[dict[str, Any]]:
    row = get_wheelset(store, ref)
    if verdict is not None:
        require_choice(verdict, VERDICTS, "verdict")
    rows = child_rows(
        store,
        "wheelset_measurements",
        "wheelset_id",
        int(row["id"]),
        "measured_on, id",
    )
    if verdict is not None:
        rows = [r for r in rows if r["verdict"] == verdict]
    return [_measurement_view(store, r) for r in rows]


def show_measurement(store: Store, ref: Ref) -> dict[str, Any]:
    return _measurement_view(store, get_measurement(store, ref))


def _ceil_div(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


def wear_rates(store: Store, ref: Ref) -> dict[str, Any]:
    """Observed wear between the first and latest measurements.

    Rates are integer tenths per 10,000km (flange thickness loss
    and diameter loss), so no float enters the book; a rate is
    ``None`` with a stated reason when the ledger cannot support
    one (fewer than two measurements, no mileage between them, or
    a turning in between that restored the profile).
    """
    row = get_wheelset(store, ref)
    rows = child_rows(
        store,
        "wheelset_measurements",
        "wheelset_id",
        int(row["id"]),
        "measured_on, id",
    )
    base: dict[str, Any] = {
        "wheelset": row["code"],
        "measurements": len(rows),
        "flange_wear_tenths_per_10000km": None,
        "diameter_wear_tenths_per_10000km": None,
        "mileage_between_m": None,
        "days_between": None,
        "mileage_per_day_m": None,
        "reason": None,
    }
    if len(rows) < 2:
        base["reason"] = "fewer than two measurements"
        return base
    # Measure wear only since the last completed turning: turning
    # restores flange thickness, so a rate spanning it is fiction.
    turnings = [
        t
        for t in child_rows(
            store,
            "wheelset_turnings",
            "wheelset_id",
            int(row["id"]),
            "planned_on, id",
        )
        if t["status"] == "completed"
    ]
    since = str(turnings[-1]["completed_on"]) if turnings else ""
    usable = [r for r in rows if str(r["measured_on"]) >= since]
    if len(usable) < 2:
        base["reason"] = "fewer than two measurements since the last turning"
        return base
    first, last = usable[0], usable[-1]
    delta_m = int(last["mileage_m"]) - int(first["mileage_m"])
    days = (
        parse_stored_date(last["measured_on"]) - parse_stored_date(first["measured_on"])
    ).days
    base["from_measurement"] = first["code"]
    base["to_measurement"] = last["code"]
    base["mileage_between_m"] = delta_m
    base["days_between"] = days
    if delta_m <= 0:
        base["reason"] = "no mileage recorded between measurements"
        return base
    flange_first = min(
        int(first["left_flange_thickness_tenths"]),
        int(first["right_flange_thickness_tenths"]),
    )
    flange_last = min(
        int(last["left_flange_thickness_tenths"]),
        int(last["right_flange_thickness_tenths"]),
    )
    diameter_first = min(
        int(first["left_diameter_tenths"]), int(first["right_diameter_tenths"])
    )
    diameter_last = min(
        int(last["left_diameter_tenths"]), int(last["right_diameter_tenths"])
    )
    flange_wear = flange_first - flange_last
    diameter_wear = diameter_first - diameter_last
    # tenths per 10,000km = wear * 10,000,000m / delta_m
    base["flange_wear_tenths"] = flange_wear
    base["diameter_wear_tenths"] = diameter_wear
    base["flange_wear_tenths_per_10000km"] = (
        flange_wear * 10_000_000 // delta_m if flange_wear > 0 else 0
    )
    base["diameter_wear_tenths_per_10000km"] = (
        diameter_wear * 10_000_000 // delta_m if diameter_wear > 0 else 0
    )
    base["mileage_per_day_m"] = delta_m // days if days > 0 else None
    if flange_wear <= 0 and diameter_wear <= 0:
        base["reason"] = "no wear observed between measurements"
    return base


def forecast(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    """Remaining life to each limit at the observed wear rate.

    Remaining mileage is exact integer division against the rate;
    the forecast date spreads that mileage at the observed
    mileage per day.  Either may be ``None`` -- the book says why
    instead of inventing a date.
    """
    on = _today(on)
    row = get_wheelset(store, ref)
    rates = wear_rates(store, ref)
    latest = _latest_measurement(store, int(row["id"]))
    result: dict[str, Any] = {
        "wheelset": row["code"],
        "status": row["status"],
        "on": on.isoformat(),
        "wear": rates,
        "flange_margin_tenths": None,
        "diameter_margin_tenths": int(row["current_diameter_tenths"])
        - int(row["min_diameter_tenths"]),
        "mileage_to_flange_limit_m": None,
        "mileage_to_diameter_limit_m": None,
        "forecast_flange_limit_on": None,
        "forecast_diameter_limit_on": None,
        "limiting_factor": None,
        "measurement_due_on": _measurement_due(store, row),
        "axle_test_due_on": (_latest_axle_test(store, int(row["id"])) or {}).get(
            "next_due_on"
        ),
        "bearing_exam_due_on": (_latest_bearing_exam(store, int(row["id"])) or {}).get(
            "next_due_on"
        ),
    }
    if latest is not None:
        result["flange_margin_tenths"] = min(
            int(latest["left_flange_thickness_tenths"]),
            int(latest["right_flange_thickness_tenths"]),
        ) - int(row["flange_thickness_min_tenths"])

    def remaining_mileage(margin_tenths: int | None, rate: Any) -> int | None:
        if margin_tenths is None or not rate:
            return None
        if margin_tenths <= 0:
            return 0
        # rate is tenths per 10,000km; invert exactly, rounding up
        # so the forecast never promises mileage past the limit.
        return _ceil_div(margin_tenths * 10_000_000, int(rate))

    flange_m = remaining_mileage(
        result["flange_margin_tenths"],
        rates["flange_wear_tenths_per_10000km"],
    )
    diameter_m = remaining_mileage(
        result["diameter_margin_tenths"],
        rates["diameter_wear_tenths_per_10000km"],
    )
    result["mileage_to_flange_limit_m"] = flange_m
    result["mileage_to_diameter_limit_m"] = diameter_m
    per_day = rates["mileage_per_day_m"]

    def forecast_date(remaining_m: int | None) -> str | None:
        if remaining_m is None or not per_day:
            return None
        return (on + timedelta(days=_ceil_div(remaining_m, int(per_day)))).isoformat()

    result["forecast_flange_limit_on"] = forecast_date(flange_m)
    result["forecast_diameter_limit_on"] = forecast_date(diameter_m)
    candidates = [
        (value, name)
        for value, name in (
            (flange_m, "flange_thickness"),
            (diameter_m, "diameter"),
        )
        if value is not None
    ]
    if candidates:
        result["limiting_factor"] = min(candidates)[1]
        result["mileage_to_limit_m"] = min(candidates)[0]
    else:
        result["mileage_to_limit_m"] = None
    return result


# Wheel lathe turnings.


def _turning_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    metal = (
        int(row["before_diameter_tenths"]) - int(row["after_diameter_tenths"])
        if row["before_diameter_tenths"] is not None
        and row["after_diameter_tenths"] is not None
        else None
    )
    return {
        **_pick(
            row,
            "id",
            "code",
            "lathe",
            "reason",
            "target_diameter_tenths",
            "status",
            "planned_on",
            "started_on",
            "completed_on",
            "before_diameter_tenths",
            "after_diameter_tenths",
            "after_flange_thickness_tenths",
            "after_flange_height_tenths",
            "after_tread_hollow_tenths",
            "after_back_to_back_tenths",
            "cost_cents",
            "cancel_reason",
            "notes",
        ),
        "wheelset": get_wheelset(store, int(row["wheelset_id"]))["code"],
        "target_diameter": format_tenths(int(row["target_diameter_tenths"])),
        "planned_by": person_code(store, row["planned_by_id"]),
        "operator": person_code(store, row["operator_id"]),
        "metal_removed_tenths": metal,
        "metal_removed": format_tenths(metal) if metal is not None else None,
        "depth_of_cut_per_side_tenths": metal // 2 if metal is not None else None,
        "cost": format_money(int(row["cost_cents"])),
    }


def plan_turning(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    lathe: str,
    reason: str,
    target_diameter_tenths: int,
    planned_by_ref: Ref,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Plan a lathe turning; the target may not breach the minimum."""
    actor = require_actor(actor)
    lathe = require_text(lathe, what="lathe", max_len=80)
    reason = require_text(reason, what="turning reason", max_len=300)
    _tenths(target_diameter_tenths, "target_diameter_tenths", 2500, 23000)
    on = _today(on)
    with store.write():
        row = get_wheelset(store, ref)
        by = get_person(store, planned_by_ref)
        _require_fitter(store, by, on)
        if row["status"] in ("condemned", "scrapped"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; turning cannot save it"
            )
        if _open_assignment(store, int(row["id"])) is not None:
            raise ConflictError(
                f"{row['code']} is fitted under a vehicle; remove it"
                " (or swap it out) before planning a turning"
            )
        if target_diameter_tenths < int(row["min_diameter_tenths"]):
            raise FitnessError(
                "target diameter "
                f"{format_tenths(target_diameter_tenths)} is below the"
                " condemning minimum "
                f"{format_tenths(int(row['min_diameter_tenths']))}"
            )
        if target_diameter_tenths >= int(row["current_diameter_tenths"]):
            raise ValidationError(
                "target diameter must be below the current diameter"
                f" {format_tenths(int(row['current_diameter_tenths']))};"
                " a turning removes metal"
            )
        open_turning = store.one(
            "SELECT code FROM wheelset_turnings WHERE wheelset_id = ?"
            " AND status IN ('planned', 'in_progress') ORDER BY id",
            (row["id"],),
        )
        if open_turning is not None:
            raise ConflictError(
                f"{row['code']} already has turning {open_turning['code']}"
                " open; finish or cancel it first"
            )
        turning_id = store.execute(
            "INSERT INTO wheelset_turnings (code, wheelset_id, lathe,"
            " reason, target_diameter_tenths, planned_on, planned_by_id,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                next_code(store, "wheelset_turnings", "WST"),
                row["id"],
                lathe,
                reason,
                target_diameter_tenths,
                on.isoformat(),
                by["id"],
                notes.strip(),
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "wheelset.turning.plan",
            int(row["id"]),
            {"turning": get_turning(store, turning_id)["code"], "by": by["code"]},
        )
        return _turning_view(store, get_turning(store, turning_id))


def start_turning(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    operator_ref: Ref,
    on: date | None = None,
) -> dict[str, Any]:
    """Put the wheelset on the lathe; it enters the workshop."""
    actor = require_actor(actor)
    on = _today(on)
    with store.write():
        turning = get_turning(store, ref)
        operator = get_person(store, operator_ref)
        _require_fitter(store, operator, on)
        check_transition(
            "turning", str(turning["status"]), "in_progress", TURNING_STATUSES
        )
        row = get_wheelset(store, int(turning["wheelset_id"]))
        if row["status"] in ("condemned", "scrapped"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        if _open_assignment(store, int(row["id"])) is not None:
            raise ConflictError(
                f"{row['code']} has been fitted since the turning was"
                " planned; remove it first"
            )
        if on.isoformat() < str(turning["planned_on"]):
            raise ValidationError("turning cannot start before it was planned")
        store.execute(
            "UPDATE wheelset_turnings SET status = 'in_progress',"
            " started_on = ?, operator_id = ?,"
            " before_diameter_tenths = ? WHERE id = ?",
            (
                on.isoformat(),
                operator["id"],
                row["current_diameter_tenths"],
                turning["id"],
            ),
        )
        _set_status(store, int(row["id"]), "workshop")
        _audit(
            store,
            actor,
            "wheelset.turning.start",
            int(row["id"]),
            {"turning": turning["code"], "operator": operator["code"]},
        )
        return _turning_view(store, get_turning(store, turning["id"]))


def complete_turning(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    after_diameter_tenths: int,
    after_flange_thickness_tenths: int,
    after_flange_height_tenths: int,
    after_tread_hollow_tenths: int,
    after_back_to_back_tenths: int,
    cost_cents: int = 0,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Complete a turning with its restored profile.

    The after-profile is judged by the same ``judge_profile`` as
    a measurement: below-minimum diameter, a flange still thin, a
    hollow still deep or a back-to-back outside its band all
    refuse completion, so the lathe cannot hand back a wheelset
    the book would quarantine.  Completion clears measurement
    restrictions and posts the turning cost once.
    """
    actor = require_actor(actor)
    _tenths(after_diameter_tenths, "after_diameter_tenths", 2500, 23000)
    _tenths(after_flange_thickness_tenths, "after_flange_thickness_tenths", 50, 500)
    _tenths(after_flange_height_tenths, "after_flange_height_tenths", 100, 600)
    _tenths(after_tread_hollow_tenths, "after_tread_hollow_tenths", 0, 300)
    _tenths(after_back_to_back_tenths, "after_back_to_back_tenths", 10000, 16000)
    _money(cost_cents)
    on = _today(on)
    with store.write():
        turning = get_turning(store, ref)
        check_transition(
            "turning", str(turning["status"]), "completed", TURNING_STATUSES
        )
        row = get_wheelset(store, int(turning["wheelset_id"]))
        if on.isoformat() < str(turning["started_on"]):
            raise ValidationError("turning cannot complete before it started")
        before = int(turning["before_diameter_tenths"])
        if after_diameter_tenths >= before:
            raise ValidationError(
                "after diameter must be below the before diameter"
                f" {format_tenths(before)}; a turning removes metal"
            )
        if after_diameter_tenths < int(row["min_diameter_tenths"]):
            raise FitnessError(
                "after diameter "
                f"{format_tenths(after_diameter_tenths)} is below the"
                " condemning minimum "
                f"{format_tenths(int(row['min_diameter_tenths']))};"
                " the set is condemned, not turned"
            )
        verdict, breaches = judge_profile(
            row,
            left_diameter_tenths=after_diameter_tenths,
            right_diameter_tenths=after_diameter_tenths,
            left_flange_thickness_tenths=after_flange_thickness_tenths,
            right_flange_thickness_tenths=after_flange_thickness_tenths,
            left_flange_height_tenths=after_flange_height_tenths,
            right_flange_height_tenths=after_flange_height_tenths,
            left_tread_hollow_tenths=after_tread_hollow_tenths,
            right_tread_hollow_tenths=after_tread_hollow_tenths,
            back_to_back_tenths=after_back_to_back_tenths,
        )
        hard = [b for b in breaches if b["severity"] != "monitor"]
        if hard:
            raise FitnessError(
                "restored profile is still outside limits: "
                + "; ".join(_breach_reason(b) for b in hard)
            )
        store.execute(
            "UPDATE wheelset_turnings SET status = 'completed',"
            " completed_on = ?, after_diameter_tenths = ?,"
            " after_flange_thickness_tenths = ?,"
            " after_flange_height_tenths = ?,"
            " after_tread_hollow_tenths = ?,"
            " after_back_to_back_tenths = ?, cost_cents = ?,"
            " notes = ? WHERE id = ?",
            (
                on.isoformat(),
                after_diameter_tenths,
                after_flange_thickness_tenths,
                after_flange_height_tenths,
                after_tread_hollow_tenths,
                after_back_to_back_tenths,
                cost_cents,
                notes.strip() or turning["notes"],
                turning["id"],
            ),
        )
        store.execute(
            "UPDATE wheelset_units SET current_diameter_tenths = ?,"
            " status = 'spare' WHERE id = ?",
            (after_diameter_tenths, row["id"]),
        )
        cleared = _clear_restrictions(
            store,
            wheelset_id=int(row["id"]),
            source_kind="measurement",
            cleared_on=on,
            cleared_by_id=int(turning["operator_id"]),
            clearance=f"turning {turning['code']} restored the profile",
        )
        _post_cost(
            store,
            wheelset_id=int(row["id"]),
            kind="turning",
            incurred_on=on,
            amount_cents=cost_cents,
            source_code=str(turning["code"]),
            description=f"wheel lathe turning {turning['code']}",
            recorded_by_id=int(turning["operator_id"]),
        )
        _refresh_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "wheelset.turning.complete",
            int(row["id"]),
            {
                "turning": turning["code"],
                "metal_removed_tenths": before - after_diameter_tenths,
                "verdict": verdict,
                "cleared": cleared,
                "cost_cents": cost_cents,
            },
        )
        view = _turning_view(store, get_turning(store, turning["id"]))
        view["wheelset_status"] = get_wheelset(store, row["id"])["status"]
        view["restrictions_cleared"] = cleared
        return view


def cancel_turning(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = _today(on)
    with store.write():
        turning = get_turning(store, ref)
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        check_transition(
            "turning", str(turning["status"]), "cancelled", TURNING_STATUSES
        )
        store.execute(
            "UPDATE wheelset_turnings SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, turning["id"]),
        )
        row = get_wheelset(store, int(turning["wheelset_id"]))
        if row["status"] == "workshop":
            _set_status(store, int(row["id"]), "spare")
            _refresh_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "wheelset.turning.cancel",
            int(row["id"]),
            {"turning": turning["code"], "reason": reason, "by": by["code"]},
        )
        return _turning_view(store, get_turning(store, turning["id"]))


def list_turnings(
    store: Store,
    *,
    wheelset_ref: Ref | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in TURNING_STATUSES:
        raise ValidationError(f"unknown turning status: {status!r}")
    sql = "SELECT * FROM wheelset_turnings WHERE 1 = 1"
    params: list[Any] = []
    if wheelset_ref is not None:
        sql += " AND wheelset_id = ?"
        params.append(get_wheelset(store, wheelset_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY planned_on, id"
    return [_turning_view(store, r) for r in store.all(sql, tuple(params))]


def show_turning(store: Store, ref: Ref) -> dict[str, Any]:
    return _turning_view(store, get_turning(store, ref))


# Axle tests (ultrasonic and friends) and bearing exams.


def _axle_test_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        **_pick(
            row,
            "id",
            "code",
            "method",
            "tested_on",
            "result",
            "defect_location",
            "defect_depth_tenths",
            "defect_length_tenths",
            "next_due_on",
            "cost_cents",
            "notes",
        ),
        "wheelset": get_wheelset(store, int(row["wheelset_id"]))["code"],
        "tester": person_code(store, row["tester_id"]),
        "cost": format_money(int(row["cost_cents"])),
    }


def record_axle_test(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    method: str,
    tester_ref: Ref,
    result: str,
    defect_location: str = "",
    defect_depth_tenths: int | None = None,
    defect_length_tenths: int | None = None,
    next_due_on: date | None = None,
    cost_cents: int = 0,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record an axle test; a failure quarantines the wheelset.

    A monitored indication needs a defect finding and a short
    re-test horizon; a clean pass may run years.  A pass clears
    axle-test restrictions; it clears nothing else, because a
    sound axle says nothing about a thin flange.
    """
    actor = require_actor(actor)
    require_choice(method, AXLE_METHODS, "axle test method")
    require_choice(result, AXLE_RESULTS, "axle test result")
    _money(cost_cents)
    on = _today(on)
    if defect_depth_tenths is not None:
        _tenths(defect_depth_tenths, "defect_depth_tenths", 1, 2000)
    if defect_length_tenths is not None:
        _tenths(defect_length_tenths, "defect_length_tenths", 1, 5000)
    if result == "pass":
        if defect_location.strip() or defect_depth_tenths is not None:
            raise ValidationError("a passing axle test records no defect finding")
        if next_due_on is None:
            next_due_on = on + timedelta(days=AXLE_PASS_MAX_DAYS)
        horizon = (next_due_on - on).days
        if horizon <= 0 or horizon > AXLE_PASS_MAX_DAYS:
            raise ValidationError(
                f"next axle test must be within {AXLE_PASS_MAX_DAYS} days"
            )
    elif result == "monitor":
        if not defect_location.strip() or defect_depth_tenths is None:
            raise ValidationError(
                "a monitored axle indication needs a defect location" " and depth"
            )
        if next_due_on is None:
            next_due_on = on + timedelta(days=AXLE_MONITOR_MAX_DAYS)
        horizon = (next_due_on - on).days
        if horizon <= 0 or horizon > AXLE_MONITOR_MAX_DAYS:
            raise ValidationError(
                "a monitored axle indication is re-tested within"
                f" {AXLE_MONITOR_MAX_DAYS} days"
            )
    else:  # fail
        if not defect_location.strip() or defect_depth_tenths is None:
            raise ValidationError(
                "a failed axle test needs a defect location and depth"
            )
        if next_due_on is not None:
            raise ValidationError(
                "a failed axle has no next test date; it is quarantined"
            )
    with store.write():
        row = get_wheelset(store, ref)
        tester = get_person(store, tester_ref)
        _require_fitter(store, tester, on)
        if row["status"] in ("condemned", "scrapped"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        latest = _latest_axle_test(store, int(row["id"]))
        if latest is not None and on.isoformat() < str(latest["tested_on"]):
            raise ValidationError("axle test date is before the latest test")
        test_id = store.execute(
            "INSERT INTO wheelset_axle_tests (code, wheelset_id, method,"
            " tested_on, tester_id, result, defect_location,"
            " defect_depth_tenths, defect_length_tenths, next_due_on,"
            " cost_cents, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                next_code(store, "wheelset_axle_tests", "WSU"),
                row["id"],
                method,
                on.isoformat(),
                tester["id"],
                result,
                defect_location.strip(),
                defect_depth_tenths,
                defect_length_tenths,
                next_due_on.isoformat() if next_due_on else None,
                cost_cents,
                notes.strip(),
                now_iso(),
            ),
        )
        test = get_axle_test(store, test_id)
        raised: list[str] = []
        cleared: list[str] = []
        if result == "pass":
            cleared = _clear_restrictions(
                store,
                wheelset_id=int(row["id"]),
                source_kind="axle_test",
                cleared_on=on,
                cleared_by_id=int(tester["id"]),
                clearance=f"axle test {test['code']} passed",
            )
        elif result == "monitor":
            restriction = _raise_restriction(
                store,
                wheelset_id=int(row["id"]),
                kind="monitor",
                source_kind="axle_test",
                source_code=str(test["code"]),
                reason=(
                    f"axle indication at {defect_location.strip()}"
                    f" depth {format_tenths(int(defect_depth_tenths or 0))}"
                ),
                raised_on=on,
                raised_by_id=int(tester["id"]),
            )
            raised.append(str(restriction["code"]))
        else:
            restriction = _raise_restriction(
                store,
                wheelset_id=int(row["id"]),
                kind="quarantine",
                source_kind="axle_test",
                source_code=str(test["code"]),
                reason=(
                    f"axle defect at {defect_location.strip()}"
                    f" depth {format_tenths(int(defect_depth_tenths or 0))}"
                ),
                raised_on=on,
                raised_by_id=int(tester["id"]),
            )
            raised.append(str(restriction["code"]))
        _post_cost(
            store,
            wheelset_id=int(row["id"]),
            kind="axle_test",
            incurred_on=on,
            amount_cents=cost_cents,
            source_code=str(test["code"]),
            description=f"{method} axle test {test['code']}",
            recorded_by_id=int(tester["id"]),
        )
        _refresh_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "wheelset.axle_test",
            int(row["id"]),
            {
                "test": test["code"],
                "method": method,
                "result": result,
                "tester": tester["code"],
            },
        )
        view = _axle_test_view(store, test)
        view["wheelset_status"] = get_wheelset(store, row["id"])["status"]
        view["restrictions_raised"] = raised
        view["restrictions_cleared"] = cleared
        return view


def list_axle_tests(
    store: Store,
    *,
    wheelset_ref: Ref | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    if result is not None:
        require_choice(result, AXLE_RESULTS, "axle test result")
    sql = "SELECT * FROM wheelset_axle_tests WHERE 1 = 1"
    params: list[Any] = []
    if wheelset_ref is not None:
        sql += " AND wheelset_id = ?"
        params.append(get_wheelset(store, wheelset_ref)["id"])
    if result is not None:
        sql += " AND result = ?"
        params.append(result)
    sql += " ORDER BY tested_on, id"
    return [_axle_test_view(store, r) for r in store.all(sql, tuple(params))]


def show_axle_test(store: Store, ref: Ref) -> dict[str, Any]:
    return _axle_test_view(store, get_axle_test(store, ref))


def _bearing_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        **_pick(
            row,
            "id",
            "code",
            "bearing_kind",
            "side",
            "examined_on",
            "clearance_tenths",
            "clearance_limit_tenths",
            "lubricant",
            "result",
            "next_due_on",
            "cost_cents",
            "notes",
        ),
        "wheelset": get_wheelset(store, int(row["wheelset_id"]))["code"],
        "examiner": person_code(store, row["examiner_id"]),
        "clearance": format_tenths(int(row["clearance_tenths"])),
        "clearance_margin_tenths": int(row["clearance_limit_tenths"])
        - int(row["clearance_tenths"]),
        "cost": format_money(int(row["cost_cents"])),
    }


def record_bearing_exam(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    bearing_kind: str,
    side: str,
    examiner_ref: Ref,
    clearance_tenths: int,
    clearance_limit_tenths: int,
    result: str,
    lubricant: str = "",
    next_due_on: date | None = None,
    cost_cents: int = 0,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a bearing/axlebox exam.

    Clearance beyond its limit cannot be recorded as a pass.
    ``adjust`` restricts speed until a passing exam, ``replace``
    withdraws the set, ``fail`` quarantines it; a pass clears
    bearing restrictions only.
    """
    actor = require_actor(actor)
    require_choice(bearing_kind, BEARING_KINDS, "bearing kind")
    require_choice(side, BEARING_SIDES, "bearing side")
    require_choice(result, BEARING_RESULTS, "bearing exam result")
    _tenths(clearance_tenths, "clearance_tenths", 0, 500)
    _tenths(clearance_limit_tenths, "clearance_limit_tenths", 1, 500)
    _money(cost_cents)
    on = _today(on)
    over = clearance_tenths > clearance_limit_tenths
    if result == "pass" and over:
        raise FitnessError(
            f"bearing clearance {format_tenths(clearance_tenths)} exceeds"
            f" its limit {format_tenths(clearance_limit_tenths)};"
            " that is not a pass"
        )
    if result in ("replace", "fail") and not over and not notes.strip():
        raise ValidationError(
            f"a {result} bearing exam within clearance limits needs"
            " notes saying what was found"
        )
    if result == "fail":
        if next_due_on is not None:
            raise ValidationError(
                "a failed bearing has no next exam date; it is quarantined"
            )
    else:
        horizon_days = (
            BEARING_PASS_MAX_DAYS if result == "pass" else BEARING_MONITOR_MAX_DAYS
        )
        if next_due_on is None:
            next_due_on = on + timedelta(days=horizon_days)
        horizon = (next_due_on - on).days
        if horizon <= 0 or horizon > horizon_days:
            raise ValidationError(
                f"next bearing exam must be within {horizon_days} days"
                f" for a {result} result"
            )
    with store.write():
        row = get_wheelset(store, ref)
        examiner = get_person(store, examiner_ref)
        _require_fitter(store, examiner, on)
        if row["status"] in ("condemned", "scrapped"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        latest = _latest_bearing_exam(store, int(row["id"]))
        if latest is not None and on.isoformat() < str(latest["examined_on"]):
            raise ValidationError("bearing exam date is before the latest exam")
        exam_id = store.execute(
            "INSERT INTO wheelset_bearing_exams (code, wheelset_id,"
            " bearing_kind, side, examined_on, examiner_id,"
            " clearance_tenths, clearance_limit_tenths, lubricant,"
            " result, next_due_on, cost_cents, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                next_code(store, "wheelset_bearing_exams", "WSB"),
                row["id"],
                bearing_kind,
                side,
                on.isoformat(),
                examiner["id"],
                clearance_tenths,
                clearance_limit_tenths,
                lubricant.strip(),
                result,
                next_due_on.isoformat() if next_due_on else None,
                cost_cents,
                notes.strip(),
                now_iso(),
            ),
        )
        exam = get_bearing_exam(store, exam_id)
        raised: list[str] = []
        cleared: list[str] = []
        reason = (
            f"{side} {bearing_kind} bearing clearance"
            f" {format_tenths(clearance_tenths)} against limit"
            f" {format_tenths(clearance_limit_tenths)}"
        )
        if result == "pass":
            cleared = _clear_restrictions(
                store,
                wheelset_id=int(row["id"]),
                source_kind="bearing_exam",
                cleared_on=on,
                cleared_by_id=int(examiner["id"]),
                clearance=f"bearing exam {exam['code']} passed",
            )
        else:
            kind, speed = {
                "adjust": ("speed_limit", RESTRICTED_MAX_SPEED_KMH),
                "replace": ("withdrawn", None),
                "fail": ("quarantine", None),
            }[result]
            restriction = _raise_restriction(
                store,
                wheelset_id=int(row["id"]),
                kind=kind,
                source_kind="bearing_exam",
                source_code=str(exam["code"]),
                reason=reason,
                raised_on=on,
                raised_by_id=int(examiner["id"]),
                max_speed_kmh=speed,
            )
            raised.append(str(restriction["code"]))
        _post_cost(
            store,
            wheelset_id=int(row["id"]),
            kind="bearing_exam",
            incurred_on=on,
            amount_cents=cost_cents,
            source_code=str(exam["code"]),
            description=f"bearing exam {exam['code']}",
            recorded_by_id=int(examiner["id"]),
        )
        _refresh_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "wheelset.bearing_exam",
            int(row["id"]),
            {"exam": exam["code"], "result": result, "examiner": examiner["code"]},
        )
        view = _bearing_view(store, exam)
        view["wheelset_status"] = get_wheelset(store, row["id"])["status"]
        view["restrictions_raised"] = raised
        view["restrictions_cleared"] = cleared
        return view


def list_bearing_exams(
    store: Store,
    *,
    wheelset_ref: Ref | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    if result is not None:
        require_choice(result, BEARING_RESULTS, "bearing exam result")
    sql = "SELECT * FROM wheelset_bearing_exams WHERE 1 = 1"
    params: list[Any] = []
    if wheelset_ref is not None:
        sql += " AND wheelset_id = ?"
        params.append(get_wheelset(store, wheelset_ref)["id"])
    if result is not None:
        sql += " AND result = ?"
        params.append(result)
    sql += " ORDER BY examined_on, id"
    return [_bearing_view(store, r) for r in store.all(sql, tuple(params))]


def show_bearing_exam(store: Store, ref: Ref) -> dict[str, Any]:
    return _bearing_view(store, get_bearing_exam(store, ref))


# Manual restrictions and their clearance.


def restrict_wheelset(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    kind: str,
    reason: str,
    by_ref: Ref,
    max_speed_kmh: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Raise a manual restriction (hot axlebox, flat, loose tyre)."""
    actor = require_actor(actor)
    require_choice(kind, RESTRICTION_KINDS, "restriction kind")
    reason = require_text(reason, what="restriction reason", max_len=300)
    if kind == "speed_limit":
        if max_speed_kmh is None:
            raise ValidationError("a speed_limit restriction needs max_speed_kmh")
        require_int_range(max_speed_kmh, what="max_speed_kmh", low=5, high=160)
    elif max_speed_kmh is not None:
        raise ValidationError("only a speed_limit restriction carries a speed")
    on = _today(on)
    with store.write():
        row = get_wheelset(store, ref)
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        if row["status"] in ("condemned", "scrapped"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        restriction = _raise_restriction(
            store,
            wheelset_id=int(row["id"]),
            kind=kind,
            source_kind="manual",
            source_code="",
            reason=reason,
            raised_on=on,
            raised_by_id=int(by["id"]),
            max_speed_kmh=max_speed_kmh,
        )
        _refresh_status(store, int(row["id"]))
        _audit(
            store,
            actor,
            "wheelset.restrict",
            int(row["id"]),
            {"restriction": restriction["code"], "kind": kind, "by": by["code"]},
        )
        view = _restriction_view(store, restriction)
        view["wheelset_status"] = get_wheelset(store, row["id"])["status"]
        return view


def clear_restriction(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    clearance: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Clear a manual restriction by name.

    Measurement, axle-test and bearing restrictions are not
    clearable here: they clear only when the answering work is
    recorded, which is the whole point of sourcing them.
    """
    actor = require_actor(actor)
    clearance = require_text(clearance, what="clearance", max_len=300)
    on = _today(on)
    with store.write():
        restriction = get_restriction(store, ref)
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        if restriction["status"] != "open":
            raise TransitionError(
                f"restriction {restriction['code']} is already cleared"
            )
        if restriction["source_kind"] != "manual":
            raise ConflictError(
                f"restriction {restriction['code']} came from a"
                f" {restriction['source_kind']}; record the answering"
                " work to clear it, not a manual clearance"
            )
        if on.isoformat() < str(restriction["raised_on"]):
            raise ValidationError("clearance date is before the restriction")
        store.execute(
            "UPDATE wheelset_restrictions SET status = 'cleared',"
            " cleared_on = ?, cleared_by_id = ?, clearance = ?"
            " WHERE id = ?",
            (on.isoformat(), by["id"], clearance, restriction["id"]),
        )
        row = _refresh_status(store, int(restriction["wheelset_id"]))
        _audit(
            store,
            actor,
            "wheelset.restriction.clear",
            int(row["id"]),
            {"restriction": restriction["code"], "by": by["code"]},
        )
        view = _restriction_view(store, get_restriction(store, restriction["id"]))
        view["wheelset_status"] = row["status"]
        return view


def list_restrictions(
    store: Store,
    *,
    wheelset_ref: Ref | None = None,
    open_only: bool = False,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    if kind is not None:
        require_choice(kind, RESTRICTION_KINDS, "restriction kind")
    sql = "SELECT * FROM wheelset_restrictions WHERE 1 = 1"
    params: list[Any] = []
    if wheelset_ref is not None:
        sql += " AND wheelset_id = ?"
        params.append(get_wheelset(store, wheelset_ref)["id"])
    if open_only:
        sql += " AND status = 'open'"
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY raised_on, id"
    return [_restriction_view(store, r) for r in store.all(sql, tuple(params))]


# Swaps, mileage, costs.


def _swap_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    host = (
        get_locomotive(store, int(row["locomotive_id"]))
        if row["host_kind"] == "locomotive"
        else get_vehicle(store, int(row["vehicle_id"]))
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "host_kind": row["host_kind"],
        "host_number": host["number"],
        "position": row["position"],
        "out_wheelset": get_wheelset(store, int(row["out_wheelset_id"]))["code"],
        "in_wheelset": get_wheelset(store, int(row["in_wheelset_id"]))["code"],
        "out_assignment": get_assignment(store, int(row["out_assignment_id"]))["code"],
        "in_assignment": get_assignment(store, int(row["in_assignment_id"]))["code"],
        "swapped_on": row["swapped_on"],
        "swapped_by": person_code(store, row["swapped_by_id"]),
        "reason": row["reason"],
        "mileage_m": row["mileage_m"],
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
        "notes": row["notes"],
    }


def swap_wheelset(
    store: Store,
    actor: str | None,
    out_ref: Ref,
    in_ref: Ref,
    *,
    by_ref: Ref,
    reason: str,
    mileage_m: int | None = None,
    cost_cents: int = 0,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Swap the fitted set at a position for a spare set, atomically.

    The incoming set must pass every fitting check for that host;
    if it cannot, the outgoing set stays fitted -- a failed swap
    never leaves a vehicle standing on jacks in the book.
    """
    actor = require_actor(actor)
    reason = require_text(reason, what="swap reason", max_len=300)
    _money(cost_cents)
    on = _today(on)
    with store.write():
        out_row = get_wheelset(store, out_ref)
        in_row = get_wheelset(store, in_ref)
        if out_row["id"] == in_row["id"]:
            raise ValidationError("a wheelset cannot be swapped with itself")
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        assignment = _open_assignment(store, int(out_row["id"]))
        if assignment is None:
            raise ConflictError(f"{out_row['code']} is not fitted; nothing to swap out")
        host_kind = str(assignment["host_kind"])
        host = _resolve_host(
            store,
            host_kind,
            int(assignment["locomotive_id"] or assignment["vehicle_id"]),
        )
        _check_kind_for_host(in_row, host_kind, host)
        problems = _fit_problems(store, in_row, on)
        if problems:
            raise FitnessError(
                f"{in_row['code']} cannot be swapped in: " + "; ".join(problems)
            )
        if on.isoformat() < str(assignment["fitted_on"]):
            raise ValidationError("swap date is before the fitting date")
        odometer = int(out_row["mileage_m"]) if mileage_m is None else mileage_m
        require_int_range(odometer, what="mileage_m", low=0, high=1_000_000_000)
        if odometer < int(out_row["mileage_m"]):
            raise ValidationError("mileage runs backwards for the outgoing set")
        store.execute(
            "UPDATE wheelset_assignments SET removed_on = ?,"
            " removed_by_id = ?, removed_mileage_m = ?,"
            " removal_reason = ? WHERE id = ?",
            (on.isoformat(), by["id"], odometer, f"swap: {reason}", assignment["id"]),
        )
        store.execute(
            "UPDATE wheelset_units SET mileage_m = ? WHERE id = ?",
            (odometer, out_row["id"]),
        )
        _refresh_status(store, int(out_row["id"]))
        in_assignment = _create_assignment(
            store,
            row=in_row,
            host_kind=host_kind,
            host=host,
            position=str(assignment["position"]),
            fitted_on=on,
            fitted_by_id=int(by["id"]),
            notes=notes,
        )
        _refresh_status(store, int(in_row["id"]))
        swap_id = store.execute(
            "INSERT INTO wheelset_swaps (code, host_kind, locomotive_id,"
            " vehicle_id, position, out_wheelset_id, in_wheelset_id,"
            " out_assignment_id, in_assignment_id, swapped_on,"
            " swapped_by_id, reason, mileage_m, cost_cents, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?)",
            (
                next_code(store, "wheelset_swaps", "WSW"),
                host_kind,
                host["id"] if host_kind == "locomotive" else None,
                host["id"] if host_kind == "vehicle" else None,
                assignment["position"],
                out_row["id"],
                in_row["id"],
                assignment["id"],
                in_assignment["id"],
                on.isoformat(),
                by["id"],
                reason,
                odometer,
                cost_cents,
                notes.strip(),
                now_iso(),
            ),
        )
        swap = get_swap(store, swap_id)
        _post_cost(
            store,
            wheelset_id=int(in_row["id"]),
            kind="swap",
            incurred_on=on,
            amount_cents=cost_cents,
            source_code=str(swap["code"]),
            description=f"swap {swap['code']} at {assignment['position']}",
            recorded_by_id=int(by["id"]),
        )
        _audit(
            store,
            actor,
            "wheelset.swap",
            int(in_row["id"]),
            {
                "swap": swap["code"],
                "out": out_row["code"],
                "host": host["number"],
                "position": assignment["position"],
                "by": by["code"],
            },
        )
        view = _swap_view(store, swap)
        view["out_status"] = get_wheelset(store, out_row["id"])["status"]
        view["in_status"] = get_wheelset(store, in_row["id"])["status"]
        return view


def list_swaps(
    store: Store, *, wheelset_ref: Ref | None = None
) -> list[dict[str, Any]]:
    rows = store.all("SELECT * FROM wheelset_swaps ORDER BY swapped_on, id")
    if wheelset_ref is not None:
        wheelset_id = int(get_wheelset(store, wheelset_ref)["id"])
        rows = [
            r
            for r in rows
            if wheelset_id in (int(r["out_wheelset_id"]), int(r["in_wheelset_id"]))
        ]
    return [_swap_view(store, r) for r in rows]


def record_mileage(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    delta_m: int,
    by_ref: Ref,
    source: str = "",
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Add run mileage to a fitted wheelset's odometer."""
    actor = require_actor(actor)
    require_int_range(delta_m, what="delta_m", low=1, high=10_000_000)
    on = _today(on)
    with store.write():
        row = get_wheelset(store, ref)
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        assignment = _open_assignment(store, int(row["id"]))
        if assignment is None:
            raise ConflictError(
                f"{row['code']} is not fitted; spare sets do not accrue mileage"
            )
        odometer = int(row["mileage_m"]) + delta_m
        entry_id = store.execute(
            "INSERT INTO wheelset_mileage_entries (code, wheelset_id,"
            " assignment_id, recorded_on, recorded_by_id, delta_m,"
            " odometer_m, source, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                next_code(store, "wheelset_mileage_entries", "WSKM"),
                row["id"],
                assignment["id"],
                on.isoformat(),
                by["id"],
                delta_m,
                odometer,
                source.strip(),
                notes.strip(),
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE wheelset_units SET mileage_m = ? WHERE id = ?",
            (odometer, row["id"]),
        )
        _audit(
            store,
            actor,
            "wheelset.mileage",
            int(row["id"]),
            {"delta_m": delta_m, "odometer_m": odometer, "by": by["code"]},
        )
        entry = store.one(
            "SELECT * FROM wheelset_mileage_entries WHERE id = ?", (entry_id,)
        )
        assert entry is not None  # noqa: S101 - just inserted
        return {
            "code": entry["code"],
            "wheelset": row["code"],
            "assignment": assignment["code"],
            "recorded_on": entry["recorded_on"],
            "recorded_by": by["code"],
            "delta_m": delta_m,
            "odometer_m": odometer,
            "source": entry["source"],
        }


def add_cost(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    kind: str,
    amount_cents: int,
    by_ref: Ref,
    description: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Post a manual cost (transport, new tyre, other) in cents."""
    actor = require_actor(actor)
    require_choice(kind, COST_KINDS, "cost kind")
    if kind in ("turning", "axle_test", "bearing_exam", "swap"):
        raise ValidationError(
            f"{kind} costs post from their own job records, not manually"
        )
    if kind == "scrap_proceeds":
        raise ValidationError("scrap proceeds post from the disposal record")
    _money(amount_cents, "amount_cents")
    if amount_cents == 0:
        raise ValidationError("a cost entry must be for a positive amount")
    on = _today(on)
    with store.write():
        row = get_wheelset(store, ref)
        by = get_person(store, by_ref)
        _require_fitter(store, by, on)
        cost_id = store.execute(
            "INSERT INTO wheelset_costs (code, wheelset_id, kind,"
            " incurred_on, amount_cents, description, recorded_by_id,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                next_code(store, "wheelset_costs", "WSCOST"),
                row["id"],
                kind,
                on.isoformat(),
                amount_cents,
                description.strip(),
                by["id"],
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "wheelset.cost",
            int(row["id"]),
            {"kind": kind, "amount_cents": amount_cents, "by": by["code"]},
        )
        cost = store.one("SELECT * FROM wheelset_costs WHERE id = ?", (cost_id,))
        assert cost is not None  # noqa: S101 - just inserted
        return {
            "code": cost["code"],
            "wheelset": row["code"],
            "kind": kind,
            "incurred_on": cost["incurred_on"],
            "amount_cents": amount_cents,
            "amount": format_money(amount_cents),
            "description": cost["description"],
            "recorded_by": by["code"],
            "totals": _cost_totals(store, int(row["id"])),
        }


def list_costs(
    store: Store, ref: Ref, *, kind: str | None = None
) -> list[dict[str, Any]]:
    row = get_wheelset(store, ref)
    if kind is not None:
        require_choice(kind, COST_KINDS, "cost kind")
    rows = child_rows(
        store, "wheelset_costs", "wheelset_id", int(row["id"]), "incurred_on, id"
    )
    if kind is not None:
        rows = [r for r in rows if r["kind"] == kind]
    return [
        {
            "code": r["code"],
            "wheelset": row["code"],
            "kind": r["kind"],
            "incurred_on": r["incurred_on"],
            "amount_cents": r["amount_cents"],
            "amount": format_money(int(r["amount_cents"])),
            "source_code": r["source_code"],
            "description": r["description"],
            "recorded_by": person_code(store, r["recorded_by_id"]),
        }
        for r in rows
    ]


# Condemning and disposal, under witness.


def _condemnation_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        **_pick(
            row,
            "id",
            "code",
            "condemned_on",
            "reason",
            "status",
            "disposal_method",
            "disposed_on",
            "certificate_ref",
            "proceeds_cents",
            "notes",
        ),
        "wheelset": get_wheelset(store, int(row["wheelset_id"]))["code"],
        "authorised_by": person_code(store, row["authorised_by_id"]),
        "witness": person_code(store, row["witness_id"]),
        "disposed_by": person_code(store, row["disposed_by_id"]),
        "disposal_witness": person_code(store, row["disposal_witness_id"]),
        "proceeds": format_money(int(row["proceeds_cents"])),
    }


def condemn_wheelset(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    authorised_by_ref: Ref,
    witness_ref: Ref,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Condemn a wheelset: station master plus a different witness.

    A set already condemned by a below-minimum measurement still
    needs this record -- the measurement says the metal is gone,
    the condemnation is the authorised decision.  A fitted set
    must be removed first.
    """
    actor = require_actor(actor)
    reason = require_text(reason, what="condemning reason", max_len=300)
    on = _today(on)
    with store.write():
        row = get_wheelset(store, ref)
        authoriser = get_person(store, authorised_by_ref)
        witness = get_person(store, witness_ref)
        _require_station_master(store, authoriser, on)
        _require_active(witness, "witnessing a condemnation")
        if authoriser["id"] == witness["id"]:
            raise ConflictError(
                "the witness must be a different person from the authoriser"
            )
        if row["status"] == "scrapped":
            raise ConflictError(f"{row['code']} is already scrapped")
        if _open_assignment(store, int(row["id"])) is not None:
            raise ConflictError(
                f"{row['code']} is fitted under a vehicle; remove it"
                " before condemning"
            )
        existing = store.one(
            "SELECT code FROM wheelset_condemnations"
            " WHERE wheelset_id = ? AND status = 'condemned'",
            (row["id"],),
        )
        if existing is not None:
            raise ConflictError(
                f"{row['code']} already has condemnation {existing['code']} open"
            )
        condemnation_id = store.execute(
            "INSERT INTO wheelset_condemnations (code, wheelset_id,"
            " condemned_on, reason, authorised_by_id, witness_id, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                next_code(store, "wheelset_condemnations", "WSC"),
                row["id"],
                on.isoformat(),
                reason,
                authoriser["id"],
                witness["id"],
                notes.strip(),
                now_iso(),
            ),
        )
        _set_status(store, int(row["id"]), "condemned")
        _audit(
            store,
            actor,
            "wheelset.condemn",
            int(row["id"]),
            {
                "reason": reason,
                "authorised_by": authoriser["code"],
                "witness": witness["code"],
            },
        )
        return _condemnation_view(store, get_condemnation(store, condemnation_id))


def dispose_wheelset(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    method: str,
    disposed_by_ref: Ref,
    witness_ref: Ref,
    certificate_ref: str,
    proceeds_cents: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    """Dispose of a condemned wheelset under witness, with proceeds."""
    actor = require_actor(actor)
    require_choice(method, DISPOSAL_METHODS, "disposal method")
    certificate_ref = require_text(
        certificate_ref, what="certificate reference", max_len=80
    )
    _money(proceeds_cents, "proceeds_cents")
    on = _today(on)
    with store.write():
        condemnation = get_condemnation(store, ref)
        if condemnation["status"] != "condemned":
            raise TransitionError(
                f"condemnation {condemnation['code']} is already disposed"
            )
        disposed_by = get_person(store, disposed_by_ref)
        witness = get_person(store, witness_ref)
        _require_fitter(store, disposed_by, on)
        _require_active(witness, "witnessing a disposal")
        if disposed_by["id"] == witness["id"]:
            raise ConflictError("the disposal witness must differ from the disposer")
        if on.isoformat() < str(condemnation["condemned_on"]):
            raise ValidationError("disposal date is before the condemnation")
        store.execute(
            "UPDATE wheelset_condemnations SET status = 'disposed',"
            " disposal_method = ?, disposed_on = ?, disposed_by_id = ?,"
            " disposal_witness_id = ?, certificate_ref = ?,"
            " proceeds_cents = ? WHERE id = ?",
            (
                method,
                on.isoformat(),
                disposed_by["id"],
                witness["id"],
                certificate_ref,
                proceeds_cents,
                condemnation["id"],
            ),
        )
        wheelset_id = int(condemnation["wheelset_id"])
        _set_status(store, wheelset_id, "scrapped")
        if proceeds_cents:
            _post_cost(
                store,
                wheelset_id=wheelset_id,
                kind="scrap_proceeds",
                incurred_on=on,
                amount_cents=-proceeds_cents,
                source_code=str(condemnation["code"]),
                description=f"disposal {method} {certificate_ref}",
                recorded_by_id=int(disposed_by["id"]),
            )
        _audit(
            store,
            actor,
            "wheelset.dispose",
            wheelset_id,
            {
                "condemnation": condemnation["code"],
                "method": method,
                "proceeds_cents": proceeds_cents,
                "by": disposed_by["code"],
                "witness": witness["code"],
            },
        )
        return _condemnation_view(
            store, get_condemnation(store, int(condemnation["id"]))
        )


def list_condemnations(
    store: Store, *, status: str | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in ("condemned", "disposed"):
        raise ValidationError(f"unknown condemnation status: {status!r}")
    sql = "SELECT * FROM wheelset_condemnations WHERE 1 = 1"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " AND status = ?"
        params = (status,)
    sql += " ORDER BY condemned_on, id"
    return [_condemnation_view(store, r) for r in store.all(sql, params)]


# History, due lists, fleet at risk and the whole book.


def history(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    """One wheelset's whole life, merged into a dated timeline."""
    row = get_wheelset(store, ref)
    events: list[dict[str, Any]] = []

    def add(on_text: Any, kind: str, code: str, summary: str) -> None:
        events.append(
            {"on": str(on_text), "kind": kind, "code": code, "summary": summary}
        )

    add(
        row["acquired_on"],
        "registered",
        str(row["code"]),
        f"{row['kind']} wheelset {row['serial']} registered",
    )
    for a in list_assignments(store, wheelset_ref=ref):
        add(
            a["fitted_on"],
            "fitted",
            str(a["code"]),
            f"fitted to {a['host_number']} position {a['position']}",
        )
        if a["removed_on"]:
            add(
                a["removed_on"],
                "removed",
                str(a["code"]),
                f"removed from {a['host_number']}: {a['removal_reason']}"
                f" after {a['run_m']}m",
            )
    for m in list_measurements(store, ref):
        add(
            m["measured_on"],
            "measurement",
            str(m["code"]),
            f"profile verdict {m['verdict']}"
            + (f" ({'; '.join(m['breaches'])})" if m["breaches"] else ""),
        )
    for t in list_turnings(store, wheelset_ref=ref):
        add(
            t["planned_on"],
            "turning_planned",
            str(t["code"]),
            f"turning planned on {t['lathe']}: {t['reason']}",
        )
        if t["completed_on"]:
            add(
                t["completed_on"],
                "turning_completed",
                str(t["code"]),
                f"turned, {t['metal_removed']} of diameter removed",
            )
    for t in list_axle_tests(store, wheelset_ref=ref):
        add(
            t["tested_on"],
            "axle_test",
            str(t["code"]),
            f"{t['method']} axle test {t['result']}",
        )
    for e in list_bearing_exams(store, wheelset_ref=ref):
        add(
            e["examined_on"],
            "bearing_exam",
            str(e["code"]),
            f"{e['side']} {e['bearing_kind']} bearing exam {e['result']}",
        )
    for r in list_restrictions(store, wheelset_ref=ref):
        add(
            r["raised_on"],
            "restriction",
            str(r["code"]),
            f"{r['kind']} restriction: {r['reason']}",
        )
        if r["cleared_on"]:
            add(
                r["cleared_on"],
                "restriction_cleared",
                str(r["code"]),
                f"cleared: {r['clearance']}",
            )
    for s in list_swaps(store, wheelset_ref=ref):
        direction = "in" if s["in_wheelset"] == row["code"] else "out"
        add(
            s["swapped_on"],
            "swap",
            str(s["code"]),
            f"swapped {direction} at {s['host_number']} {s['position']}:"
            f" {s['reason']}",
        )
    for c in list_condemnations(store):
        if c["wheelset"] == row["code"]:
            add(c["condemned_on"], "condemned", str(c["code"]), str(c["reason"]))
            if c["disposed_on"]:
                add(
                    c["disposed_on"],
                    "disposed",
                    str(c["code"]),
                    f"disposed by {c['disposal_method']}" f" ({c['certificate_ref']})",
                )
    events.sort(key=lambda e: (e["on"], e["kind"], e["code"]))
    return {
        "wheelset": _wheelset_view(store, row, _today(on)),
        "events": events,
        "count": len(events),
    }


def due_list(
    store: Store, *, within_days: int = 90, on: date | None = None
) -> dict[str, Any]:
    """Measurements, axle tests and bearing exams falling due."""
    require_int_range(within_days, what="within_days", low=0, high=3650)
    on = _today(on)
    horizon = (on + timedelta(days=within_days)).isoformat()
    items: list[dict[str, Any]] = []
    for row in store.all(
        "SELECT * FROM wheelset_units"
        " WHERE status NOT IN ('condemned', 'scrapped') ORDER BY code"
    ):
        checks = (
            ("measurement", _measurement_due(store, row)),
            (
                "axle_test",
                (_latest_axle_test(store, int(row["id"])) or {}).get("next_due_on"),
            ),
            (
                "bearing_exam",
                (_latest_bearing_exam(store, int(row["id"])) or {}).get("next_due_on"),
            ),
        )
        for what, due in checks:
            if due is None:
                items.append(
                    {
                        "wheelset": row["code"],
                        "kind": row["kind"],
                        "status": row["status"],
                        "what": what,
                        "due_on": None,
                        "days_left": None,
                        "overdue": True,
                        "detail": f"no {what.replace('_', ' ')} recorded",
                    }
                )
            elif str(due) <= horizon:
                days_left = (parse_stored_date(due) - on).days
                items.append(
                    {
                        "wheelset": row["code"],
                        "kind": row["kind"],
                        "status": row["status"],
                        "what": what,
                        "due_on": due,
                        "days_left": days_left,
                        "overdue": days_left < 0,
                        "detail": f"{what.replace('_', ' ')} due {due}",
                    }
                )
    items.sort(
        key=lambda i: (
            i["days_left"] is not None,
            i["days_left"] or 0,
            i["wheelset"],
            i["what"],
        )
    )
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "due": items,
        "count": len(items),
    }


def at_risk(
    store: Store,
    *,
    within_days: int = NEAR_LIMIT_DAYS,
    on: date | None = None,
) -> dict[str, Any]:
    """Fleet at risk: near a limit, restricted, or forecast to hit one."""
    require_int_range(within_days, what="within_days", low=0, high=3650)
    on = _today(on)
    horizon = (on + timedelta(days=within_days)).isoformat()
    items: list[dict[str, Any]] = []
    for view in list_wheelsets(store, on=on):
        if view["status"] in ("condemned", "scrapped"):
            continue
        reasons: list[str] = []
        if view["status"] in ("restricted", "quarantined"):
            reasons.append(f"status is {view['status']}")
        if view["diameter_margin_tenths"] <= MONITOR_DIAMETER_MARGIN_TENTHS:
            reasons.append(
                f"diameter margin {format_tenths(view['diameter_margin_tenths'])}"
            )
        margin = view["flange_margin_tenths"]
        if margin is not None and margin <= MONITOR_FLANGE_MARGIN_TENTHS:
            reasons.append(f"flange margin {format_tenths(int(margin))}")
        fc = forecast(store, str(view["code"]), on=on)
        for label, when in (
            ("flange limit", fc["forecast_flange_limit_on"]),
            ("diameter limit", fc["forecast_diameter_limit_on"]),
        ):
            if when is not None and str(when) <= horizon:
                reasons.append(f"forecast {label} on {when}")
        if not view["fit"] and view["fitted_to"] is not None:
            reasons.append("fitted but unfit: " + "; ".join(view["unfit_reasons"]))
        if reasons:
            items.append(
                {
                    "wheelset": view["code"],
                    "serial": view["serial"],
                    "kind": view["kind"],
                    "status": view["status"],
                    "fitted_to": view["fitted_to"],
                    "reasons": reasons,
                    "limiting_factor": fc["limiting_factor"],
                    "mileage_to_limit_m": fc["mileage_to_limit_m"],
                }
            )
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "at_risk": items,
        "count": len(items),
    }


def spare_cover(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Fit spare sets per kind against the fitted fleet they cover."""
    on = _today(on)
    cover: dict[str, dict[str, Any]] = {
        kind: {
            "kind": kind,
            "fitted": 0,
            "spare_fit": 0,
            "spare_unfit": 0,
            "restricted": 0,
            "quarantined": 0,
            "workshop": 0,
            "condemned": 0,
            "cover_ratio_percent": None,
        }
        for kind in WHEELSET_KINDS
    }
    for view in list_wheelsets(store, on=on):
        bucket = cover[str(view["kind"])]
        if view["fitted_to"] is not None and view["status"] == "fitted":
            bucket["fitted"] += 1
        elif view["status"] == "spare":
            bucket["spare_fit" if view["fit"] else "spare_unfit"] += 1
        elif view["status"] in bucket:
            bucket[view["status"]] += 1
    for bucket in cover.values():
        if bucket["fitted"]:
            bucket["cover_ratio_percent"] = (
                bucket["spare_fit"] * 100 // bucket["fitted"]
            )
    kinds = [cover[kind] for kind in WHEELSET_KINDS]
    return {
        "on": on.isoformat(),
        "kinds": kinds,
        "kinds_without_spare": [
            k["kind"] for k in kinds if k["fitted"] and not k["spare_fit"]
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """The whole wheelset book in one answer."""
    on = _today(on)
    views = list_wheelsets(store, on=on)
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for view in views:
        by_status[str(view["status"])] = by_status.get(str(view["status"]), 0) + 1
        by_kind[str(view["kind"])] = by_kind.get(str(view["kind"]), 0) + 1
    cost_rows = store.all(
        "SELECT kind, COALESCE(SUM(amount_cents), 0) AS total"
        " FROM wheelset_costs GROUP BY kind ORDER BY kind"
    )
    costs = {str(r["kind"]): int(r["total"]) for r in cost_rows}
    return {
        "on": on.isoformat(),
        "wheelsets": len(views),
        "by_status": by_status,
        "by_kind": by_kind,
        "fitted": sum(1 for v in views if v["fitted_to"] is not None),
        "fitted_unfit": [
            v["code"] for v in views if v["fitted_to"] is not None and not v["fit"]
        ],
        "spare_fit": [v["code"] for v in views if v["status"] == "spare" and v["fit"]],
        "open_restrictions": len(list_restrictions(store, open_only=True)),
        "open_turnings": len(
            [
                t
                for t in list_turnings(store)
                if t["status"] in ("planned", "in_progress")
            ]
        ),
        "condemned_awaiting_disposal": [
            c["wheelset"] for c in list_condemnations(store, status="condemned")
        ],
        "due": due_list(store, within_days=90, on=on)["due"],
        "at_risk": at_risk(store, on=on)["at_risk"],
        "spare_cover": spare_cover(store, on=on),
        "costs_by_kind_cents": costs,
        "total_cost_cents": sum(costs.values()),
        "total_cost": format_money(sum(costs.values())),
        "total_mileage_m": sum(int(v["mileage_m"]) for v in views),
    }
