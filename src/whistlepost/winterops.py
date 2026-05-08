"""Winter operations: snow, ice and keeping the line open.

A heritage line in winter is a contest with three things at
once: snow deep enough to bury the rail head and drift across
cuttings, ice on points, rail heads, water columns and tunnel
mouths, and a volunteer roster that has to be called out
before either arrives.  This module is the book for that
contest.  A season readiness plan carries the checklist --
snowploughs examined, points heaters tested, de-icer stocked
above its minimum, water columns lagged, standby crew named,
icicles inspected -- and the thresholds everything else
obeys: the depth that suspends a section, the lower depth it
may reopen at, and the forecast that triggers standby.  A
plan is not ``ready`` while a checklist item is pending, a
heater fault is open, a water point is frozen, no plough is
serviceable in date, or a de-icer store sits below minimum:
readiness is derived from those facts, never asserted.

Salt and de-icer are a ledger, like every other store on the
line.  Receipts, issues, returns, spoilage, transfers and
stocktake adjustments are rows in ``winter_deicer_movements``
with one signed delta; the balance of a store is ``SUM()``
over that ledger at read time, so no counter can drift and
an issue larger than the shelf is refused inside the same
``BEGIN IMMEDIATE`` transaction that re-read the balance.

The operating rules are cross-entity on purpose.  A forecast
triggers standby only when its snowfall or its temperature
and ice risk cross the plan thresholds, standby crew hold
the competency for the role they are rostered in and cannot
be in two places at once, and a roster cannot be stood down
while its forecast trigger is still live.  A clearance run
needs a serviceable plough whose blade exam is in date, a
fit locomotive where one hauls it, and a competent driver;
it records the depth before and after and the passes made,
and draws any de-icer it spreads from the ledger in the
same transaction that completes it.  A section suspended
for snow reopens only on a fresh measured depth at or below
the reopening threshold, after a completed clearance run
over that section since the suspension, with no open
high-risk icicle inspection and no unworked points-heater
fault at either end.  Costs are integer cents throughout,
depths integer millimetres, temperatures integer tenths of
a degree, moments naive local time to the minute.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any

from .crew import (
    get_person,
    require_active_person,
    require_any_competency,
    require_competency,
)
from .errors import (
    ConflictError,
    FitnessError,
    TransitionError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_section, get_station
from .lookups import CodeBook, person_code
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle, locomotive_fitness
from .store import Store, get_record, next_code, now_iso, parse_stored_date
from .values import (
    format_money,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)
from .values import now_minute as _now
from .values import parse_moment as _moment
from .weather import get_observation

_require_any_competency = partial(
    require_any_competency,
    work="winter work",
    refusal="winter work goes only to competent hands",
)

Ref = str | int

PLAN_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("ready", "cancelled"),
    "ready": ("active", "draft", "cancelled"),
    "active": ("closed",),
    "closed": (),
    "cancelled": (),
}
PLAN_ITEM_KINDS = (
    "snowplough",
    "points_heater",
    "deicer_stock",
    "water_column",
    "crew_standby",
    "icicle_inspection",
    "salt_bin",
    "shovels",
    "other",
)
PLAN_ITEM_STATUSES = ("pending", "done", "waived", "failed")
PLOUGH_KINDS = ("loco_mounted", "wagon", "rotary", "hand")
PLOUGH_STATUSES: dict[str, tuple[str, ...]] = {
    "serviceable": ("maintenance", "defective", "withdrawn"),
    "maintenance": ("serviceable", "defective", "withdrawn"),
    "defective": ("maintenance", "withdrawn"),
    "withdrawn": ("maintenance",),
}
HEATER_KINDS = ("electric", "gas")
HEATER_STATUSES = ("working", "faulty", "isolated", "decommissioned")
HEATER_FAULT_KINDS = (
    "no_heat",
    "intermittent",
    "damaged",
    "power_loss",
    "gas_supply",
    "other",
)
SEVERITIES = ("minor", "major", "serious")
WATER_KINDS = ("water_column", "pipe", "tank", "trough")
THAW_METHODS = ("steam_lance", "hot_water", "lagging_repair", "drain_down", "other")
MATERIALS = ("rock_salt", "deicer_fluid", "grit", "sand")
ICE_RISKS = ("low", "moderate", "high", "severe")
STANDBY_ROLES = (
    "driver",
    "fireman",
    "guard",
    "signalman",
    "shunter",
    "station_master",
    "fitter",
)
READING_METHODS = ("probe", "observation", "plough_report")
RUN_RESULTS = ("cleared", "partial", "failed")
ICE_LOCATION_KINDS = ("cutting", "tunnel", "bridge", "platform", "points")
ICE_ACTIONS = ("none", "knocked_down", "monitor", "close_section")
SUSPENSION_REASONS = (
    "snow_depth",
    "drifting",
    "ice",
    "frozen_points",
    "icicles",
    "other",
)
# Who may do what.  Competency is checked for the role named,
# on the date of the act, through crew.require_competency.
COORDINATOR_ROLES = ("station_master",)
PLOUGH_EXAMINER_ROLES = ("fitter",)
HEATER_TESTER_ROLES = ("signalling_technician", "signalman")
HEATER_REPAIR_ROLES = ("signalling_technician", "fitter")
KEEPER_ROLES = ("station_master", "signalman")
FORECAST_ROLES = ("signalman", "station_master")
ICE_INSPECTOR_ROLES = ("structures_examiner", "signalman")
DECIDER_ROLES = ("station_master",)
# The book's standing thresholds when a plan does not set its
# own.  A passenger train can push through shallow snow; at
# 200mm the rail head, check rails and point blades vanish.
DEFAULT_SUSPEND_DEPTH_MM = 200
DEFAULT_REOPEN_DEPTH_MM = 100
DEFAULT_TRIGGER_TEMP_C_X10 = -20  # -2.0C with ice risk
DEFAULT_TRIGGER_SNOW_MM = 50
# A reading older than this cannot reopen a section: snow
# that was measured yesterday says nothing about tonight.
REOPEN_READING_MAX_AGE_HOURS = 12
# Standby is called in blocks; nobody is rostered for a
# longer single stretch than this without a relief.
MAX_STANDBY_HOURS = 16
# Blade wear beyond this fails an exam whatever the examiner
# hoped: the edge no longer clears the rail head.
MAX_BLADE_WEAR_MM = 40
# Icicles at or beyond this length are high risk by size
# alone, whatever the inspector first wrote.
HIGH_ICICLE_MM = 500
EXAM_WARN_DAYS = 30


def parse_moment(text: str) -> datetime:
    """Parse 'YYYY-MM-DDTHH:MM' (a space separator is also accepted)."""
    cleaned = text.strip().replace(" ", "T") if isinstance(text, str) else ""
    if "T" not in cleaned:
        raise ValidationError(f"invalid moment (want YYYY-MM-DDTHH:MM): {text!r}")
    try:
        moment = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValidationError(
            f"invalid moment (want YYYY-MM-DDTHH:MM): {text!r}"
        ) from exc
    if moment.tzinfo is not None or moment.second or moment.microsecond:
        raise ValidationError(
            f"moment must be naive local time to the minute: {text!r}"
        )
    return moment


def format_moment(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


def format_temp(temp_c_x10: int | None) -> str | None:
    if temp_c_x10 is None:
        return None
    sign = "-" if temp_c_x10 < 0 else ""
    whole, part = divmod(abs(temp_c_x10), 10)
    return f"{sign}{whole}.{part}C"


def get_plan(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_plans", ref, "winter plan")


def get_plan_item(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_plan_items", ref, "plan item")


def get_plough(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_ploughs", ref, "snowplough")


def get_heater(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_heaters", ref, "points heater")


def get_heater_fault(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_heater_faults", ref, "heater fault")


def get_water_point(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_water_points", ref, "water point")


def get_freeze(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_freeze_events", ref, "freeze event")


def get_deicer_store(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_deicer_stores", ref, "de-icer store")


def get_forecast(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_forecasts", ref, "forecast")


def get_standby(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_standby", ref, "standby roster")


def get_snow_reading(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_snow_readings", ref, "snow reading")


def get_clearance_run(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_clearance_runs", ref, "clearance run")


def get_ice_inspection(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_ice_inspections", ref, "ice inspection")


def get_suspension(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_suspensions", ref, "suspension")


def get_review(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_reviews", ref, "winter review")


def get_review_action(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "winter_review_actions", ref, "review action")


def _station_code(
    store: Store, station_id: Any, codes: CodeBook | None = None
) -> str | None:
    if codes is not None:
        return codes.code("stations", station_id)
    if station_id is None:
        return None
    return str(get_station(store, int(station_id))["code"])


def _section_code(
    store: Store, section_id: Any, codes: CodeBook | None = None
) -> str | None:
    if codes is not None:
        return codes.code("sections", section_id)
    if section_id is None:
        return None
    return str(get_section(store, int(section_id))["code"])


def _person_code(
    store: Store, person_id: Any, codes: CodeBook | None = None
) -> str | None:
    if codes is not None:
        return codes.code("people", person_id)
    return person_code(store, person_id)


def _cost(value: int, what: str = "cost") -> int:
    return require_int_range(value, what=what, low=0, high=100_000_000)


def _depth(value: int, what: str = "snow depth") -> int:
    return require_int_range(value, what=what, low=0, high=5000)


def _temp(value: int, what: str = "temperature") -> int:
    return require_int_range(
        value, what=f"{what} (tenths of a degree)", low=-300, high=500
    )


def _insert(store: Store, sql: str, params: tuple[Any, ...], conflict: str) -> int:
    try:
        return store.execute(sql, params)
    except sqlite3.IntegrityError as exc:
        raise conflict_or_validation(exc, conflict) from exc


# ------------------------------------------------------------------
# The de-icer ledger: every balance is a sum over movements.
# ------------------------------------------------------------------


def deicer_balance(store: Store, store_id: int) -> int:
    """Units on the shelf of one de-icer store, from the ledger."""
    row = store.one(
        "SELECT COALESCE(SUM(delta), 0) AS n FROM winter_deicer_movements"
        " WHERE store_id = ?",
        (store_id,),
    )
    return int(row["n"]) if row else 0


def _record_movement(
    store: Store,
    *,
    store_id: int,
    kind: str,
    quantity: int,
    at: datetime,
    by_id: int,
    other_store_id: int | None = None,
    run_id: int | None = None,
    section_id: int | None = None,
    station_id: int | None = None,
    unit_cost_cents: int = 0,
    delta: int | None = None,
    reason: str = "",
) -> int:
    """Write one ledger row; the caller has already checked balance."""
    shapes = {
        "receipt": quantity,
        "return": quantity,
        "transfer_in": quantity,
        "issue": -quantity,
        "spoilage": -quantity,
        "transfer_out": -quantity,
    }
    if delta is None:
        if kind not in shapes:
            raise ValidationError(f"movement kind {kind!r} needs an explicit delta")
        delta = shapes[kind]
    code = next_code(store, "winter_deicer_movements", "WDMV")
    return store.execute(
        "INSERT INTO winter_deicer_movements (code, store_id,"
        " other_store_id, run_id, section_id, station_id, kind,"
        " quantity, delta, unit_cost_cents, at, by_id, reason,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            store_id,
            other_store_id,
            run_id,
            section_id,
            station_id,
            kind,
            quantity,
            delta,
            unit_cost_cents,
            format_moment(at),
            by_id,
            reason.strip()[:300],
            now_iso(),
        ),
    )


def _require_deicer_open(row: dict[str, Any]) -> None:
    if row["status"] != "active":
        raise ConflictError(f"de-icer store {row['code']} is {row['status']}")


def _check_capacity(store: Store, row: dict[str, Any], adding: int) -> None:
    held = deicer_balance(store, int(row["id"]))
    if held + adding > int(row["capacity"]):
        raise ConflictError(
            f"{row['code']} holds {held}{row['unit']} of its"
            f" {row['capacity']}{row['unit']} capacity; adding {adding}"
            " would overfill the store"
        )


def _check_stock(store: Store, row: dict[str, Any], taking: int) -> int:
    held = deicer_balance(store, int(row["id"]))
    if taking > held:
        raise ConflictError(
            f"{row['code']} holds {held}{row['unit']} of"
            f" {row['material']}; {taking}{row['unit']} cannot be"
            " taken from a shelf that does not hold it"
        )
    return held


# ------------------------------------------------------------------
# Views.  Derived facts (balances, readiness, verdicts) are
# computed here so no stored flag can disagree with the book.
# ------------------------------------------------------------------


def _plan_item_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "description": row["description"],
        "station": _station_code(store, row["station_id"]),
        "section": _section_code(store, row["section_id"]),
        "owner": _person_code(store, row["owner_id"]),
        "due_on": row["due_on"],
        "status": row["status"],
        "overdue": row["status"] == "pending" and row["due_on"] < on.isoformat(),
        "completed_at": row["completed_at"],
        "completed_by": _person_code(store, row["completed_by_id"]),
        "evidence": row["evidence"] or None,
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
    }


def plan_readiness(store: Store, plan: dict[str, Any], at: datetime) -> dict[str, Any]:
    """Why a plan is or is not ready, from the live book.

    Readiness is the conjunction the season depends on: the
    checklist settled, a plough that can actually run, de-icer
    above minimum wherever it is kept, no points heater
    faulting unworked, and no water point frozen.  Each
    blocker is named so the coordinator can chase the fact,
    not the flag.
    """
    blockers: list[str] = []
    items = store.all(
        "SELECT * FROM winter_plan_items WHERE plan_id = ? ORDER BY code",
        (plan["id"],),
    )
    if not items:
        blockers.append("the readiness checklist is empty")
    for item in items:
        if item["status"] in ("pending", "failed"):
            blockers.append(
                f"checklist item {item['code']} ({item['kind']}:"
                f" {item['description']}) is {item['status']}"
            )
    ploughs = store.all(
        "SELECT * FROM winter_ploughs WHERE status = 'serviceable'"
        " AND exam_due_on >= ? ORDER BY code",
        (plan["starts_on"],),
    )
    if not ploughs:
        blockers.append(
            "no serviceable snowplough with a blade exam in date"
            f" for the season start {plan['starts_on']}"
        )
    stores = store.all(
        "SELECT * FROM winter_deicer_stores WHERE status = 'active'" " ORDER BY code"
    )
    if not stores:
        blockers.append("no active de-icer store")
    for row in stores:
        held = deicer_balance(store, int(row["id"]))
        if held < int(row["min_level"]):
            blockers.append(
                f"de-icer store {row['code']} holds {held}{row['unit']},"
                f" below its minimum {row['min_level']}{row['unit']}"
            )
    faults = store.all(
        "SELECT f.code AS code, h.code AS heater FROM winter_heater_faults f"
        " JOIN winter_heaters h ON h.id = f.heater_id"
        " WHERE f.status IN ('open', 'manual_clearing') ORDER BY f.code"
    )
    for fault in faults:
        blockers.append(
            f"points heater {fault['heater']} has open fault {fault['code']}"
        )
    frozen = store.all(
        "SELECT code, status FROM winter_water_points"
        " WHERE status IN ('frozen', 'thawing') ORDER BY code"
    )
    for point in frozen:
        blockers.append(f"water point {point['code']} is {point['status']}")
    return {
        "ready": not blockers,
        "blockers": blockers,
        "checklist_total": len(items),
        "checklist_done": sum(1 for i in items if i["status"] in ("done", "waived")),
        "serviceable_ploughs": [str(p["code"]) for p in ploughs],
        "assessed_at": format_moment(at),
    }


def _plan_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    readiness = plan_readiness(store, row, at)
    items = store.all(
        "SELECT * FROM winter_plan_items WHERE plan_id = ?" " ORDER BY due_on, code",
        (row["id"],),
    )
    spent = _plan_spent_cents(store, row)
    return {
        "id": row["id"],
        "code": row["code"],
        "season_label": row["season_label"],
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "coordinator": _person_code(store, row["coordinator_id"]),
        "status": row["status"],
        "suspend_depth_mm": row["suspend_depth_mm"],
        "reopen_depth_mm": row["reopen_depth_mm"],
        "trigger_temp_c_x10": row["trigger_temp_c_x10"],
        "trigger_temp": format_temp(int(row["trigger_temp_c_x10"])),
        "trigger_snow_mm": row["trigger_snow_mm"],
        "budget_cents": row["budget_cents"],
        "budget": format_money(int(row["budget_cents"])),
        "spent_cents": spent,
        "spent": format_money(spent),
        "budget_remaining_cents": int(row["budget_cents"]) - spent,
        "over_budget": spent > int(row["budget_cents"]) > 0,
        "ready": readiness["ready"],
        "readiness_blockers": readiness["blockers"],
        "checklist_total": readiness["checklist_total"],
        "checklist_done": readiness["checklist_done"],
        "serviceable_ploughs": readiness["serviceable_ploughs"],
        "items": [_plan_item_view(store, i, at.date()) for i in items],
        "ready_at": row["ready_at"],
        "closed_at": row["closed_at"],
        "close_reason": row["close_reason"] or None,
        "notes": row["notes"] or None,
    }


def _plan_spent_cents(store: Store, plan: dict[str, Any]) -> int:
    """Winter spend booked against a plan's season window.

    Checklist costs, clearance runs charged to the plan, and
    the repair/thaw costs that fell inside the season all
    count; the window is the plan's own dates so two seasons
    never share a bill.
    """
    total = 0
    row = store.one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS n FROM winter_plan_items"
        " WHERE plan_id = ?",
        (plan["id"],),
    )
    total += int(row["n"]) if row else 0
    row = store.one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS n"
        " FROM winter_clearance_runs WHERE plan_id = ?"
        " AND status = 'completed'",
        (plan["id"],),
    )
    total += int(row["n"]) if row else 0
    start = f"{plan['starts_on']}T00:00"
    end = f"{plan['ends_on']}T23:59"
    for sql in (
        "SELECT COALESCE(SUM(cost_cents), 0) AS n"
        " FROM winter_heater_faults WHERE status = 'repaired'"
        " AND repaired_at BETWEEN ? AND ?",
        "SELECT COALESCE(SUM(cost_cents), 0) AS n"
        " FROM winter_freeze_events WHERE status = 'restored'"
        " AND restored_at BETWEEN ? AND ?",
        "SELECT COALESCE(SUM(quantity * unit_cost_cents), 0) AS n"
        " FROM winter_deicer_movements WHERE kind = 'receipt'"
        " AND at BETWEEN ? AND ?",
    ):
        row = store.one(sql, (start, end))
        total += int(row["n"]) if row else 0
    return total


def _plough_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    exam_due = parse_stored_date(row["exam_due_on"])
    reasons: list[str] = []
    if row["status"] != "serviceable":
        reasons.append(f"status is {row['status']}, not serviceable")
    if exam_due < on:
        reasons.append(f"blade exam overdue since {row['exam_due_on']}")
    last = store.one(
        "SELECT * FROM winter_plough_exams WHERE plough_id = ?"
        " ORDER BY examined_at DESC, id DESC",
        (row["id"],),
    )
    runs = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(passes), 0) AS passes"
        " FROM winter_clearance_runs WHERE plough_id = ?"
        " AND status = 'completed'",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "locomotive": (
            get_locomotive(store, int(row["locomotive_id"]))["number"]
            if row["locomotive_id"] is not None
            else None
        ),
        "vehicle": (
            get_vehicle(store, int(row["vehicle_id"]))["number"]
            if row["vehicle_id"] is not None
            else None
        ),
        "home_station": _station_code(store, row["home_station_id"]),
        "blade_width_mm": row["blade_width_mm"],
        "max_depth_mm": row["max_depth_mm"],
        "exam_due_on": row["exam_due_on"],
        "exam_days_left": (exam_due - on).days,
        "exam_due_soon": 0 <= (exam_due - on).days <= EXAM_WARN_DAYS,
        "status": row["status"],
        "fit": not reasons,
        "unfit_reasons": reasons,
        "last_exam": last["code"] if last else None,
        "last_exam_result": last["result"] if last else None,
        "completed_runs": int(runs["n"]) if runs else 0,
        "total_passes": int(runs["passes"]) if runs else 0,
        "notes": row["notes"] or None,
    }


def _heater_fault_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    heater = get_heater(store, int(row["heater_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "heater": heater["code"],
        "station": _station_code(store, heater["station_id"]),
        "points_label": heater["points_label"],
        "reported_at": row["reported_at"],
        "reported_by": _person_code(store, row["reported_by_id"]),
        "fault_kind": row["fault_kind"],
        "severity": row["severity"],
        "status": row["status"],
        "manual_clearings": row["manual_clearings"],
        "manual_cleared_at": row["manual_cleared_at"],
        "manual_cleared_by": _person_code(store, row["manual_cleared_by_id"]),
        "repaired_at": row["repaired_at"],
        "repaired_by": _person_code(store, row["repaired_by_id"]),
        "repair_notes": row["repair_notes"] or None,
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
    }


def _heater_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    faults = store.all(
        "SELECT * FROM winter_heater_faults WHERE heater_id = ?"
        " ORDER BY reported_at, id",
        (row["id"],),
    )
    open_faults = [f for f in faults if f["status"] in ("open", "manual_clearing")]
    return {
        "id": row["id"],
        "code": row["code"],
        "station": _station_code(store, row["station_id"]),
        "points_label": row["points_label"],
        "kind": row["kind"],
        "installed_on": row["installed_on"],
        "status": row["status"],
        "last_test_at": row["last_test_at"],
        "last_test_result": row["last_test_result"],
        "open_faults": [str(f["code"]) for f in open_faults],
        "faults": [_heater_fault_view(store, f) for f in faults],
        "notes": row["notes"] or None,
    }


def _freeze_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    point = get_water_point(store, int(row["water_point_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "water_point": point["code"],
        "station": _station_code(store, point["station_id"]),
        "reported_at": row["reported_at"],
        "reported_by": _person_code(store, row["reported_by_id"]),
        "temp_c_x10": row["temp_c_x10"],
        "temp": format_temp(int(row["temp_c_x10"])),
        "severity": row["severity"],
        "status": row["status"],
        "thaw_method": row["thaw_method"] or None,
        "burst": bool(row["burst"]),
        "restored_at": row["restored_at"],
        "restored_by": _person_code(store, row["restored_by_id"]),
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
        "notes": row["notes"] or None,
    }


def _water_point_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    freezes = store.all(
        "SELECT * FROM winter_freeze_events WHERE water_point_id = ?"
        " ORDER BY reported_at, id",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "station": _station_code(store, row["station_id"]),
        "kind": row["kind"],
        "location": row["location"],
        "lagged": bool(row["lagged"]),
        "status": row["status"],
        "last_checked_at": row["last_checked_at"],
        "freeze_events": [_freeze_view(store, f) for f in freezes],
        "notes": row["notes"] or None,
    }


def _movement_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "store": get_deicer_store(store, int(row["store_id"]))["code"],
        "other_store": (
            get_deicer_store(store, int(row["other_store_id"]))["code"]
            if row["other_store_id"] is not None
            else None
        ),
        "run": (
            get_clearance_run(store, int(row["run_id"]))["code"]
            if row["run_id"] is not None
            else None
        ),
        "section": _section_code(store, row["section_id"]),
        "station": _station_code(store, row["station_id"]),
        "kind": row["kind"],
        "quantity": row["quantity"],
        "delta": row["delta"],
        "unit_cost_cents": row["unit_cost_cents"],
        "total_cost_cents": int(row["quantity"]) * int(row["unit_cost_cents"]),
        "at": row["at"],
        "by": _person_code(store, row["by_id"]),
        "reason": row["reason"] or None,
    }


def _deicer_store_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    held = deicer_balance(store, int(row["id"]))
    totals: dict[str, int] = {}
    for kind in (
        "receipt",
        "issue",
        "return",
        "spoilage",
        "transfer_out",
        "transfer_in",
        "stocktake_adjustment",
    ):
        found = store.one(
            "SELECT COALESCE(SUM(quantity), 0) AS n"
            " FROM winter_deicer_movements WHERE store_id = ? AND kind = ?",
            (row["id"], kind),
        )
        totals[kind] = int(found["n"]) if found else 0
    last = store.one(
        "SELECT * FROM winter_deicer_movements WHERE store_id = ?"
        " ORDER BY at DESC, id DESC",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "station": _station_code(store, row["station_id"]),
        "keeper": _person_code(store, row["keeper_id"]),
        "material": row["material"],
        "unit": row["unit"],
        "balance": held,
        "min_level": row["min_level"],
        "capacity": row["capacity"],
        "low_stock": held < int(row["min_level"]),
        "shortfall": max(0, int(row["min_level"]) - held),
        "headroom": int(row["capacity"]) - held,
        "status": row["status"],
        "totals": totals,
        "last_movement": last["code"] if last else None,
        "last_movement_at": last["at"] if last else None,
        "closed_at": row["closed_at"],
        "close_reason": row["close_reason"] or None,
        "notes": row["notes"] or None,
    }


def forecast_trigger(
    forecast: dict[str, Any], plan: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Whether a forecast crosses the standby thresholds.

    Snow alone triggers at the plan's snowfall figure; cold
    triggers only with a real ice risk, because a dry frost
    at -3C with no moisture freezes nothing that matters,
    while freezing rain at -2C ices every point blade.
    """
    trigger_snow = int(plan["trigger_snow_mm"]) if plan else DEFAULT_TRIGGER_SNOW_MM
    trigger_temp = (
        int(plan["trigger_temp_c_x10"]) if plan else DEFAULT_TRIGGER_TEMP_C_X10
    )
    reasons: list[str] = []
    if int(forecast["snow_mm"]) >= trigger_snow:
        reasons.append(
            f"forecast snow {forecast['snow_mm']}mm reaches the"
            f" {trigger_snow}mm trigger"
        )
    if int(forecast["min_temp_c_x10"]) <= trigger_temp and forecast["ice_risk"] in (
        "high",
        "severe",
    ):
        reasons.append(
            f"forecast {format_temp(int(forecast['min_temp_c_x10']))}"
            f" with {forecast['ice_risk']} ice risk crosses the"
            f" {format_temp(trigger_temp)} trigger"
        )
    if forecast["ice_risk"] == "severe" and int(forecast["snow_mm"]) > 0:
        reasons.append("severe ice risk with snow falling")
    return {"triggered": bool(reasons), "reasons": reasons}


def _forecast_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    plan = get_plan(store, int(row["plan_id"])) if row["plan_id"] else None
    trigger = forecast_trigger(row, plan)
    live = row["status"] == "issued" and _moment(row["valid_from"]) <= at <= _moment(
        row["valid_to"]
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "plan": plan["code"] if plan else None,
        "source": row["source"],
        "issued_at": row["issued_at"],
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "min_temp_c_x10": row["min_temp_c_x10"],
        "min_temp": format_temp(int(row["min_temp_c_x10"])),
        "snow_mm": row["snow_mm"],
        "ice_risk": row["ice_risk"],
        "wind_kmh": row["wind_kmh"],
        "status": row["status"],
        "triggered": trigger["triggered"],
        "trigger_reasons": trigger["reasons"],
        "trigger_active": bool(trigger["triggered"] and live),
        "live": live,
        "superseded_by": (
            get_forecast(store, int(row["superseded_by_id"]))["code"]
            if row["superseded_by_id"] is not None
            else None
        ),
        "notes": row["notes"] or None,
    }


def _standby_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    crew = store.all(
        "SELECT * FROM winter_standby_crew WHERE standby_id = ?"
        " ORDER BY role, person_id",
        (row["id"],),
    )
    forecast = get_forecast(store, int(row["forecast_id"]))
    plan = get_plan(store, int(row["plan_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "plan": plan["code"],
        "forecast": forecast["code"],
        "station": _station_code(store, row["station_id"]),
        "coordinator": _person_code(store, row["coordinator_id"]),
        "starts_at": row["starts_at"],
        "ends_at": row["ends_at"],
        "hours": round(
            (_moment(row["ends_at"]) - _moment(row["starts_at"])).total_seconds()
            / 3600,
            2,
        ),
        "status": row["status"],
        "crew": [
            {
                "person": _person_code(store, c["person_id"]),
                "role": c["role"],
                "status": c["status"],
                "called_at": c["called_at"],
                "reported_at": c["reported_at"],
                "minutes_worked": c["minutes_worked"],
            }
            for c in crew
        ],
        "crew_total": len(crew),
        "crew_confirmed": sum(1 for c in crew if c["status"] == "confirmed"),
        "roles_covered": sorted(
            {str(c["role"]) for c in crew if c["status"] != "unavailable"}
        ),
        "stood_down_at": row["stood_down_at"],
        "stand_down_reason": row["stand_down_reason"] or None,
        "notes": row["notes"] or None,
    }


def _reading_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "station": _station_code(store, row["station_id"]),
        "section": _section_code(store, row["section_id"]),
        "measured_at": row["measured_at"],
        "measured_by": _person_code(store, row["measured_by_id"]),
        "depth_mm": row["depth_mm"],
        "drift_mm": row["drift_mm"],
        "temp_c_x10": row["temp_c_x10"],
        "temp": format_temp(row["temp_c_x10"]),
        "method": row["method"],
        "weather_observation": (
            get_observation(store, int(row["weather_observation_id"]))["code"]
            if row["weather_observation_id"] is not None
            else None
        ),
        "notes": row["notes"] or None,
    }


def latest_section_reading(
    store: Store, section_id: int, *, before: datetime | None = None
) -> dict[str, Any] | None:
    """The freshest depth measured on a section, if any."""
    if before is None:
        return store.one(
            "SELECT * FROM winter_snow_readings WHERE section_id = ?"
            " ORDER BY measured_at DESC, id DESC",
            (section_id,),
        )
    return store.one(
        "SELECT * FROM winter_snow_readings WHERE section_id = ?"
        " AND measured_at <= ? ORDER BY measured_at DESC, id DESC",
        (section_id, format_moment(before)),
    )


def _run_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    section = get_section(store, int(row["section_id"]))
    cleared_mm = None
    if row["depth_after_mm"] is not None:
        cleared_mm = int(row["depth_before_mm"]) - int(row["depth_after_mm"])
    duration = None
    if row["started_at"] and row["finished_at"]:
        duration = int(
            (_moment(row["finished_at"]) - _moment(row["started_at"])).total_seconds()
            // 60
        )
    return {
        "id": row["id"],
        "code": row["code"],
        "plan": (
            get_plan(store, int(row["plan_id"]))["code"]
            if row["plan_id"] is not None
            else None
        ),
        "section": section["code"],
        "section_length_m": section["length_m"],
        "plough": get_plough(store, int(row["plough_id"]))["code"],
        "locomotive": (
            get_locomotive(store, int(row["locomotive_id"]))["number"]
            if row["locomotive_id"] is not None
            else None
        ),
        "driver": _person_code(store, row["driver_id"]),
        "guard": _person_code(store, row["guard_id"]),
        "standby": (
            get_standby(store, int(row["standby_id"]))["code"]
            if row["standby_id"] is not None
            else None
        ),
        "status": row["status"],
        "planned_at": row["planned_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "duration_minutes": duration,
        "depth_before_mm": row["depth_before_mm"],
        "depth_after_mm": row["depth_after_mm"],
        "cleared_mm": cleared_mm,
        "passes": row["passes"],
        "distance_m": int(section["length_m"]) * int(row["passes"]),
        "result": row["result"],
        "deicer_store": (
            get_deicer_store(store, int(row["deicer_store_id"]))["code"]
            if row["deicer_store_id"] is not None
            else None
        ),
        "deicer_quantity": row["deicer_quantity"],
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
        "abandon_reason": row["abandon_reason"] or None,
        "notes": row["notes"] or None,
    }


def _ice_view(
    store: Store, row: dict[str, Any], at: datetime, codes: CodeBook | None = None
) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "station": _station_code(store, row["station_id"], codes),
        "section": _section_code(store, row["section_id"], codes),
        "location_kind": row["location_kind"],
        "location": row["location"],
        "inspected_at": row["inspected_at"],
        "inspector": _person_code(store, row["inspector_id"], codes),
        "icicle_max_mm": row["icicle_max_mm"],
        "ice_on_rail": bool(row["ice_on_rail"]),
        "risk": row["risk"],
        "action": row["action"],
        "status": row["status"],
        "next_due_at": row["next_due_at"],
        "overdue": bool(
            row["status"] != "cleared"
            and row["next_due_at"]
            and _moment(row["next_due_at"]) < at
        ),
        "cleared_at": row["cleared_at"],
        "cleared_by": _person_code(store, row["cleared_by_id"], codes),
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
        "notes": row["notes"] or None,
    }


def _suspension_view(
    store: Store, row: dict[str, Any], at: datetime, codes: CodeBook | None = None
) -> dict[str, Any]:
    end = _moment(row["reopened_at"]) if row["reopened_at"] else at
    return {
        "id": row["id"],
        "code": row["code"],
        "plan": (
            codes.code("winter_plans", row["plan_id"])
            if codes is not None
            else (
                get_plan(store, int(row["plan_id"]))["code"]
                if row["plan_id"] is not None
                else None
            )
        ),
        "section": _section_code(store, row["section_id"], codes),
        "whole_line": row["section_id"] is None,
        "decided_by": _person_code(store, row["decided_by_id"], codes),
        "reason": row["reason"],
        "depth_mm": row["depth_mm"],
        "suspended_at": row["suspended_at"],
        "status": row["status"],
        "reopened_at": row["reopened_at"],
        "reopened_by": _person_code(store, row["reopened_by_id"], codes),
        "reopen_depth_mm": row["reopen_depth_mm"],
        "clearance_run": (
            codes.code("winter_clearance_runs", row["clearance_run_id"])
            if codes is not None
            else (
                get_clearance_run(store, int(row["clearance_run_id"]))["code"]
                if row["clearance_run_id"] is not None
                else None
            )
        ),
        "speed_limit_kmh": row["speed_limit_kmh"],
        "suspended_minutes": max(
            0, int((end - _moment(row["suspended_at"])).total_seconds() // 60)
        ),
        "notes": row["notes"] or None,
    }


def _review_view(
    store: Store,
    row: dict[str, Any],
    at: datetime,
    codes: CodeBook | None = None,
    actions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if actions is None:
        actions = store.all(
            "SELECT * FROM winter_review_actions WHERE review_id = ?"
            " ORDER BY due_on, code",
            (row["id"],),
        )
    costs = winter_costs(
        store, from_at=_moment(row["event_from"]), to_at=_moment(row["event_to"])
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "plan": (
            codes.code("winter_plans", row["plan_id"])
            if codes is not None
            else get_plan(store, int(row["plan_id"]))["code"]
        ),
        "chair": _person_code(store, row["chair_id"], codes),
        "event_from": row["event_from"],
        "event_to": row["event_to"],
        "status": row["status"],
        "findings": row["findings"] or None,
        "finalised_at": row["finalised_at"],
        "finalised_by": _person_code(store, row["finalised_by_id"], codes),
        "actions": [
            {
                "code": a["code"],
                "title": a["title"],
                "owner": _person_code(store, a["owner_id"], codes),
                "due_on": a["due_on"],
                "status": a["status"],
                "overdue": a["status"] == "open"
                and a["due_on"] < at.date().isoformat(),
                "completed_at": a["completed_at"],
                "completion": a["completion"] or None,
            }
            for a in actions
        ],
        "actions_open": sum(1 for a in actions if a["status"] == "open"),
        "costs": costs,
    }


def winter_costs(store: Store, *, from_at: datetime, to_at: datetime) -> dict[str, Any]:
    """What the weather cost between two moments, by heading.

    Every heading is summed from the rows that booked it --
    completed clearance runs, repaired heater faults, restored
    freezes, cleared ice inspections, plough exams and
    de-icer receipts -- so the total can always be traced
    back to the book rather than to a typed-in figure.
    """
    if to_at <= from_at:
        raise ValidationError("cost window must end after it starts")
    start, end = format_moment(from_at), format_moment(to_at)
    headings = {
        "clearance_runs_cents": (
            "SELECT COALESCE(SUM(cost_cents), 0) AS n"
            " FROM winter_clearance_runs WHERE status = 'completed'"
            " AND finished_at BETWEEN ? AND ?"
        ),
        "heater_repairs_cents": (
            "SELECT COALESCE(SUM(cost_cents), 0) AS n"
            " FROM winter_heater_faults WHERE status = 'repaired'"
            " AND repaired_at BETWEEN ? AND ?"
        ),
        "freeze_thaws_cents": (
            "SELECT COALESCE(SUM(cost_cents), 0) AS n"
            " FROM winter_freeze_events WHERE status = 'restored'"
            " AND restored_at BETWEEN ? AND ?"
        ),
        "ice_clearance_cents": (
            "SELECT COALESCE(SUM(cost_cents), 0) AS n"
            " FROM winter_ice_inspections WHERE status = 'cleared'"
            " AND cleared_at BETWEEN ? AND ?"
        ),
        "plough_exams_cents": (
            "SELECT COALESCE(SUM(cost_cents), 0) AS n"
            " FROM winter_plough_exams WHERE examined_at BETWEEN ? AND ?"
        ),
        "deicer_receipts_cents": (
            "SELECT COALESCE(SUM(quantity * unit_cost_cents), 0) AS n"
            " FROM winter_deicer_movements WHERE kind = 'receipt'"
            " AND at BETWEEN ? AND ?"
        ),
    }
    result: dict[str, Any] = {"from": start, "to": end}
    total = 0
    for key, sql in headings.items():
        row = store.one(sql, (start, end))
        value = int(row["n"]) if row else 0
        result[key] = value
        total += value
    result["total_cents"] = total
    result["total"] = format_money(total)
    return result


# ------------------------------------------------------------------
# Season readiness plans and their checklist.
# ------------------------------------------------------------------


def add_plan(
    store: Store,
    actor: str | None,
    *,
    code: str,
    season_label: str,
    starts_on: date,
    ends_on: date,
    coordinator_ref: Ref,
    suspend_depth_mm: int = DEFAULT_SUSPEND_DEPTH_MM,
    reopen_depth_mm: int = DEFAULT_REOPEN_DEPTH_MM,
    trigger_temp_c_x10: int = DEFAULT_TRIGGER_TEMP_C_X10,
    trigger_snow_mm: int = DEFAULT_TRIGGER_SNOW_MM,
    budget_cents: int = 0,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="plan code")
    season_label = require_text(season_label, what="season label", max_len=80)
    if ends_on <= starts_on:
        raise ValidationError("a winter plan must end after it starts")
    if (ends_on - starts_on).days > 366:
        raise ValidationError("a winter plan covers at most one season")
    suspend_depth_mm = require_int_range(
        suspend_depth_mm, what="suspend depth", low=10, high=5000
    )
    reopen_depth_mm = _depth(reopen_depth_mm, "reopen depth")
    if reopen_depth_mm >= suspend_depth_mm:
        raise ValidationError(
            "reopen depth must be below suspend depth, or a section"
            " could reopen into the snow that closed it"
        )
    trigger_temp_c_x10 = require_int_range(
        trigger_temp_c_x10, what="trigger temperature", low=-300, high=100
    )
    trigger_snow_mm = require_int_range(
        trigger_snow_mm, what="trigger snowfall", low=1, high=5000
    )
    budget_cents = _cost(budget_cents, "budget")
    at = _now(at)
    with store.write():
        coordinator = get_person(store, coordinator_ref)
        _require_any_competency(store, coordinator, COORDINATOR_ROLES, starts_on)
        overlap = store.one(
            "SELECT code FROM winter_plans WHERE status IN"
            " ('draft', 'ready', 'active') AND starts_on <= ?"
            " AND ends_on >= ? ORDER BY code",
            (ends_on.isoformat(), starts_on.isoformat()),
        )
        if overlap is not None:
            raise ConflictError(
                f"winter plan {overlap['code']} already covers that"
                " season; one plan governs one winter"
            )
        plan_id = _insert(
            store,
            "INSERT INTO winter_plans (code, season_label, starts_on,"
            " ends_on, coordinator_id, suspend_depth_mm,"
            " reopen_depth_mm, trigger_temp_c_x10, trigger_snow_mm,"
            " budget_cents, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                season_label,
                starts_on.isoformat(),
                ends_on.isoformat(),
                coordinator["id"],
                suspend_depth_mm,
                reopen_depth_mm,
                trigger_temp_c_x10,
                trigger_snow_mm,
                budget_cents,
                notes.strip()[:500],
                now_iso(),
            ),
            f"winter plan code already exists: {code}",
        )
        store.audit(
            actor,
            "winter.plan_add",
            "winter_plan",
            plan_id,
            {"code": code, "season": season_label},
        )
        return _plan_view(store, get_plan(store, plan_id), at)


def add_plan_item(
    store: Store,
    actor: str | None,
    *,
    plan_ref: Ref,
    kind: str,
    description: str,
    owner_ref: Ref,
    due_on: date,
    station_ref: Ref | None = None,
    section_ref: Ref | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    kind = require_choice(kind, PLAN_ITEM_KINDS, "checklist kind")
    description = require_text(description, what="description", max_len=200)
    if station_ref is not None and section_ref is not None:
        raise ValidationError("a checklist item is at a station or a section")
    at = _now(at)
    with store.write():
        plan = get_plan(store, plan_ref)
        if plan["status"] not in ("draft", "ready"):
            raise ConflictError(
                f"plan {plan['code']} is {plan['status']}; its checklist"
                " is settled before the season, not during it"
            )
        owner = get_person(store, owner_ref)
        require_active_person(owner, "checklist ownership")
        if due_on > parse_stored_date(plan["ends_on"]):
            raise ValidationError("checklist item falls due after the season")
        station_id = get_station(store, station_ref)["id"] if station_ref else None
        section_id = get_section(store, section_ref)["id"] if section_ref else None
        code = next_code(store, "winter_plan_items", "WITM")
        item_id = _insert(
            store,
            "INSERT INTO winter_plan_items (code, plan_id, kind,"
            " description, station_id, section_id, owner_id, due_on,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                plan["id"],
                kind,
                description,
                station_id,
                section_id,
                owner["id"],
                due_on.isoformat(),
                now_iso(),
            ),
            f"plan {plan['code']} already has that {kind} item",
        )
        # Adding work to a ready plan un-readies it until the
        # new item is settled; readiness is derived, and the
        # stored status must not claim what the book denies.
        if plan["status"] == "ready":
            store.execute(
                "UPDATE winter_plans SET status = 'draft', ready_at = NULL,"
                " ready_by_id = NULL WHERE id = ?",
                (plan["id"],),
            )
        store.audit(
            actor,
            "winter.plan_item_add",
            "winter_plan_item",
            item_id,
            {"code": code, "plan": plan["code"], "kind": kind},
        )
        return _plan_item_view(store, get_plan_item(store, item_id), at.date())


def set_plan_item(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    by_ref: Ref,
    evidence: str = "",
    cost_cents: int = 0,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Settle a checklist item: done, waived or failed, with evidence."""
    actor = require_actor(actor)
    status = require_choice(status, PLAN_ITEM_STATUSES[1:], "item status")
    evidence = evidence.strip()
    if status in ("done", "waived") and not evidence:
        raise ValidationError(
            f"a checklist item marked {status} needs evidence of what"
            " was done or why it was waived"
        )
    cost_cents = _cost(cost_cents)
    at = _now(at)
    with store.write():
        item = get_plan_item(store, ref)
        if item["status"] == status:
            raise TransitionError(f"plan item is already {status}")
        if item["status"] in ("done", "waived") and status == "failed":
            raise TransitionError(
                f"plan item {item['code']} is {item['status']}; a settled"
                " item is not rewritten as failed"
            )
        by = get_person(store, by_ref)
        require_active_person(by, "checklist work")
        store.execute(
            "UPDATE winter_plan_items SET status = ?, completed_at = ?,"
            " completed_by_id = ?, evidence = ?, cost_cents = ?"
            " WHERE id = ?",
            (
                status,
                format_moment(at),
                by["id"],
                evidence[:500],
                cost_cents,
                item["id"],
            ),
        )
        store.audit(
            actor,
            "winter.plan_item_set",
            "winter_plan_item",
            int(item["id"]),
            {"code": item["code"], "status": status},
        )
        return _plan_item_view(store, get_plan_item(store, int(item["id"])), at.date())


def set_plan_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    by_ref: Ref,
    reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        plan = get_plan(store, ref)
        check_transition("winter plan", str(plan["status"]), status, PLAN_STATUSES)
        by = get_person(store, by_ref)
        _require_any_competency(store, by, COORDINATOR_ROLES, at.date())
        if status == "ready":
            readiness = plan_readiness(store, plan, at)
            if not readiness["ready"]:
                raise ConflictError(
                    f"plan {plan['code']} is not ready: "
                    + "; ".join(readiness["blockers"])
                )
            store.execute(
                "UPDATE winter_plans SET status = 'ready', ready_at = ?,"
                " ready_by_id = ? WHERE id = ?",
                (format_moment(at), by["id"], plan["id"]),
            )
        elif status == "active":
            if not (plan["starts_on"] <= at.date().isoformat() <= plan["ends_on"]):
                raise ConflictError(
                    f"plan {plan['code']} runs {plan['starts_on']} to"
                    f" {plan['ends_on']}; it cannot go active outside"
                    " its season"
                )
            readiness = plan_readiness(store, plan, at)
            if not readiness["ready"]:
                raise ConflictError(
                    f"plan {plan['code']} has slipped from readiness: "
                    + "; ".join(readiness["blockers"])
                )
            store.execute(
                "UPDATE winter_plans SET status = 'active' WHERE id = ?",
                (plan["id"],),
            )
        elif status == "draft":
            store.execute(
                "UPDATE winter_plans SET status = 'draft', ready_at = NULL,"
                " ready_by_id = NULL WHERE id = ?",
                (plan["id"],),
            )
        else:  # closed or cancelled
            reason = require_text(reason, what="close reason", max_len=300)
            if status == "closed":
                live = store.one(
                    "SELECT code FROM winter_standby WHERE plan_id = ?"
                    " AND status IN ('rostered', 'confirmed')"
                    " UNION SELECT code FROM winter_suspensions"
                    " WHERE plan_id = ? AND status = 'suspended'"
                    " UNION SELECT code FROM winter_clearance_runs"
                    " WHERE plan_id = ? AND status = 'running'",
                    (plan["id"], plan["id"], plan["id"]),
                )
                if live is not None:
                    raise ConflictError(
                        f"{live['code']} is still live under plan"
                        f" {plan['code']}; the season cannot close"
                        " over live winter working"
                    )
            store.execute(
                "UPDATE winter_plans SET status = ?, closed_at = ?,"
                " close_reason = ? WHERE id = ?",
                (status, format_moment(at), reason, plan["id"]),
            )
        store.audit(
            actor,
            "winter.plan_status",
            "winter_plan",
            int(plan["id"]),
            {"code": plan["code"], "status": status},
        )
        return _plan_view(store, get_plan(store, int(plan["id"])), at)


def list_plans(
    store: Store, *, status: str | None = None, at: datetime | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in PLAN_STATUSES:
        raise ValidationError(f"unknown plan status: {status!r}")
    at = _now(at)
    sql = "SELECT * FROM winter_plans"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY starts_on, code"
    return [_plan_view(store, r, at) for r in store.all(sql, params)]


def show_plan(store: Store, ref: Ref, *, at: datetime | None = None) -> dict[str, Any]:
    return _plan_view(store, get_plan(store, ref), _now(at))


# ------------------------------------------------------------------
# Snowploughs and blade exams.
# ------------------------------------------------------------------


def add_plough(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    kind: str,
    home_station_ref: Ref,
    blade_width_mm: int,
    max_depth_mm: int,
    exam_due_on: date,
    locomotive_ref: Ref | None = None,
    vehicle_ref: Ref | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="plough code")
    name = require_text(name, what="plough name", max_len=120)
    kind = require_choice(kind, PLOUGH_KINDS, "plough kind")
    blade_width_mm = require_int_range(
        blade_width_mm, what="blade width", low=100, high=6000
    )
    max_depth_mm = require_int_range(
        max_depth_mm, what="maximum depth", low=10, high=5000
    )
    if kind == "loco_mounted" and locomotive_ref is None:
        raise ValidationError("a loco-mounted plough names its locomotive")
    if kind == "wagon" and vehicle_ref is None:
        raise ValidationError("a wagon plough names its vehicle")
    if locomotive_ref is not None and vehicle_ref is not None:
        raise ValidationError("a plough rides on a locomotive or a vehicle")
    at = _now(at)
    with store.write():
        home = get_station(store, home_station_ref)
        loco_id = (
            get_locomotive(store, locomotive_ref)["id"] if locomotive_ref else None
        )
        vehicle_id = get_vehicle(store, vehicle_ref)["id"] if vehicle_ref else None
        plough_id = _insert(
            store,
            "INSERT INTO winter_ploughs (code, name, kind, locomotive_id,"
            " vehicle_id, home_station_id, blade_width_mm, max_depth_mm,"
            " exam_due_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                kind,
                loco_id,
                vehicle_id,
                home["id"],
                blade_width_mm,
                max_depth_mm,
                exam_due_on.isoformat(),
                notes.strip()[:500],
                now_iso(),
            ),
            f"snowplough code already exists: {code}",
        )
        store.audit(
            actor,
            "winter.plough_add",
            "winter_plough",
            plough_id,
            {"code": code, "kind": kind},
        )
        return _plough_view(store, get_plough(store, plough_id), at.date())


def record_plough_exam(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    examiner_ref: Ref,
    result: str,
    blade_wear_mm: int = 0,
    next_due_on: date | None = None,
    findings: str = "",
    cost_cents: int = 0,
    at: datetime | None = None,
) -> dict[str, Any]:
    """A blade exam: pass returns the plough to service, fail grounds it.

    Wear beyond the limit fails the exam by rule, so a worn
    edge cannot be passed on optimism; the examiner records
    the measurement and the book draws the conclusion.
    """
    actor = require_actor(actor)
    result = require_choice(result, ("pass", "fail"), "exam result")
    blade_wear_mm = require_int_range(blade_wear_mm, what="blade wear", low=0, high=500)
    findings = findings.strip()
    cost_cents = _cost(cost_cents)
    at = _now(at)
    if blade_wear_mm > MAX_BLADE_WEAR_MM:
        if result == "pass":
            raise ConflictError(
                f"blade wear {blade_wear_mm}mm exceeds the"
                f" {MAX_BLADE_WEAR_MM}mm limit; this exam cannot pass"
            )
    if result == "pass":
        if next_due_on is None:
            raise ValidationError("a passed exam sets the next due date")
        if next_due_on <= at.date():
            raise ValidationError("next exam due date must be in the future")
    else:
        if not findings:
            raise ValidationError("a failed exam records its findings")
        if next_due_on is not None:
            raise ValidationError("a failed exam sets no next due date")
    with store.write():
        plough = get_plough(store, ref)
        if plough["status"] == "withdrawn":
            raise ConflictError(f"plough {plough['code']} is withdrawn")
        examiner = get_person(store, examiner_ref)
        _require_any_competency(store, examiner, PLOUGH_EXAMINER_ROLES, at.date())
        code = next_code(store, "winter_plough_exams", "WPEX")
        exam_id = store.execute(
            "INSERT INTO winter_plough_exams (code, plough_id,"
            " examined_at, examiner_id, result, blade_wear_mm,"
            " next_due_on, findings, cost_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                plough["id"],
                format_moment(at),
                examiner["id"],
                result,
                blade_wear_mm,
                next_due_on.isoformat() if next_due_on else None,
                findings[:500],
                cost_cents,
                now_iso(),
            ),
        )
        if result == "pass":
            store.execute(
                "UPDATE winter_ploughs SET status = 'serviceable',"
                " exam_due_on = ? WHERE id = ?",
                (next_due_on.isoformat() if next_due_on else "", plough["id"]),
            )
        else:
            store.execute(
                "UPDATE winter_ploughs SET status = 'defective' WHERE id = ?",
                (plough["id"],),
            )
        store.audit(
            actor,
            "winter.plough_exam",
            "winter_plough_exam",
            exam_id,
            {"code": code, "plough": plough["code"], "result": result},
        )
        view = _plough_view(store, get_plough(store, int(plough["id"])), at.date())
        view["exam"] = code
        view["exam_result"] = result
        return view


def set_plough_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        plough = get_plough(store, ref)
        check_transition("snowplough", str(plough["status"]), status, PLOUGH_STATUSES)
        by = get_person(store, by_ref)
        require_active_person(by, "plough work")
        if status == "serviceable":
            if parse_stored_date(plough["exam_due_on"]) < at.date():
                raise ConflictError(
                    f"plough {plough['code']} blade exam expired"
                    f" {plough['exam_due_on']}; examine it before"
                    " returning it to service"
                )
            last = store.one(
                "SELECT result FROM winter_plough_exams WHERE plough_id = ?"
                " ORDER BY examined_at DESC, id DESC",
                (plough["id"],),
            )
            if last is not None and last["result"] == "fail":
                raise ConflictError(
                    f"plough {plough['code']} last exam failed; only a"
                    " passed exam returns it to service"
                )
        if status == "withdrawn":
            live = store.one(
                "SELECT code FROM winter_clearance_runs WHERE plough_id = ?"
                " AND status IN ('planned', 'running') ORDER BY code",
                (plough["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"clearance run {live['code']} still needs plough"
                    f" {plough['code']}"
                )
        store.execute(
            "UPDATE winter_ploughs SET status = ? WHERE id = ?",
            (status, plough["id"]),
        )
        store.audit(
            actor,
            "winter.plough_status",
            "winter_plough",
            int(plough["id"]),
            {"code": plough["code"], "status": status},
        )
        return _plough_view(store, get_plough(store, int(plough["id"])), at.date())


def list_ploughs(
    store: Store, *, status: str | None = None, at: datetime | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in PLOUGH_STATUSES:
        raise ValidationError(f"unknown plough status: {status!r}")
    at = _now(at)
    sql = "SELECT * FROM winter_ploughs"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY code"
    return [_plough_view(store, r, at.date()) for r in store.all(sql, params)]


def show_plough(
    store: Store, ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    return _plough_view(store, get_plough(store, ref), _now(at).date())


# ------------------------------------------------------------------
# Points heaters: tests, faults and manual clearing.
# ------------------------------------------------------------------


def add_heater(
    store: Store,
    actor: str | None,
    *,
    code: str,
    station_ref: Ref,
    points_label: str,
    kind: str = "electric",
    installed_on: date | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="heater code")
    points_label = require_text(points_label, what="points label", max_len=80)
    kind = require_choice(kind, HEATER_KINDS, "heater kind")
    at = _now(at)
    installed_on = installed_on or at.date()
    if installed_on > at.date():
        raise ValidationError("a heater cannot be installed in the future")
    with store.write():
        station = get_station(store, station_ref)
        heater_id = _insert(
            store,
            "INSERT INTO winter_heaters (code, station_id, points_label,"
            " kind, installed_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                station["id"],
                points_label,
                kind,
                installed_on.isoformat(),
                notes.strip()[:500],
                now_iso(),
            ),
            f"points heater code already exists: {code}",
        )
        store.audit(
            actor,
            "winter.heater_add",
            "winter_heater",
            heater_id,
            {"code": code, "station": station["code"]},
        )
        return _heater_view(store, get_heater(store, heater_id), at)


def _open_fault(
    store: Store,
    heater: dict[str, Any],
    *,
    reported_by_id: int,
    fault_kind: str,
    severity: str,
    at: datetime,
) -> int:
    code = next_code(store, "winter_heater_faults", "WHFT")
    fault_id = store.execute(
        "INSERT INTO winter_heater_faults (code, heater_id, reported_at,"
        " reported_by_id, fault_kind, severity, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            heater["id"],
            format_moment(at),
            reported_by_id,
            fault_kind,
            severity,
            now_iso(),
        ),
    )
    store.execute(
        "UPDATE winter_heaters SET status = 'faulty' WHERE id = ?",
        (heater["id"],),
    )
    return fault_id


def record_heater_test(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    tester_ref: Ref,
    result: str,
    rail_temp_c_x10: int | None = None,
    findings: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Test a heater; a failure opens a fault in the same breath."""
    actor = require_actor(actor)
    result = require_choice(result, ("pass", "fail"), "test result")
    if rail_temp_c_x10 is not None:
        rail_temp_c_x10 = _temp(rail_temp_c_x10, "rail temperature")
    findings = findings.strip()
    if result == "fail" and not findings:
        raise ValidationError("a failed heater test records its findings")
    at = _now(at)
    with store.write():
        heater = get_heater(store, ref)
        if heater["status"] == "decommissioned":
            raise ConflictError(f"heater {heater['code']} is decommissioned")
        tester = get_person(store, tester_ref)
        _require_any_competency(store, tester, HEATER_TESTER_ROLES, at.date())
        code = next_code(store, "winter_heater_tests", "WHTS")
        test_id = store.execute(
            "INSERT INTO winter_heater_tests (code, heater_id, tested_at,"
            " tester_id, result, rail_temp_c_x10, findings, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                heater["id"],
                format_moment(at),
                tester["id"],
                result,
                rail_temp_c_x10,
                findings[:500],
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE winter_heaters SET last_test_at = ?,"
            " last_test_result = ? WHERE id = ?",
            (format_moment(at), result, heater["id"]),
        )
        fault_code = None
        if result == "fail":
            open_fault = store.one(
                "SELECT code FROM winter_heater_faults WHERE heater_id = ?"
                " AND status IN ('open', 'manual_clearing') ORDER BY id",
                (heater["id"],),
            )
            if open_fault is None:
                fault_id = _open_fault(
                    store,
                    heater,
                    reported_by_id=int(tester["id"]),
                    fault_kind="no_heat",
                    severity="major",
                    at=at,
                )
                fault_code = get_heater_fault(store, fault_id)["code"]
            else:
                fault_code = open_fault["code"]
        elif heater["status"] == "faulty":
            raise ConflictError(
                f"heater {heater['code']} has an open fault; repair it"
                " before a passing test can return it to working"
            )
        store.audit(
            actor,
            "winter.heater_test",
            "winter_heater_test",
            test_id,
            {"code": code, "heater": heater["code"], "result": result},
        )
        view = _heater_view(store, get_heater(store, int(heater["id"])), at)
        view["test"] = code
        view["test_result"] = result
        view["fault"] = fault_code
        return view


def report_heater_fault(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reported_by_ref: Ref,
    fault_kind: str,
    severity: str = "major",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    fault_kind = require_choice(fault_kind, HEATER_FAULT_KINDS, "fault kind")
    severity = require_choice(severity, SEVERITIES, "severity")
    at = _now(at)
    with store.write():
        heater = get_heater(store, ref)
        if heater["status"] == "decommissioned":
            raise ConflictError(f"heater {heater['code']} is decommissioned")
        reporter = get_person(store, reported_by_ref)
        require_active_person(reporter, "fault reporting")
        existing = store.one(
            "SELECT code FROM winter_heater_faults WHERE heater_id = ?"
            " AND status IN ('open', 'manual_clearing') ORDER BY id",
            (heater["id"],),
        )
        if existing is not None:
            raise ConflictError(
                f"heater {heater['code']} already has open fault"
                f" {existing['code']}; work that fault, do not open another"
            )
        fault_id = _open_fault(
            store,
            heater,
            reported_by_id=int(reporter["id"]),
            fault_kind=fault_kind,
            severity=severity,
            at=at,
        )
        store.audit(
            actor,
            "winter.heater_fault",
            "winter_heater_fault",
            fault_id,
            {"heater": heater["code"], "fault_kind": fault_kind},
        )
        return _heater_fault_view(store, get_heater_fault(store, fault_id))


def manual_clear_heater(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record hands clearing snow from points whose heater failed.

    Manual clearing keeps trains moving over a fault; it does
    not repair it, and the fault stays open -- and keeps
    blocking readiness -- until a repair is booked.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        fault = get_heater_fault(store, ref)
        if fault["status"] not in ("open", "manual_clearing"):
            raise TransitionError(f"heater fault {fault['code']} is {fault['status']}")
        if at < _moment(fault["reported_at"]):
            raise ValidationError("manual clearing precedes the fault report")
        by = get_person(store, by_ref)
        require_active_person(by, "manual clearing")
        store.execute(
            "UPDATE winter_heater_faults SET status = 'manual_clearing',"
            " manual_clearings = manual_clearings + 1,"
            " manual_cleared_at = ?, manual_cleared_by_id = ? WHERE id = ?",
            (format_moment(at), by["id"], fault["id"]),
        )
        store.audit(
            actor,
            "winter.heater_manual_clear",
            "winter_heater_fault",
            int(fault["id"]),
            {"code": fault["code"], "clearings": int(fault["manual_clearings"]) + 1},
        )
        return _heater_fault_view(store, get_heater_fault(store, int(fault["id"])))


def repair_heater_fault(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    repair_notes: str,
    cost_cents: int = 0,
    isolate: bool = False,
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    repair_notes = require_text(repair_notes, what="repair notes", max_len=500)
    cost_cents = _cost(cost_cents)
    at = _now(at)
    with store.write():
        fault = get_heater_fault(store, ref)
        if fault["status"] not in ("open", "manual_clearing"):
            raise TransitionError(f"heater fault {fault['code']} is {fault['status']}")
        if at < _moment(fault["reported_at"]):
            raise ValidationError("repair precedes the fault report")
        by = get_person(store, by_ref)
        _require_any_competency(store, by, HEATER_REPAIR_ROLES, at.date())
        if isolate:
            store.execute(
                "UPDATE winter_heater_faults SET status = 'isolated',"
                " repair_notes = ?, cost_cents = ? WHERE id = ?",
                (repair_notes, cost_cents, fault["id"]),
            )
            store.execute(
                "UPDATE winter_heaters SET status = 'isolated' WHERE id = ?",
                (fault["heater_id"],),
            )
        else:
            store.execute(
                "UPDATE winter_heater_faults SET status = 'repaired',"
                " repaired_at = ?, repaired_by_id = ?, repair_notes = ?,"
                " cost_cents = ? WHERE id = ?",
                (format_moment(at), by["id"], repair_notes, cost_cents, fault["id"]),
            )
            store.execute(
                "UPDATE winter_heaters SET status = 'working' WHERE id = ?",
                (fault["heater_id"],),
            )
        store.audit(
            actor,
            "winter.heater_repair",
            "winter_heater_fault",
            int(fault["id"]),
            {"code": fault["code"], "isolated": isolate},
        )
        return _heater_fault_view(store, get_heater_fault(store, int(fault["id"])))


def list_heaters(
    store: Store, *, status: str | None = None, at: datetime | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in HEATER_STATUSES:
        raise ValidationError(f"unknown heater status: {status!r}")
    at = _now(at)
    sql = "SELECT * FROM winter_heaters"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY code"
    return [_heater_view(store, r, at) for r in store.all(sql, params)]


def show_heater(
    store: Store, ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    return _heater_view(store, get_heater(store, ref), _now(at))


def list_heater_faults(
    store: Store, *, open_only: bool = False
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM winter_heater_faults"
    if open_only:
        sql += " WHERE status IN ('open', 'manual_clearing')"
    sql += " ORDER BY reported_at, code"
    return [_heater_fault_view(store, r) for r in store.all(sql)]


# ------------------------------------------------------------------
# Water points: freezing columns, pipes and tanks.
# ------------------------------------------------------------------


def add_water_point(
    store: Store,
    actor: str | None,
    *,
    code: str,
    station_ref: Ref,
    kind: str,
    location: str,
    lagged: bool = False,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="water point code")
    kind = require_choice(kind, WATER_KINDS, "water point kind")
    location = require_text(location, what="location", max_len=120)
    with store.write():
        station = get_station(store, station_ref)
        point_id = _insert(
            store,
            "INSERT INTO winter_water_points (code, station_id, kind,"
            " location, lagged, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                station["id"],
                kind,
                location,
                int(lagged),
                notes.strip()[:500],
                now_iso(),
            ),
            f"water point code already exists: {code}",
        )
        store.audit(
            actor,
            "winter.water_point_add",
            "winter_water_point",
            point_id,
            {"code": code, "kind": kind},
        )
        return _water_point_view(store, get_water_point(store, point_id))


def report_freeze(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reported_by_ref: Ref,
    temp_c_x10: int,
    severity: str = "major",
    burst: bool = False,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    temp_c_x10 = require_int_range(
        temp_c_x10, what="temperature (tenths of a degree)", low=-300, high=100
    )
    if temp_c_x10 > 20:
        raise ValidationError(
            f"a freeze at {format_temp(temp_c_x10)} is not a freeze;"
            " check the thermometer reading"
        )
    severity = require_choice(severity, SEVERITIES, "severity")
    if burst and severity == "minor":
        raise ValidationError("a burst pipe is at least a major freeze")
    at = _now(at)
    with store.write():
        point = get_water_point(store, ref)
        if point["status"] in ("frozen", "thawing"):
            raise ConflictError(
                f"water point {point['code']} is already {point['status']}"
            )
        if point["status"] == "isolated":
            raise ConflictError(f"water point {point['code']} is isolated")
        reporter = get_person(store, reported_by_ref)
        require_active_person(reporter, "freeze reporting")
        code = next_code(store, "winter_freeze_events", "WFRZ")
        freeze_id = store.execute(
            "INSERT INTO winter_freeze_events (code, water_point_id,"
            " reported_at, reported_by_id, temp_c_x10, severity, burst,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                point["id"],
                format_moment(at),
                reporter["id"],
                temp_c_x10,
                severity,
                int(burst),
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE winter_water_points SET status = 'frozen',"
            " last_checked_at = ? WHERE id = ?",
            (format_moment(at), point["id"]),
        )
        store.audit(
            actor,
            "winter.freeze_report",
            "winter_freeze_event",
            freeze_id,
            {"code": code, "water_point": point["code"]},
        )
        return _freeze_view(store, get_freeze(store, freeze_id))


def update_freeze(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    by_ref: Ref,
    thaw_method: str = "",
    cost_cents: int = 0,
    lagged: bool | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Work a freeze: thawing, restored to service, or isolated."""
    actor = require_actor(actor)
    status = require_choice(status, ("thawing", "restored", "isolated"), "status")
    if thaw_method:
        thaw_method = require_choice(thaw_method, THAW_METHODS, "thaw method")
    if status in ("thawing", "restored") and not thaw_method:
        raise ValidationError(f"a freeze marked {status} names its thaw method")
    cost_cents = _cost(cost_cents)
    at = _now(at)
    with store.write():
        freeze = get_freeze(store, ref)
        allowed = {
            "frozen": ("thawing", "isolated"),
            "thawing": ("restored", "isolated"),
            "restored": (),
            "isolated": (),
        }
        check_transition("freeze event", str(freeze["status"]), status, allowed)
        if at < _moment(freeze["reported_at"]):
            raise ValidationError("freeze work precedes the freeze report")
        by = get_person(store, by_ref)
        require_active_person(by, "thawing work")
        if status == "restored" and freeze["burst"] and thaw_method != "lagging_repair":
            raise ConflictError(
                "a burst pipe is restored by repair, not by thawing alone"
            )
        if status == "thawing":
            store.execute(
                "UPDATE winter_freeze_events SET status = 'thawing',"
                " thaw_method = ? WHERE id = ?",
                (thaw_method, freeze["id"]),
            )
            store.execute(
                "UPDATE winter_water_points SET status = 'thawing',"
                " last_checked_at = ? WHERE id = ?",
                (format_moment(at), freeze["water_point_id"]),
            )
        elif status == "restored":
            store.execute(
                "UPDATE winter_freeze_events SET status = 'restored',"
                " thaw_method = ?, restored_at = ?, restored_by_id = ?,"
                " cost_cents = ? WHERE id = ?",
                (thaw_method, format_moment(at), by["id"], cost_cents, freeze["id"]),
            )
            if lagged is None:
                store.execute(
                    "UPDATE winter_water_points SET status = 'in_service',"
                    " last_checked_at = ? WHERE id = ?",
                    (format_moment(at), freeze["water_point_id"]),
                )
            else:
                store.execute(
                    "UPDATE winter_water_points SET status = 'in_service',"
                    " lagged = ?, last_checked_at = ? WHERE id = ?",
                    (int(lagged), format_moment(at), freeze["water_point_id"]),
                )
        else:
            store.execute(
                "UPDATE winter_freeze_events SET status = 'isolated',"
                " cost_cents = ? WHERE id = ?",
                (cost_cents, freeze["id"]),
            )
            store.execute(
                "UPDATE winter_water_points SET status = 'isolated',"
                " last_checked_at = ? WHERE id = ?",
                (format_moment(at), freeze["water_point_id"]),
            )
        store.audit(
            actor,
            "winter.freeze_update",
            "winter_freeze_event",
            int(freeze["id"]),
            {"code": freeze["code"], "status": status},
        )
        return _freeze_view(store, get_freeze(store, int(freeze["id"])))


def list_water_points(
    store: Store, *, status: str | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in (
        "in_service",
        "frozen",
        "thawing",
        "isolated",
    ):
        raise ValidationError(f"unknown water point status: {status!r}")
    sql = "SELECT * FROM winter_water_points"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY code"
    return [_water_point_view(store, r) for r in store.all(sql, params)]


def show_water_point(store: Store, ref: Ref) -> dict[str, Any]:
    return _water_point_view(store, get_water_point(store, ref))


# ------------------------------------------------------------------
# De-icer stores and the movement ledger.
# ------------------------------------------------------------------


def add_deicer_store(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    station_ref: Ref,
    keeper_ref: Ref,
    material: str = "rock_salt",
    min_level: int = 500,
    capacity: int = 10000,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="de-icer store code")
    name = require_text(name, what="store name", max_len=120)
    material = require_choice(material, MATERIALS, "material")
    unit = "litre" if material == "deicer_fluid" else "kg"
    min_level = require_int_range(min_level, what="minimum level", low=0, high=1000000)
    capacity = require_int_range(capacity, what="capacity", low=1, high=10000000)
    if min_level > capacity:
        raise ValidationError("minimum level exceeds capacity")
    at = _now(at)
    with store.write():
        station = get_station(store, station_ref)
        keeper = get_person(store, keeper_ref)
        _require_any_competency(store, keeper, KEEPER_ROLES, at.date())
        store_id = _insert(
            store,
            "INSERT INTO winter_deicer_stores (code, name, station_id,"
            " keeper_id, material, unit, min_level, capacity, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                station["id"],
                keeper["id"],
                material,
                unit,
                min_level,
                capacity,
                notes.strip()[:500],
                now_iso(),
            ),
            f"de-icer store code already exists: {code}",
        )
        store.audit(
            actor,
            "winter.deicer_store_add",
            "winter_deicer_store",
            store_id,
            {"code": code, "material": material},
        )
        return _deicer_store_view(store, get_deicer_store(store, store_id))


def set_deicer_store_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    by_ref: Ref,
    reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    status = require_choice(status, ("active", "closed"), "store status")
    at = _now(at)
    with store.write():
        row = get_deicer_store(store, ref)
        if row["status"] == status:
            raise TransitionError(f"de-icer store is already {status}")
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        if status == "closed":
            reason = require_text(reason, what="close reason", max_len=300)
            held = deicer_balance(store, int(row["id"]))
            if held:
                raise ConflictError(
                    f"{row['code']} still holds {held}{row['unit']};"
                    " issue, transfer or spoil it before closing"
                )
            store.execute(
                "UPDATE winter_deicer_stores SET status = 'closed',"
                " closed_at = ?, close_reason = ? WHERE id = ?",
                (format_moment(at), reason, row["id"]),
            )
        else:
            store.execute(
                "UPDATE winter_deicer_stores SET status = 'active',"
                " closed_at = NULL, close_reason = '' WHERE id = ?",
                (row["id"],),
            )
        store.audit(
            actor,
            "winter.deicer_store_status",
            "winter_deicer_store",
            int(row["id"]),
            {"code": row["code"], "status": status},
        )
        return _deicer_store_view(store, get_deicer_store(store, int(row["id"])))


def _quantity(value: int) -> int:
    return require_int_range(value, what="quantity", low=1, high=1000000)


def _deicer_move(
    store: Store,
    actor: str,
    ref: Ref,
    kind: str,
    *,
    quantity: int,
    by_ref: Ref,
    at: datetime,
    unit_cost_cents: int = 0,
    reason: str = "",
    section_ref: Ref | None = None,
    station_ref: Ref | None = None,
) -> dict[str, Any]:
    """One ledger movement with its balance rule checked inside."""
    quantity = _quantity(quantity)
    unit_cost_cents = _cost(unit_cost_cents, "unit cost")
    if kind in ("spoilage",) and not reason.strip():
        raise ValidationError(f"a {kind} movement records its reason")
    if section_ref is not None and station_ref is not None:
        raise ValidationError("de-icer is issued to a section or a station")
    with store.write():
        row = get_deicer_store(store, ref)
        _require_deicer_open(row)
        by = get_person(store, by_ref)
        require_active_person(by, "de-icer handling")
        if kind in ("receipt", "return"):
            _check_capacity(store, row, quantity)
        else:
            _check_stock(store, row, quantity)
        section_id = get_section(store, section_ref)["id"] if section_ref else None
        station_id = get_station(store, station_ref)["id"] if station_ref else None
        movement_id = _record_movement(
            store,
            store_id=int(row["id"]),
            kind=kind,
            quantity=quantity,
            at=at,
            by_id=int(by["id"]),
            section_id=section_id,
            station_id=station_id,
            unit_cost_cents=unit_cost_cents,
            reason=reason,
        )
        store.audit(
            actor,
            f"winter.deicer_{kind}",
            "winter_deicer_movement",
            movement_id,
            {"store": row["code"], "quantity": quantity},
        )
        view = _deicer_store_view(store, get_deicer_store(store, int(row["id"])))
        view["movement"] = get_record(
            store, "winter_deicer_movements", movement_id, "movement"
        )["code"]
        return view


def receive_deicer(
    store: Store, actor: str | None, ref: Ref, **kw: Any
) -> dict[str, Any]:
    return _deicer_move(
        store, require_actor(actor), ref, "receipt", at=_now(kw.pop("at", None)), **kw
    )


def issue_deicer(
    store: Store, actor: str | None, ref: Ref, **kw: Any
) -> dict[str, Any]:
    return _deicer_move(
        store, require_actor(actor), ref, "issue", at=_now(kw.pop("at", None)), **kw
    )


def return_deicer(
    store: Store, actor: str | None, ref: Ref, **kw: Any
) -> dict[str, Any]:
    return _deicer_move(
        store, require_actor(actor), ref, "return", at=_now(kw.pop("at", None)), **kw
    )


def spoil_deicer(
    store: Store, actor: str | None, ref: Ref, **kw: Any
) -> dict[str, Any]:
    return _deicer_move(
        store, require_actor(actor), ref, "spoilage", at=_now(kw.pop("at", None)), **kw
    )


def transfer_deicer(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    to_ref: Ref,
    quantity: int,
    by_ref: Ref,
    reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    quantity = _quantity(quantity)
    at = _now(at)
    with store.write():
        source = get_deicer_store(store, ref)
        dest = get_deicer_store(store, to_ref)
        if source["id"] == dest["id"]:
            raise ValidationError("a transfer needs two different stores")
        _require_deicer_open(source)
        _require_deicer_open(dest)
        if source["material"] != dest["material"]:
            raise ConflictError(
                f"{source['code']} holds {source['material']} and"
                f" {dest['code']} holds {dest['material']}; unlike"
                " materials do not transfer into one another"
            )
        by = get_person(store, by_ref)
        require_active_person(by, "de-icer handling")
        _check_stock(store, source, quantity)
        _check_capacity(store, dest, quantity)
        out_id = _record_movement(
            store,
            store_id=int(source["id"]),
            kind="transfer_out",
            quantity=quantity,
            at=at,
            by_id=int(by["id"]),
            other_store_id=int(dest["id"]),
            reason=reason,
        )
        _record_movement(
            store,
            store_id=int(dest["id"]),
            kind="transfer_in",
            quantity=quantity,
            at=at,
            by_id=int(by["id"]),
            other_store_id=int(source["id"]),
            reason=reason,
        )
        store.audit(
            actor,
            "winter.deicer_transfer",
            "winter_deicer_movement",
            out_id,
            {"from": source["code"], "to": dest["code"], "quantity": quantity},
        )
        view = _deicer_store_view(store, get_deicer_store(store, int(dest["id"])))
        view["from_store"] = source["code"]
        view["from_balance"] = deicer_balance(store, int(source["id"]))
        return view


def stocktake_deicer(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    counted: int,
    by_ref: Ref,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Count the pile; the ledger adjusts by exactly the difference."""
    actor = require_actor(actor)
    counted = require_int_range(counted, what="counted quantity", low=0, high=10000000)
    reason = require_text(reason, what="stocktake reason", max_len=300)
    at = _now(at)
    with store.write():
        row = get_deicer_store(store, ref)
        _require_deicer_open(row)
        if counted > int(row["capacity"]):
            raise ConflictError(
                f"counted {counted}{row['unit']} exceeds {row['code']}"
                f" capacity {row['capacity']}{row['unit']}"
            )
        by = get_person(store, by_ref)
        require_active_person(by, "stocktaking")
        expected = deicer_balance(store, int(row["id"]))
        discrepancy = counted - expected
        movement_code = None
        if discrepancy:
            movement_id = _record_movement(
                store,
                store_id=int(row["id"]),
                kind="stocktake_adjustment",
                quantity=abs(discrepancy),
                delta=discrepancy,
                at=at,
                by_id=int(by["id"]),
                reason=reason,
            )
            movement_code = get_record(
                store, "winter_deicer_movements", movement_id, "movement"
            )["code"]
        store.audit(
            actor,
            "winter.deicer_stocktake",
            "winter_deicer_store",
            int(row["id"]),
            {"code": row["code"], "expected": expected, "counted": counted},
        )
        view = _deicer_store_view(store, get_deicer_store(store, int(row["id"])))
        view["expected"] = expected
        view["counted"] = counted
        view["discrepancy"] = discrepancy
        view["movement"] = movement_code
        return view


def list_deicer_stores(
    store: Store, *, status: str | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in ("active", "closed"):
        raise ValidationError(f"unknown store status: {status!r}")
    sql = "SELECT * FROM winter_deicer_stores"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    return [
        _deicer_store_view(store, r) for r in store.all(sql + " ORDER BY code", params)
    ]


def show_deicer_store(store: Store, ref: Ref) -> dict[str, Any]:
    return _deicer_store_view(store, get_deicer_store(store, ref))


def list_deicer_movements(
    store: Store, *, store_ref: Ref | None = None, kind: str | None = None
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM winter_deicer_movements WHERE 1 = 1"
    params: list[Any] = []
    if store_ref is not None:
        sql += " AND store_id = ?"
        params.append(get_deicer_store(store, store_ref)["id"])
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    return [
        _movement_view(store, r)
        for r in store.all(sql + " ORDER BY at, id", tuple(params))
    ]


def low_stock(store: Store) -> dict[str, Any]:
    rows = [v for v in list_deicer_stores(store, status="active") if v["low_stock"]]
    return {"low_stock": rows, "count": len(rows)}


# ------------------------------------------------------------------
# Forecasts and standby rosters.
# ------------------------------------------------------------------


def record_forecast(
    store: Store,
    actor: str | None,
    *,
    source: str,
    valid_from: datetime,
    valid_to: datetime,
    min_temp_c_x10: int,
    snow_mm: int = 0,
    ice_risk: str = "low",
    wind_kmh: int = 0,
    plan_ref: Ref | None = None,
    recorded_by_ref: Ref,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    source = require_text(source, what="forecast source", max_len=120)
    min_temp_c_x10 = _temp(min_temp_c_x10, "minimum temperature")
    snow_mm = _depth(snow_mm, "forecast snowfall")
    ice_risk = require_choice(ice_risk, ICE_RISKS, "ice risk")
    wind_kmh = require_int_range(wind_kmh, what="wind", low=0, high=250)
    at = _now(at)
    if valid_to <= valid_from:
        raise ValidationError("a forecast must be valid to after it is valid from")
    if valid_from < at:
        raise ValidationError("a forecast cannot be valid from before it is issued")
    with store.write():
        recorder = get_person(store, recorded_by_ref)
        _require_any_competency(store, recorder, FORECAST_ROLES, at.date())
        plan_id = get_plan(store, plan_ref)["id"] if plan_ref else None
        code = next_code(store, "winter_forecasts", "WFC")
        forecast_id = store.execute(
            "INSERT INTO winter_forecasts (code, plan_id, source, issued_at,"
            " valid_from, valid_to, min_temp_c_x10, snow_mm, ice_risk,"
            " wind_kmh, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                plan_id,
                source,
                format_moment(at),
                format_moment(valid_from),
                format_moment(valid_to),
                min_temp_c_x10,
                snow_mm,
                ice_risk,
                wind_kmh,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "winter.forecast_record",
            "winter_forecast",
            forecast_id,
            {"code": code, "snow_mm": snow_mm},
        )
        return _forecast_view(store, get_forecast(store, forecast_id), at)


def supersede_forecast(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_forecast_ref: Ref,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """A newer forecast replaces an older one, releasing its standby."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        old = get_forecast(store, ref)
        new = get_forecast(store, by_forecast_ref)
        if old["id"] == new["id"]:
            raise ValidationError("a forecast cannot supersede itself")
        if old["status"] != "issued":
            raise TransitionError(f"forecast {old['code']} is {old['status']}")
        if new["status"] != "issued":
            raise ConflictError(f"forecast {new['code']} is {new['status']}")
        if _moment(new["issued_at"]) < _moment(old["issued_at"]):
            raise ValidationError("the superseding forecast is the older one")
        by = get_person(store, by_ref)
        _require_any_competency(store, by, FORECAST_ROLES, at.date())
        store.execute(
            "UPDATE winter_forecasts SET status = 'superseded',"
            " superseded_by_id = ? WHERE id = ?",
            (new["id"], old["id"]),
        )
        store.audit(
            actor,
            "winter.forecast_supersede",
            "winter_forecast",
            int(old["id"]),
            {"code": old["code"], "by": new["code"]},
        )
        return _forecast_view(store, get_forecast(store, int(old["id"])), at)


def list_forecasts(
    store: Store, *, status: str | None = None, at: datetime | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in ("issued", "superseded", "expired"):
        raise ValidationError(f"unknown forecast status: {status!r}")
    at = _now(at)
    sql = "SELECT * FROM winter_forecasts"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    return [
        _forecast_view(store, r, at)
        for r in store.all(sql + " ORDER BY issued_at, code", params)
    ]


def show_forecast(
    store: Store, ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    return _forecast_view(store, get_forecast(store, ref), _now(at))


def add_standby(
    store: Store,
    actor: str | None,
    *,
    plan_ref: Ref,
    forecast_ref: Ref,
    station_ref: Ref,
    coordinator_ref: Ref,
    starts_at: datetime,
    ends_at: datetime,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Roster standby against a forecast that actually triggers it."""
    actor = require_actor(actor)
    at = _now(at)
    if ends_at <= starts_at:
        raise ValidationError("standby must end after it starts")
    if ends_at - starts_at > timedelta(hours=MAX_STANDBY_HOURS):
        raise ValidationError(
            f"one standby stretch is at most {MAX_STANDBY_HOURS} hours;"
            " roster a relief instead"
        )
    with store.write():
        plan = get_plan(store, plan_ref)
        if plan["status"] not in ("ready", "active"):
            raise ConflictError(
                f"plan {plan['code']} is {plan['status']}; standby is"
                " rostered under a ready or active plan"
            )
        forecast = get_forecast(store, forecast_ref)
        if forecast["status"] != "issued":
            raise ConflictError(f"forecast {forecast['code']} is {forecast['status']}")
        trigger = forecast_trigger(forecast, plan)
        if not trigger["triggered"]:
            raise ConflictError(
                f"forecast {forecast['code']} does not cross the standby"
                " trigger; crew are not called out for ordinary cold"
            )
        if starts_at < _moment(forecast["valid_from"]) - timedelta(hours=12):
            raise ValidationError("standby starts long before the forecast bites")
        if ends_at > _moment(forecast["valid_to"]) + timedelta(hours=12):
            raise ValidationError("standby ends long after the forecast expires")
        station = get_station(store, station_ref)
        coordinator = get_person(store, coordinator_ref)
        _require_any_competency(store, coordinator, COORDINATOR_ROLES, starts_at.date())
        code = next_code(store, "winter_standby", "WSTB")
        standby_id = store.execute(
            "INSERT INTO winter_standby (code, plan_id, forecast_id,"
            " station_id, coordinator_id, starts_at, ends_at, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                plan["id"],
                forecast["id"],
                station["id"],
                coordinator["id"],
                format_moment(starts_at),
                format_moment(ends_at),
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "winter.standby_add",
            "winter_standby",
            standby_id,
            {"code": code, "forecast": forecast["code"]},
        )
        return _standby_view(store, get_standby(store, standby_id))


def add_standby_crew(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    person_ref: Ref,
    role: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    role = require_choice(role, STANDBY_ROLES, "standby role")
    at = _now(at)
    with store.write():
        standby = get_standby(store, ref)
        if standby["status"] not in ("rostered", "confirmed"):
            raise ConflictError(f"standby {standby['code']} is {standby['status']}")
        person = get_person(store, person_ref)
        require_competency(store, person, role, _moment(standby["starts_at"]).date())
        clash = store.one(
            "SELECT s.code AS code FROM winter_standby_crew c"
            " JOIN winter_standby s ON s.id = c.standby_id"
            " WHERE c.person_id = ? AND c.status != 'unavailable'"
            " AND s.status IN ('rostered', 'confirmed')"
            " AND s.starts_at < ? AND s.ends_at > ? ORDER BY s.code",
            (person["id"], standby["ends_at"], standby["starts_at"]),
        )
        if clash is not None:
            raise ConflictError(
                f"{person['code']} is already on standby {clash['code']}"
                " over that window; nobody stands by in two places"
            )
        crew_id = _insert(
            store,
            "INSERT INTO winter_standby_crew (standby_id, person_id, role,"
            " created_at) VALUES (?, ?, ?, ?)",
            (standby["id"], person["id"], role, now_iso()),
            f"{person['code']} is already rostered on {standby['code']}",
        )
        store.audit(
            actor,
            "winter.standby_crew_add",
            "winter_standby",
            int(standby["id"]),
            {"person": person["code"], "role": role},
        )
        del crew_id
        return _standby_view(store, get_standby(store, int(standby["id"])))


def set_standby_crew(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    person_ref: Ref,
    status: str,
    minutes_worked: int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Confirm, call out, mark unavailable, or stand down one person."""
    actor = require_actor(actor)
    status = require_choice(
        status, ("confirmed", "unavailable", "stood_down", "called"), "crew status"
    )
    if minutes_worked is not None:
        minutes_worked = require_int_range(
            minutes_worked, what="minutes worked", low=0, high=10080
        )
    at = _now(at)
    with store.write():
        standby = get_standby(store, ref)
        person = get_person(store, person_ref)
        row = store.one(
            "SELECT * FROM winter_standby_crew WHERE standby_id = ?"
            " AND person_id = ?",
            (standby["id"], person["id"]),
        )
        if row is None:
            raise ValidationError(
                f"{person['code']} is not rostered on {standby['code']}"
            )
        if status == "called":
            if row["status"] == "unavailable":
                raise ConflictError(f"{person['code']} is unavailable")
            store.execute(
                "UPDATE winter_standby_crew SET called_at = ?,"
                " reported_at = ? WHERE id = ?",
                (format_moment(at), format_moment(at), row["id"]),
            )
        else:
            store.execute(
                "UPDATE winter_standby_crew SET status = ?,"
                " minutes_worked = COALESCE(?, minutes_worked) WHERE id = ?",
                (status, minutes_worked, row["id"]),
            )
        # A roster with every named person confirmed is itself
        # confirmed; one unavailable hand drops it back.
        crew = store.all(
            "SELECT status FROM winter_standby_crew WHERE standby_id = ?",
            (standby["id"],),
        )
        if crew and all(c["status"] == "confirmed" for c in crew):
            store.execute(
                "UPDATE winter_standby SET status = 'confirmed' WHERE id = ?"
                " AND status = 'rostered'",
                (standby["id"],),
            )
        elif standby["status"] == "confirmed":
            store.execute(
                "UPDATE winter_standby SET status = 'rostered' WHERE id = ?",
                (standby["id"],),
            )
        store.audit(
            actor,
            "winter.standby_crew_set",
            "winter_standby",
            int(standby["id"]),
            {"person": person["code"], "status": status},
        )
        return _standby_view(store, get_standby(store, int(standby["id"])))


def stand_down_standby(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    reason: str,
    cancel: bool = False,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Stand a roster down -- never while its trigger is still live."""
    actor = require_actor(actor)
    reason = require_text(reason, what="stand-down reason", max_len=300)
    at = _now(at)
    with store.write():
        standby = get_standby(store, ref)
        if standby["status"] not in ("rostered", "confirmed"):
            raise TransitionError(f"standby {standby['code']} is {standby['status']}")
        by = get_person(store, by_ref)
        _require_any_competency(store, by, COORDINATOR_ROLES, at.date())
        forecast = get_forecast(store, int(standby["forecast_id"]))
        plan = get_plan(store, int(standby["plan_id"]))
        trigger = forecast_trigger(forecast, plan)
        live = (
            forecast["status"] == "issued"
            and trigger["triggered"]
            and _moment(forecast["valid_from"]) <= at <= _moment(forecast["valid_to"])
            and at < _moment(standby["ends_at"])
        )
        if live and not cancel:
            raise ConflictError(
                f"forecast {forecast['code']} trigger is still active"
                f" until {forecast['valid_to']}; standby {standby['code']}"
                " cannot be stood down into the weather it was"
                " rostered for (supersede the forecast first)"
            )
        status = "cancelled" if cancel else "stood_down"
        store.execute(
            "UPDATE winter_standby SET status = ?, stood_down_at = ?,"
            " stood_down_by_id = ?, stand_down_reason = ? WHERE id = ?",
            (status, format_moment(at), by["id"], reason, standby["id"]),
        )
        store.execute(
            "UPDATE winter_standby_crew SET status = 'stood_down'"
            " WHERE standby_id = ? AND status != 'unavailable'",
            (standby["id"],),
        )
        store.audit(
            actor,
            "winter.standby_stand_down",
            "winter_standby",
            int(standby["id"]),
            {"code": standby["code"], "status": status},
        )
        return _standby_view(store, get_standby(store, int(standby["id"])))


def list_standby(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in (
        "rostered",
        "confirmed",
        "stood_down",
        "cancelled",
    ):
        raise ValidationError(f"unknown standby status: {status!r}")
    sql = "SELECT * FROM winter_standby"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    return [
        _standby_view(store, r)
        for r in store.all(sql + " ORDER BY starts_at, code", params)
    ]


def show_standby(store: Store, ref: Ref) -> dict[str, Any]:
    return _standby_view(store, get_standby(store, ref))


# ------------------------------------------------------------------
# Snow readings and clearance runs.
# ------------------------------------------------------------------


def record_snow_reading(
    store: Store,
    actor: str | None,
    *,
    measured_by_ref: Ref,
    depth_mm: int,
    station_ref: Ref | None = None,
    section_ref: Ref | None = None,
    drift_mm: int = 0,
    temp_c_x10: int | None = None,
    method: str = "probe",
    weather_ref: Ref | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    depth_mm = _depth(depth_mm)
    drift_mm = require_int_range(drift_mm, what="drift depth", low=0, high=10000)
    if drift_mm and drift_mm < depth_mm:
        raise ValidationError("a drift is at least as deep as the level snow")
    if temp_c_x10 is not None:
        temp_c_x10 = _temp(temp_c_x10)
    method = require_choice(method, READING_METHODS, "method")
    if (station_ref is None) == (section_ref is None):
        raise ValidationError("a reading is at a station or on a section")
    at = _now(at)
    with store.write():
        by = get_person(store, measured_by_ref)
        require_active_person(by, "snow measuring")
        station_id = get_station(store, station_ref)["id"] if station_ref else None
        section_id = get_section(store, section_ref)["id"] if section_ref else None
        weather_id = get_observation(store, weather_ref)["id"] if weather_ref else None
        code = next_code(store, "winter_snow_readings", "WSNW")
        reading_id = store.execute(
            "INSERT INTO winter_snow_readings (code, station_id, section_id,"
            " measured_at, measured_by_id, depth_mm, drift_mm, temp_c_x10,"
            " method, weather_observation_id, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                station_id,
                section_id,
                format_moment(at),
                by["id"],
                depth_mm,
                drift_mm,
                temp_c_x10,
                method,
                weather_id,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "winter.snow_reading",
            "winter_snow_reading",
            reading_id,
            {"code": code, "depth_mm": depth_mm},
        )
        return _reading_view(store, get_snow_reading(store, reading_id))


def list_snow_readings(
    store: Store,
    *,
    section_ref: Ref | None = None,
    station_ref: Ref | None = None,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM winter_snow_readings WHERE 1 = 1"
    params: list[Any] = []
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if station_ref is not None:
        sql += " AND station_id = ?"
        params.append(get_station(store, station_ref)["id"])
    return [
        _reading_view(store, r)
        for r in store.all(sql + " ORDER BY measured_at, id", tuple(params))
    ]


def _run_conflicts(
    store: Store,
    *,
    section_id: int,
    plough_id: int,
    driver_id: int,
    planned_at: datetime,
    exclude_id: int | None = None,
) -> None:
    """One plough, one driver, one section at a time."""
    rows = store.all(
        "SELECT * FROM winter_clearance_runs"
        " WHERE status IN ('planned', 'running') ORDER BY code"
    )
    for row in rows:
        if exclude_id is not None and int(row["id"]) == exclude_id:
            continue
        # Planned runs are taken to occupy the six hours from
        # their planned start; running runs occupy until done.
        start = _moment(row["started_at"] or row["planned_at"])
        end = start + timedelta(hours=6)
        if row["status"] == "running" or start <= planned_at < end:
            if int(row["plough_id"]) == plough_id:
                raise ConflictError(
                    f"plough is already committed to clearance run {row['code']}"
                )
            if int(row["driver_id"]) == driver_id:
                raise ConflictError(
                    f"driver is already committed to clearance run {row['code']}"
                )
            if int(row["section_id"]) == section_id and row["status"] == "running":
                raise ConflictError(
                    f"clearance run {row['code']} is already working" " that section"
                )


def plan_clearance_run(
    store: Store,
    actor: str | None,
    *,
    section_ref: Ref,
    plough_ref: Ref,
    driver_ref: Ref,
    planned_at: datetime,
    depth_before_mm: int | None = None,
    guard_ref: Ref | None = None,
    locomotive_ref: Ref | None = None,
    plan_ref: Ref | None = None,
    standby_ref: Ref | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Plan a plough run: serviceable plough, fit loco, competent crew.

    The depth before defaults to the latest reading on the
    section, so the run is planned against measured snow,
    and a plough is never sent into snow deeper than its
    blade can shift.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        section = get_section(store, section_ref)
        plough = get_plough(store, plough_ref)
        if plough["status"] != "serviceable":
            raise FitnessError(
                f"plough {plough['code']} is {plough['status']}; only a"
                " serviceable plough clears snow"
            )
        if parse_stored_date(plough["exam_due_on"]) < planned_at.date():
            raise FitnessError(
                f"plough {plough['code']} blade exam expires"
                f" {plough['exam_due_on']}, before the run"
            )
        if depth_before_mm is None:
            reading = latest_section_reading(store, int(section["id"]))
            if reading is None:
                raise ValidationError(
                    f"no snow reading on section {section['code']};"
                    " measure the depth or state it"
                )
            depth_before_mm = int(reading["depth_mm"])
        depth_before_mm = _depth(depth_before_mm, "depth before")
        if depth_before_mm == 0:
            raise ConflictError("there is no snow to clear at 0mm")
        if depth_before_mm > int(plough["max_depth_mm"]):
            raise FitnessError(
                f"snow {depth_before_mm}mm is deeper than plough"
                f" {plough['code']} can shift ({plough['max_depth_mm']}mm);"
                " it would bury the blade, not clear the line"
            )
        driver = get_person(store, driver_ref)
        require_competency(store, driver, "driver", planned_at.date())
        guard_id = None
        if guard_ref is not None:
            guard = get_person(store, guard_ref)
            if guard["id"] == driver["id"]:
                raise ValidationError("driver and guard are different people")
            require_competency(store, guard, "guard", planned_at.date())
            guard_id = guard["id"]
        loco_id = None
        if locomotive_ref is not None:
            loco = get_locomotive(store, locomotive_ref)
            reasons = locomotive_fitness(loco, planned_at.date())
            if reasons:
                raise FitnessError(
                    f"locomotive {loco['number']} is not fit: " + "; ".join(reasons)
                )
            loco_id = loco["id"]
        elif plough["locomotive_id"] is not None:
            loco_id = int(plough["locomotive_id"])
            loco = get_locomotive(store, loco_id)
            reasons = locomotive_fitness(loco, planned_at.date())
            if reasons:
                raise FitnessError(
                    f"locomotive {loco['number']} is not fit: " + "; ".join(reasons)
                )
        plan_id = get_plan(store, plan_ref)["id"] if plan_ref else None
        standby_id = get_standby(store, standby_ref)["id"] if standby_ref else None
        _run_conflicts(
            store,
            section_id=int(section["id"]),
            plough_id=int(plough["id"]),
            driver_id=int(driver["id"]),
            planned_at=planned_at,
        )
        code = next_code(store, "winter_clearance_runs", "WRUN")
        run_id = store.execute(
            "INSERT INTO winter_clearance_runs (code, plan_id, section_id,"
            " plough_id, locomotive_id, driver_id, guard_id, standby_id,"
            " planned_at, depth_before_mm, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                plan_id,
                section["id"],
                plough["id"],
                loco_id,
                driver["id"],
                guard_id,
                standby_id,
                format_moment(planned_at),
                depth_before_mm,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "winter.clearance_plan",
            "winter_clearance_run",
            run_id,
            {"code": code, "section": section["code"]},
        )
        return _run_view(store, get_clearance_run(store, run_id))


def start_clearance_run(
    store: Store, actor: str | None, ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        run = get_clearance_run(store, ref)
        if run["status"] != "planned":
            raise TransitionError(f"clearance run {run['code']} is {run['status']}")
        if at < _moment(run["planned_at"]) - timedelta(hours=2):
            raise ValidationError("the run starts long before its planned time")
        plough = get_plough(store, int(run["plough_id"]))
        if plough["status"] != "serviceable":
            raise FitnessError(f"plough {plough['code']} is {plough['status']}")
        _run_conflicts(
            store,
            section_id=int(run["section_id"]),
            plough_id=int(run["plough_id"]),
            driver_id=int(run["driver_id"]),
            planned_at=at,
            exclude_id=int(run["id"]),
        )
        store.execute(
            "UPDATE winter_clearance_runs SET status = 'running',"
            " started_at = ? WHERE id = ?",
            (format_moment(at), run["id"]),
        )
        store.audit(
            actor,
            "winter.clearance_start",
            "winter_clearance_run",
            int(run["id"]),
            {"code": run["code"]},
        )
        return _run_view(store, get_clearance_run(store, int(run["id"])))


def complete_clearance_run(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    depth_after_mm: int,
    passes: int,
    result: str = "cleared",
    cost_cents: int = 0,
    deicer_store_ref: Ref | None = None,
    deicer_quantity: int = 0,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Finish a run: measured depth after, passes, de-icer drawn.

    ``cleared`` means the depth actually fell; a run that
    left the depth unchanged is ``failed`` or ``partial``,
    and the de-icer it spread leaves the ledger in this
    same transaction or the completion does not happen.
    """
    actor = require_actor(actor)
    depth_after_mm = _depth(depth_after_mm, "depth after")
    passes = require_int_range(passes, what="passes", low=1, high=50)
    result = require_choice(result, RUN_RESULTS, "run result")
    cost_cents = _cost(cost_cents)
    deicer_quantity = require_int_range(
        deicer_quantity, what="de-icer quantity", low=0, high=1000000
    )
    if (deicer_quantity > 0) != (deicer_store_ref is not None):
        raise ValidationError("de-icer quantity and store go together")
    at = _now(at)
    with store.write():
        run = get_clearance_run(store, ref)
        if run["status"] != "running":
            raise TransitionError(f"clearance run {run['code']} is {run['status']}")
        if at <= _moment(run["started_at"]):
            raise ValidationError("a run finishes after it starts")
        if depth_after_mm > int(run["depth_before_mm"]):
            raise ValidationError(
                "depth after exceeds depth before; if snow is still"
                " falling faster than the plough, the run has failed"
                " at the depth it left, not a deeper one"
            )
        if result == "cleared" and depth_after_mm >= int(run["depth_before_mm"]):
            raise ConflictError(
                "a cleared run leaves less snow than it found;"
                " record partial or failed instead"
            )
        by = get_person(store, by_ref)
        require_active_person(by, "clearance work")
        deicer_store_id = None
        if deicer_store_ref is not None:
            deicer = get_deicer_store(store, deicer_store_ref)
            _require_deicer_open(deicer)
            _check_stock(store, deicer, deicer_quantity)
            deicer_store_id = int(deicer["id"])
            _record_movement(
                store,
                store_id=deicer_store_id,
                kind="issue",
                quantity=deicer_quantity,
                at=at,
                by_id=int(by["id"]),
                run_id=int(run["id"]),
                section_id=int(run["section_id"]),
                reason=f"spread on clearance run {run['code']}",
            )
        store.execute(
            "UPDATE winter_clearance_runs SET status = 'completed',"
            " finished_at = ?, depth_after_mm = ?, passes = ?, result = ?,"
            " deicer_store_id = ?, deicer_quantity = ?, cost_cents = ?"
            " WHERE id = ?",
            (
                format_moment(at),
                depth_after_mm,
                passes,
                result,
                deicer_store_id,
                deicer_quantity,
                cost_cents,
                run["id"],
            ),
        )
        # The run's own measurement becomes the section's
        # freshest reading, which is what reopening consults.
        code = next_code(store, "winter_snow_readings", "WSNW")
        store.execute(
            "INSERT INTO winter_snow_readings (code, section_id,"
            " measured_at, measured_by_id, depth_mm, method, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, 'plough_report', ?, ?)",
            (
                code,
                run["section_id"],
                format_moment(at),
                by["id"],
                depth_after_mm,
                f"after clearance run {run['code']}",
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "winter.clearance_complete",
            "winter_clearance_run",
            int(run["id"]),
            {"code": run["code"], "result": result, "depth_after_mm": depth_after_mm},
        )
        return _run_view(store, get_clearance_run(store, int(run["id"])))


def abandon_clearance_run(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    cancel: bool = False,
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="abandon reason", max_len=300)
    at = _now(at)
    with store.write():
        run = get_clearance_run(store, ref)
        if cancel:
            if run["status"] != "planned":
                raise TransitionError(
                    f"only a planned run is cancelled; {run['code']}"
                    f" is {run['status']}"
                )
            store.execute(
                "UPDATE winter_clearance_runs SET status = 'cancelled',"
                " abandon_reason = ? WHERE id = ?",
                (reason, run["id"]),
            )
        else:
            if run["status"] != "running":
                raise TransitionError(
                    f"only a running run is abandoned; {run['code']}"
                    f" is {run['status']}"
                )
            if at <= _moment(run["started_at"]):
                raise ValidationError("a run is abandoned after it starts")
            store.execute(
                "UPDATE winter_clearance_runs SET status = 'abandoned',"
                " finished_at = ?, abandon_reason = ? WHERE id = ?",
                (format_moment(at), reason, run["id"]),
            )
        store.audit(
            actor,
            "winter.clearance_abandon",
            "winter_clearance_run",
            int(run["id"]),
            {"code": run["code"], "cancelled": cancel},
        )
        return _run_view(store, get_clearance_run(store, int(run["id"])))


def list_clearance_runs(
    store: Store, *, status: str | None = None, section_ref: Ref | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in (
        "planned",
        "running",
        "completed",
        "abandoned",
        "cancelled",
    ):
        raise ValidationError(f"unknown run status: {status!r}")
    sql = "SELECT * FROM winter_clearance_runs WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    return [
        _run_view(store, r)
        for r in store.all(sql + " ORDER BY planned_at, code", tuple(params))
    ]


def show_clearance_run(store: Store, ref: Ref) -> dict[str, Any]:
    return _run_view(store, get_clearance_run(store, ref))


# ------------------------------------------------------------------
# Icicle and ice inspections; suspensions and reopening.
# ------------------------------------------------------------------


def record_ice_inspection(
    store: Store,
    actor: str | None,
    *,
    location_kind: str,
    location: str,
    inspector_ref: Ref,
    risk: str,
    station_ref: Ref | None = None,
    section_ref: Ref | None = None,
    icicle_max_mm: int = 0,
    ice_on_rail: bool = False,
    action: str = "monitor",
    next_due_at: datetime | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    location_kind = require_choice(location_kind, ICE_LOCATION_KINDS, "location kind")
    location = require_text(location, what="location", max_len=160)
    risk = require_choice(risk, ("low", "moderate", "high"), "risk")
    action = require_choice(action, ICE_ACTIONS, "action")
    icicle_max_mm = _depth(icicle_max_mm, "icicle length")
    if (station_ref is None) == (section_ref is None):
        raise ValidationError("an inspection is at a station or on a section")
    if icicle_max_mm >= HIGH_ICICLE_MM and risk != "high":
        raise ConflictError(
            f"icicles {icicle_max_mm}mm long are high risk by size;"
            " record the risk the measurement states"
        )
    if risk == "high" and action == "none":
        raise ValidationError("a high-risk inspection records an action")
    if action == "close_section" and section_ref is None:
        raise ValidationError("closing a section names the section")
    at = _now(at)
    if next_due_at is not None and next_due_at <= at:
        raise ValidationError("next inspection falls due after this one")
    with store.write():
        inspector = get_person(store, inspector_ref)
        _require_any_competency(store, inspector, ICE_INSPECTOR_ROLES, at.date())
        station_id = get_station(store, station_ref)["id"] if station_ref else None
        section_id = get_section(store, section_ref)["id"] if section_ref else None
        status = "monitoring" if action == "monitor" else "open"
        if action == "knocked_down":
            status = "cleared"
        code = next_code(store, "winter_ice_inspections", "WICE")
        inspection_id = store.execute(
            "INSERT INTO winter_ice_inspections (code, station_id,"
            " section_id, location_kind, location, inspected_at,"
            " inspector_id, icicle_max_mm, ice_on_rail, risk, action,"
            " status, next_due_at, cleared_at, cleared_by_id, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?)",
            (
                code,
                station_id,
                section_id,
                location_kind,
                location,
                format_moment(at),
                inspector["id"],
                icicle_max_mm,
                int(ice_on_rail),
                risk,
                action,
                status,
                format_moment(next_due_at) if next_due_at else None,
                format_moment(at) if status == "cleared" else None,
                inspector["id"] if status == "cleared" else None,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "winter.ice_inspection",
            "winter_ice_inspection",
            inspection_id,
            {"code": code, "risk": risk},
        )
        return _ice_view(store, get_ice_inspection(store, inspection_id), at)


def clear_ice_inspection(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    cost_cents: int = 0,
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    cost_cents = _cost(cost_cents)
    at = _now(at)
    with store.write():
        row = get_ice_inspection(store, ref)
        if row["status"] == "cleared":
            raise TransitionError(f"ice inspection {row['code']} is already cleared")
        if at < _moment(row["inspected_at"]):
            raise ValidationError("clearance precedes the inspection")
        by = get_person(store, by_ref)
        require_active_person(by, "ice clearance")
        store.execute(
            "UPDATE winter_ice_inspections SET status = 'cleared',"
            " cleared_at = ?, cleared_by_id = ?, cost_cents = ? WHERE id = ?",
            (format_moment(at), by["id"], cost_cents, row["id"]),
        )
        store.audit(
            actor,
            "winter.ice_clear",
            "winter_ice_inspection",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _ice_view(store, get_ice_inspection(store, int(row["id"])), at)


def list_ice_inspections(
    store: Store, *, open_only: bool = False, at: datetime | None = None
) -> list[dict[str, Any]]:
    at = _now(at)
    sql = "SELECT * FROM winter_ice_inspections"
    if open_only:
        sql += " WHERE status != 'cleared'"
    rows = store.all(sql + " ORDER BY inspected_at, code")
    codes = CodeBook(
        store,
        {
            "stations": [r["station_id"] for r in rows],
            "sections": [r["section_id"] for r in rows],
            "people": [r["inspector_id"] for r in rows]
            + [r["cleared_by_id"] for r in rows],
        },
    )
    return [_ice_view(store, r, at, codes) for r in rows]


def _active_plan(store: Store) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM winter_plans WHERE status IN ('active', 'ready')"
        " ORDER BY starts_on DESC"
    )


def _thresholds(store: Store, plan: dict[str, Any] | None) -> tuple[int, int]:
    if plan is not None:
        return int(plan["suspend_depth_mm"]), int(plan["reopen_depth_mm"])
    active = _active_plan(store)
    if active is not None:
        return int(active["suspend_depth_mm"]), int(active["reopen_depth_mm"])
    return DEFAULT_SUSPEND_DEPTH_MM, DEFAULT_REOPEN_DEPTH_MM


def suspend_section(
    store: Store,
    actor: str | None,
    *,
    decided_by_ref: Ref,
    reason: str,
    section_ref: Ref | None = None,
    plan_ref: Ref | None = None,
    depth_mm: int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Suspend a section (or the whole line) on measured snow.

    A snow-depth suspension needs a depth at the plan's
    suspend threshold; ice, drifting, frozen points and
    icicles can suspend below it, because each stops trains
    by a mechanism depth alone does not describe -- but the
    measured depth is still recorded either way.
    """
    actor = require_actor(actor)
    reason = require_choice(reason, SUSPENSION_REASONS, "suspension reason")
    at = _now(at)
    with store.write():
        decider = get_person(store, decided_by_ref)
        _require_any_competency(store, decider, DECIDER_ROLES, at.date())
        section = get_section(store, section_ref) if section_ref else None
        plan = get_plan(store, plan_ref) if plan_ref else _active_plan(store)
        if depth_mm is None:
            if section is None:
                raise ValidationError(
                    "a whole-line suspension states the measured depth"
                )
            reading = latest_section_reading(store, int(section["id"]))
            if reading is None:
                raise ValidationError(
                    f"no snow reading on section {section['code']};"
                    " measure before suspending"
                )
            depth_mm = int(reading["depth_mm"])
        depth_mm = _depth(depth_mm)
        suspend_at, _reopen_at = _thresholds(store, plan)
        if reason == "snow_depth" and depth_mm < suspend_at:
            raise ConflictError(
                f"depth {depth_mm}mm is below the {suspend_at}mm"
                " suspension threshold; run trains at caution or"
                " record the other mechanism that stops them"
            )
        existing = store.one(
            "SELECT code, section_id FROM winter_suspensions"
            " WHERE status = 'suspended' AND (section_id IS NULL"
            " OR section_id = ?) ORDER BY code",
            (section["id"] if section else None,),
        )
        if section is None:
            existing = store.one(
                "SELECT code FROM winter_suspensions"
                " WHERE status = 'suspended' ORDER BY code"
            )
        if existing is not None:
            raise ConflictError(
                f"suspension {existing['code']} already covers that"
                " ground; reopen it before suspending again"
            )
        code = next_code(store, "winter_suspensions", "WSUS")
        suspension_id = store.execute(
            "INSERT INTO winter_suspensions (code, plan_id, section_id,"
            " decided_by_id, reason, depth_mm, suspended_at, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                plan["id"] if plan else None,
                section["id"] if section else None,
                decider["id"],
                reason,
                depth_mm,
                format_moment(at),
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "winter.suspend",
            "winter_suspension",
            suspension_id,
            {"code": code, "reason": reason, "depth_mm": depth_mm},
        )
        return _suspension_view(store, get_suspension(store, suspension_id), at)


def reopen_section(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    decided_by_ref: Ref,
    speed_limit_kmh: int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Reopen a suspended section on evidence, not on hope.

    The evidence is conjunctive: a fresh reading at or below
    the reopening threshold, a completed clearance run over
    the section since the suspension (where snow caused it),
    no open high-risk ice inspection, and no points-heater
    fault at either end that nobody has even hand-cleared.
    """
    actor = require_actor(actor)
    if speed_limit_kmh is not None:
        speed_limit_kmh = require_int_range(
            speed_limit_kmh, what="speed limit", low=5, high=160
        )
    at = _now(at)
    with store.write():
        row = get_suspension(store, ref)
        if row["status"] != "suspended":
            raise TransitionError(f"suspension {row['code']} is {row['status']}")
        if at <= _moment(row["suspended_at"]):
            raise ValidationError("a section reopens after it was suspended")
        decider = get_person(store, decided_by_ref)
        _require_any_competency(store, decider, DECIDER_ROLES, at.date())
        plan = get_plan(store, int(row["plan_id"])) if row["plan_id"] else None
        _suspend_at, reopen_at = _thresholds(store, plan)
        sections = (
            [get_section(store, int(row["section_id"]))]
            if row["section_id"] is not None
            else store.all("SELECT * FROM sections ORDER BY code")
        )
        if not sections:
            raise ConflictError("there are no sections to reopen")
        run_code_id: int | None = None
        worst_depth = 0
        for section in sections:
            reading = latest_section_reading(store, int(section["id"]), before=at)
            if reading is None:
                raise ConflictError(
                    f"no snow reading on section {section['code']};"
                    " measure the depth before reopening"
                )
            age_hours = (at - _moment(reading["measured_at"])).total_seconds() / 3600
            if age_hours > REOPEN_READING_MAX_AGE_HOURS:
                raise ConflictError(
                    f"latest reading on {section['code']} is"
                    f" {reading['measured_at']}, over"
                    f" {REOPEN_READING_MAX_AGE_HOURS} hours old;"
                    " measure again before reopening"
                )
            if int(reading["depth_mm"]) > reopen_at:
                raise ConflictError(
                    f"section {section['code']} still lies under"
                    f" {reading['depth_mm']}mm, above the {reopen_at}mm"
                    " reopening threshold; clear it first"
                )
            worst_depth = max(worst_depth, int(reading["depth_mm"]))
            if row["reason"] in ("snow_depth", "drifting"):
                run = store.one(
                    "SELECT * FROM winter_clearance_runs"
                    " WHERE section_id = ? AND status = 'completed'"
                    " AND finished_at >= ? AND result IN"
                    " ('cleared', 'partial') ORDER BY finished_at DESC",
                    (section["id"], row["suspended_at"]),
                )
                if run is None:
                    raise ConflictError(
                        f"no completed clearance run over section"
                        f" {section['code']} since suspension"
                        f" {row['code']}; a thaw alone does not reopen"
                        " a snowbound section"
                    )
                run_code_id = int(run["id"])
            ice = store.one(
                "SELECT code FROM winter_ice_inspections"
                " WHERE section_id = ? AND risk = 'high'"
                " AND status != 'cleared' ORDER BY code",
                (section["id"],),
            )
            if ice is not None:
                raise ConflictError(
                    f"high-risk ice inspection {ice['code']} is still"
                    f" open on section {section['code']}"
                )
            fault = store.one(
                "SELECT f.code AS code FROM winter_heater_faults f"
                " JOIN winter_heaters h ON h.id = f.heater_id"
                " WHERE h.station_id IN (?, ?) AND f.status = 'open'"
                " ORDER BY f.code",
                (section["from_station_id"], section["to_station_id"]),
            )
            if fault is not None:
                raise ConflictError(
                    f"points-heater fault {fault['code']} at an end of"
                    f" section {section['code']} has not even been"
                    " hand-cleared; trains cannot be signalled over"
                    " frozen points"
                )
        store.execute(
            "UPDATE winter_suspensions SET status = 'reopened',"
            " reopened_at = ?, reopened_by_id = ?, reopen_depth_mm = ?,"
            " clearance_run_id = ?, speed_limit_kmh = ? WHERE id = ?",
            (
                format_moment(at),
                decider["id"],
                worst_depth,
                run_code_id,
                speed_limit_kmh,
                row["id"],
            ),
        )
        store.audit(
            actor,
            "winter.reopen",
            "winter_suspension",
            int(row["id"]),
            {"code": row["code"], "reopen_depth_mm": worst_depth},
        )
        return _suspension_view(store, get_suspension(store, int(row["id"])), at)


def list_suspensions(
    store: Store, *, status: str | None = None, at: datetime | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in ("suspended", "reopened", "cancelled"):
        raise ValidationError(f"unknown suspension status: {status!r}")
    at = _now(at)
    sql = "SELECT * FROM winter_suspensions"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    rows = store.all(sql + " ORDER BY suspended_at, code", params)
    codes = CodeBook(
        store,
        {
            "winter_plans": [r["plan_id"] for r in rows],
            "sections": [r["section_id"] for r in rows],
            "winter_clearance_runs": [r["clearance_run_id"] for r in rows],
            "people": [r["decided_by_id"] for r in rows]
            + [r["reopened_by_id"] for r in rows],
        },
    )
    return [_suspension_view(store, r, at, codes) for r in rows]


def show_suspension(
    store: Store, ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    return _suspension_view(store, get_suspension(store, ref), _now(at))


def section_winter_status(
    store: Store, ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    """The winter verdict on one section, from every part of the book."""
    at = _now(at)
    section = get_section(store, ref)
    _suspend_at, reopen_at = _thresholds(store, None)
    suspend_at = _suspend_at
    reading = latest_section_reading(store, int(section["id"]), before=at)
    depth = int(reading["depth_mm"]) if reading else None
    suspension = store.one(
        "SELECT * FROM winter_suspensions WHERE status = 'suspended'"
        " AND (section_id IS NULL OR section_id = ?) ORDER BY code",
        (section["id"],),
    )
    ice = store.all(
        "SELECT code, risk FROM winter_ice_inspections"
        " WHERE section_id = ? AND status != 'cleared' ORDER BY code",
        (section["id"],),
    )
    faults = store.all(
        "SELECT f.code AS code, f.status AS status"
        " FROM winter_heater_faults f"
        " JOIN winter_heaters h ON h.id = f.heater_id"
        " WHERE h.station_id IN (?, ?)"
        " AND f.status IN ('open', 'manual_clearing') ORDER BY f.code",
        (section["from_station_id"], section["to_station_id"]),
    )
    last_run = store.one(
        "SELECT * FROM winter_clearance_runs WHERE section_id = ?"
        " AND status = 'completed' ORDER BY finished_at DESC, id DESC",
        (section["id"],),
    )
    problems: list[str] = []
    if suspension is not None:
        problems.append(f"suspended under {suspension['code']}")
    if depth is not None and depth >= suspend_at:
        problems.append(f"snow {depth}mm reaches the suspension threshold")
    elif depth is not None and depth > reopen_at:
        problems.append(f"snow {depth}mm is above the reopening threshold")
    for row in ice:
        if row["risk"] == "high":
            problems.append(f"high-risk ice inspection {row['code']} open")
    for row in faults:
        problems.append(f"points-heater fault {row['code']} is {row['status']}")
    if suspension is not None:
        verdict = "suspended"
    elif depth is not None and depth >= suspend_at:
        verdict = "suspend_recommended"
    elif problems:
        verdict = "caution"
    else:
        verdict = "open"
    return {
        "section": section["code"],
        "from_station": _station_code(store, section["from_station_id"]),
        "to_station": _station_code(store, section["to_station_id"]),
        "verdict": verdict,
        "depth_mm": depth,
        "drift_mm": int(reading["drift_mm"]) if reading else None,
        "reading": reading["code"] if reading else None,
        "reading_at": reading["measured_at"] if reading else None,
        "suspend_depth_mm": suspend_at,
        "reopen_depth_mm": reopen_at,
        "suspension": suspension["code"] if suspension else None,
        "open_ice_inspections": [str(r["code"]) for r in ice],
        "heater_faults": [str(r["code"]) for r in faults],
        "last_clearance_run": last_run["code"] if last_run else None,
        "last_clearance_at": last_run["finished_at"] if last_run else None,
        "problems": problems,
        "assessed_at": format_moment(at),
    }


# ------------------------------------------------------------------
# Post-event reviews, the due list and the whole-book report.
# ------------------------------------------------------------------


def add_review(
    store: Store,
    actor: str | None,
    *,
    plan_ref: Ref,
    chair_ref: Ref,
    event_from: datetime,
    event_to: datetime,
    findings: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if event_to <= event_from:
        raise ValidationError("a review window must end after it starts")
    at = _now(at)
    with store.write():
        plan = get_plan(store, plan_ref)
        chair = get_person(store, chair_ref)
        _require_any_competency(store, chair, DECIDER_ROLES, at.date())
        code = next_code(store, "winter_reviews", "WREV")
        review_id = store.execute(
            "INSERT INTO winter_reviews (code, plan_id, chair_id,"
            " event_from, event_to, findings, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                plan["id"],
                chair["id"],
                format_moment(event_from),
                format_moment(event_to),
                findings.strip()[:2000],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "winter.review_add",
            "winter_review",
            review_id,
            {"code": code, "plan": plan["code"]},
        )
        return _review_view(store, get_review(store, review_id), at)


def add_review_action(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    title: str,
    owner_ref: Ref,
    due_on: date,
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="action title", max_len=200)
    at = _now(at)
    with store.write():
        review = get_review(store, ref)
        if review["status"] == "finalised":
            raise ConflictError(
                f"review {review['code']} is finalised; its actions"
                " were settled when it closed"
            )
        owner = get_person(store, owner_ref)
        require_active_person(owner, "review actions")
        code = next_code(store, "winter_review_actions", "WRVA")
        action_id = store.execute(
            "INSERT INTO winter_review_actions (code, review_id, title,"
            " owner_id, due_on, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (code, review["id"], title, owner["id"], due_on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "winter.review_action_add",
            "winter_review_action",
            action_id,
            {"code": code, "review": review["code"]},
        )
        return _review_view(store, get_review(store, int(review["id"])), at)


def complete_review_action(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    completion: str,
    waived: bool = False,
    at: datetime | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    completion = require_text(completion, what="completion", max_len=500)
    at = _now(at)
    with store.write():
        action = get_review_action(store, ref)
        if action["status"] != "open":
            raise TransitionError(
                f"review action {action['code']} is {action['status']}"
            )
        by = get_person(store, by_ref)
        require_active_person(by, "review actions")
        store.execute(
            "UPDATE winter_review_actions SET status = ?, completed_at = ?,"
            " completed_by_id = ?, completion = ? WHERE id = ?",
            (
                "waived" if waived else "done",
                format_moment(at),
                by["id"],
                completion,
                action["id"],
            ),
        )
        store.audit(
            actor,
            "winter.review_action_complete",
            "winter_review_action",
            int(action["id"]),
            {"code": action["code"], "waived": waived},
        )
        review = get_review(store, int(action["review_id"]))
        return _review_view(store, review, at)


def finalise_review(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    by_ref: Ref,
    findings: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Finalise a review: findings recorded, actions owned and dated.

    Open actions do not block finalising -- they are the
    point of the review -- but an action with no owner or
    due date cannot exist, and findings cannot be blank:
    a review that learned nothing says so in words.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        review = get_review(store, ref)
        if review["status"] == "finalised":
            raise TransitionError(f"review {review['code']} is already finalised")
        by = get_person(store, by_ref)
        _require_any_competency(store, by, DECIDER_ROLES, at.date())
        text = findings.strip() or str(review["findings"]).strip()
        if not text:
            raise ValidationError("a finalised review records its findings")
        store.execute(
            "UPDATE winter_reviews SET status = 'finalised', findings = ?,"
            " finalised_at = ?, finalised_by_id = ? WHERE id = ?",
            (text[:2000], format_moment(at), by["id"], review["id"]),
        )
        store.audit(
            actor,
            "winter.review_finalise",
            "winter_review",
            int(review["id"]),
            {"code": review["code"]},
        )
        return _review_view(store, get_review(store, int(review["id"])), at)


def list_reviews(
    store: Store, *, status: str | None = None, at: datetime | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in ("draft", "finalised"):
        raise ValidationError(f"unknown review status: {status!r}")
    at = _now(at)
    sql = "SELECT * FROM winter_reviews"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    rows = store.all(sql + " ORDER BY event_from, code", params)
    actions_by_review: dict[int, list[dict[str, Any]]] = {
        int(r["id"]): [] for r in rows
    }
    if rows:
        marks = ", ".join("?" for _ in rows)
        for action in store.all(
            "SELECT * FROM winter_review_actions"  # noqa: S608
            f" WHERE review_id IN ({marks}) ORDER BY due_on, code",
            tuple(int(r["id"]) for r in rows),
        ):
            actions_by_review[int(action["review_id"])].append(action)
    codes = CodeBook(
        store,
        {
            "winter_plans": [r["plan_id"] for r in rows],
            "people": [r["chair_id"] for r in rows]
            + [r["finalised_by_id"] for r in rows]
            + [
                a["owner_id"] for actions in actions_by_review.values() for a in actions
            ],
        },
    )
    return [
        _review_view(store, r, at, codes, actions_by_review[int(r["id"])]) for r in rows
    ]


def show_review(
    store: Store, ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    return _review_view(store, get_review(store, ref), _now(at))


def due_list(store: Store, *, at: datetime | None = None) -> dict[str, Any]:
    """Everything the winter book wants done, soonest first."""
    at = _now(at)
    due: list[dict[str, Any]] = []

    def add(kind: str, code: str, detail: str, when: str) -> None:
        due.append({"kind": kind, "code": code, "detail": detail, "due": when})

    for plan in list_plans(store, at=at):
        if plan["status"] in ("draft", "ready") and not plan["ready"]:
            add(
                "plan_not_ready",
                str(plan["code"]),
                "; ".join(plan["readiness_blockers"]),
                str(plan["starts_on"]),
            )
        for item in plan["items"]:
            if item["status"] in ("pending", "failed"):
                add(
                    "checklist",
                    str(item["code"]),
                    f"{item['kind']}: {item['description']} is {item['status']}",
                    str(item["due_on"]),
                )
    for plough in list_ploughs(store, at=at):
        if plough["status"] != "withdrawn" and (
            not plough["fit"] or plough["exam_due_soon"]
        ):
            add(
                "plough_exam",
                str(plough["code"]),
                "; ".join(plough["unfit_reasons"]) or "blade exam due soon",
                str(plough["exam_due_on"]),
            )
    for fault in list_heater_faults(store, open_only=True):
        add(
            "heater_fault",
            str(fault["code"]),
            f"{fault['heater']} at {fault['station']} is {fault['status']}",
            str(fault["reported_at"]),
        )
    for point in list_water_points(store):
        if point["status"] in ("frozen", "thawing"):
            add(
                "frozen_water",
                str(point["code"]),
                f"{point['kind']} at {point['station']} is {point['status']}",
                str(point["last_checked_at"] or ""),
            )
    for row in low_stock(store)["low_stock"]:
        add(
            "deicer_low",
            str(row["code"]),
            f"{row['balance']}{row['unit']} held, minimum"
            f" {row['min_level']}{row['unit']}",
            format_moment(at),
        )
    for standby in list_standby(store):
        if standby["status"] in ("rostered", "confirmed") and (
            _moment(str(standby["ends_at"])) < at
        ):
            add(
                "standby_overdue",
                str(standby["code"]),
                "standby window has passed without standing down",
                str(standby["ends_at"]),
            )
    for ice in list_ice_inspections(store, open_only=True, at=at):
        if ice["risk"] == "high" or ice["overdue"]:
            add(
                "ice_inspection",
                str(ice["code"]),
                f"{ice['risk']} risk at {ice['location']}",
                str(ice["next_due_at"] or ice["inspected_at"]),
            )
    for suspension in list_suspensions(store, status="suspended", at=at):
        add(
            "suspension",
            str(suspension["code"]),
            f"{suspension['section'] or 'whole line'} suspended for"
            f" {suspension['reason']}",
            str(suspension["suspended_at"]),
        )
    for review in list_reviews(store, at=at):
        for action in review["actions"]:
            if action["status"] == "open":
                add(
                    "review_action",
                    str(action["code"]),
                    str(action["title"]),
                    str(action["due_on"]),
                )
    due.sort(key=lambda d: (str(d["due"]), str(d["kind"]), str(d["code"])))
    return {"due": due, "count": len(due), "assessed_at": format_moment(at)}


def report(store: Store, *, at: datetime | None = None) -> dict[str, Any]:
    """The whole winter book in one answer."""
    at = _now(at)
    sections = store.all("SELECT code FROM sections ORDER BY code")
    season_start = at.replace(month=1, day=1, hour=0, minute=0)
    costs = winter_costs(store, from_at=season_start, to_at=at + timedelta(minutes=1))
    runs = list_clearance_runs(store, status="completed")
    return {
        "assessed_at": format_moment(at),
        "plans": list_plans(store, at=at),
        "ploughs": list_ploughs(store, at=at),
        "heaters": list_heaters(store, at=at),
        "water_points": list_water_points(store),
        "deicer_stores": list_deicer_stores(store),
        "low_stock": low_stock(store),
        "forecasts": list_forecasts(store, status="issued", at=at),
        "standby": [
            s for s in list_standby(store) if s["status"] in ("rostered", "confirmed")
        ],
        "sections": [
            section_winter_status(store, str(s["code"]), at=at) for s in sections
        ],
        "suspensions": list_suspensions(store, status="suspended", at=at),
        "open_ice_inspections": list_ice_inspections(store, open_only=True, at=at),
        "completed_clearance_runs": len(runs),
        "total_passes": sum(int(r["passes"]) for r in runs),
        "total_distance_m": sum(int(r["distance_m"]) for r in runs),
        "costs_year_to_date": costs,
        "due": due_list(store, at=at),
    }
