"""Ballast and sleeper renewal: the permanent-way materials book.

Ballast is the stone bed the track sits in: it spreads the load,
drains the formation and holds the sleepers to line and level.
When it fouls with fines it stops draining, the track pumps under
trains and geometry will not hold, so a heritage line renews it
length by length under possession -- dig out the fouled stone,
lay fresh graded stone from an approved quarry, replace the
sleepers that have reached the end of their life, tamp the track
back to profile and prove the result with depth readings before
the possession is handed back.

The accounting is a movement ledger and nothing else.  Every
kilogram of stone -- receipt over the weighbridge, issue to a
job, return of the surplus, placing in the track, spillage,
transfer between stockpiles, condemnation of contaminated stone,
stocktake adjustment -- is a row in ``ballast_movements``
carrying one signed delta per bucket (in the pile, out to a job,
placed, wasted, disposed).  A stockpile balance, a job's
outstanding issue and the tonnage placed are all ``SUM()`` over
that ledger, derived at read time, so no counter can drift from
the book and no pile can be talked below nothing: a movement
that would take a bucket negative is refused inside the same
``BEGIN IMMEDIATE`` transaction that re-reads the balance.
Sleepers are counted, not weighed, and keep the same discipline
in ``ballast_sleeper_movements`` (in store, out to a job,
installed, scrapped).

The rules the book enforces: stone is bought only from a source
whose gradation approval is live on the delivery date, a
weighbridge ticket is used once, a load over the contamination
limit is rejected rather than tipped on the pile, a pile with an
unresolved stocktake discrepancy is frozen, a possession on a
section does not overlap another, planned tonnage must be sane
for the length and depth claimed, machine operators and the
people who sign work off hold live competencies, a job completes
only with its after-profile inside tolerance, its tamping done,
its issued material placed or returned and its fouled spoil gone
under waste transfer notes -- never more spoil out than was
excavated -- and a budget overrun is named, not buried.

Moments are naive local datetimes stored as ISO text to the
minute, ballast quantities are whole kilograms, sleeper
quantities whole sleepers, depths whole millimetres and money
integer cents.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from .crew import get_person, require_competency
from .errors import ConflictError, ValidationError, conflict_or_validation
from .line import get_section, get_station
from .lookups import person_code
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso, parse_stored_date
from .values import (
    format_money,
    format_tonnes,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int

MATERIALS = ("granite", "limestone", "basalt", "gravel", "slag")
SOURCE_STATUSES: dict[str, tuple[str, ...]] = {
    "pending": ("approved", "suspended"),
    "approved": ("suspended",),
    "suspended": ("approved",),
}
PILE_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("closed",),
    "closed": ("active",),
}
DELIVERY_STATUSES = ("pending", "accepted", "rejected")
SLEEPER_MATERIALS = ("timber", "concrete", "steel")
SLEEPER_TREATMENTS = {
    "timber": ("creosote", "cca", "untreated"),
    "concrete": ("none",),
    "steel": ("galvanised", "painted"),
}
# Plausible service life by sleeper material, years.  A claim
# outside the band is a data-entry error, not optimism.
SLEEPER_LIFE_YEARS = {"timber": (10, 45), "concrete": (30, 70), "steel": (20, 60)}
JOB_KINDS = (
    "full_renewal",
    "reballasting",
    "top_up",
    "sleeper_renewal",
    "spot_replacement",
)
JOB_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("approved", "cancelled"),
    "approved": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
# Kinds that dig the bed out and therefore owe a before-profile,
# an excavation record and spoil accounting.
DIGGING_KINDS = ("full_renewal", "reballasting")
# Tamping passes a kind owes before sign-off: fresh stone settles
# in lifts, and one pass over a full renewal is not consolidation.
MIN_TAMPING_PASSES = {
    "full_renewal": 2,
    "reballasting": 2,
    "top_up": 1,
    "sleeper_renewal": 1,
    "spot_replacement": 0,
}
PROFILE_PHASES = ("before", "interim", "after")
MOVEMENT_KINDS = (
    "receipt",
    "issue",
    "return",
    "place",
    "waste",
    "transfer_out",
    "transfer_in",
    "stocktake_adjustment",
    "condemn",
)
SLEEPER_MOVEMENT_KINDS = (
    "receipt",
    "issue",
    "return",
    "install",
    "scrap_store",
    "scrap_job",
)
COST_KINDS = ("plant", "labour", "haulage", "possession", "survey", "other")
# Who may do what.  The crew register's roles are the only
# competencies there are, so permanent-way work maps onto them:
# the station master approves sources and signs jobs off, the
# structures examiner owns profiles and possession readiness, the
# fitter drives the tamper, the shunter works the yard.
APPROVER_ROLES = ("station_master",)
SIGNOFF_ROLES = ("station_master", "structures_examiner")
SUPERVISOR_ROLES = ("structures_examiner", "station_master")
OPERATOR_ROLES = ("fitter",)
KEEPER_ROLES = ("station_master", "shunter")
MEASURER_ROLES = ("structures_examiner", "station_master", "fitter")
# A load carrying more than 8% contamination by weight is not
# ballast with dirt in it; it is dirt with ballast in it.
MAX_CONTAMINATION_PERMILLE = 80
# Fresh ballast cross-section: roughly 3.4m wide at 1,600kg/m3,
# so one metre of length one millimetre deep is about 5.44kg.
# Kept as a rational so estimates stay in whole kilograms.
KG_PER_M_PER_MM_NUM = 544
KG_PER_M_PER_MM_DEN = 100
MIN_SHOULDER_MM = 300
MAX_CROSS_LEVEL_MM = 10
# Settlement beyond this at any reading means the bed is still
# moving; the job is not signed off over it.
MAX_SETTLEMENT_MM = 30
SETTLEMENT_WARN_MM = 20
APPROVAL_WARN_DAYS = 90
MAX_APPROVAL_DAYS = 5 * 366
PENDING_DELIVERY_WARN_DAYS = 2
LOW_SLEEPER_STORE = 10
# Placed/installed quantities must land within these bands of
# plan: under-placing is a thin bed, over-placing is stone (and
# money) buried where the design did not ask for it.
PLACED_MIN_NUM, PLACED_MIN_DEN = 9, 10
PLACED_MAX_NUM, PLACED_MAX_DEN = 23, 20
ISSUE_MAX_NUM, ISSUE_MAX_DEN = 23, 20
# Spoil left on site at sign-off: at most 2% of what was dug.
SPOIL_REMAINDER_NUM, SPOIL_REMAINDER_DEN = 1, 50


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


def _moment(text: Any) -> datetime:
    return datetime.fromisoformat(str(text))


def _now(now: datetime | None) -> datetime:
    return now or datetime.now().replace(second=0, microsecond=0)


def estimated_ballast_kg(length_m: int, depth_mm: int) -> int:
    """Stone a bed ``length_m`` long and ``depth_mm`` deep should take."""
    return (
        length_m * depth_mm * KG_PER_M_PER_MM_NUM + KG_PER_M_PER_MM_DEN - 1
    ) // KG_PER_M_PER_MM_DEN


def _delivery_cost_cents(net_kg: int, price_per_tonne_cents: int) -> int:
    """Weighbridge net at the source price, rounded half up to a cent."""
    return (net_kg * price_per_tonne_cents + 500) // 1000


def get_source(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "ballast_sources", ref, "ballast source")


def get_stockpile(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "ballast_stockpiles", ref, "ballast stockpile")


def get_delivery(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "ballast_deliveries", ref, "ballast delivery")


def get_sleeper_batch(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "ballast_sleeper_batches", ref, "sleeper batch")


def get_job(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "ballast_jobs", ref, "ballast job")


def get_profile(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "ballast_profiles", ref, "ballast profile")


def get_stocktake(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "ballast_stocktakes", ref, "ballast stocktake")


def get_movement(store: Store, ref: Ref) -> dict[str, Any]:
    return get_record(store, "ballast_movements", ref, "ballast movement")


def _require_active(person: dict[str, Any], what: str) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['code']} is {person['status']}; {what} is done" " by active staff"
        )


def _require_any_competency(
    store: Store, person: dict[str, Any], roles: tuple[str, ...], on: date
) -> str:
    """The first of ``roles`` the person holds in date, or refusal."""
    _require_active(person, "permanent-way work")
    for role in roles:
        try:
            require_competency(store, person, role, on)
        except ConflictError:
            continue
        return role
    raise ConflictError(
        f"{person['code']} holds no live {'/'.join(roles)} competency"
        f" on {on.isoformat()}; this work goes only to competent hands"
    )


def _kg(value: int, what: str = "quantity_kg", high: int = 100_000_000) -> int:
    return require_int_range(value, what=what, low=1, high=high)


def _audit(
    store: Store,
    actor: str,
    action: str,
    entity: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    store.audit(actor, action, entity, entity_id, details)


# ------------------------------------------------------------------
# The ledgers: every balance is a sum over movement rows.
# ------------------------------------------------------------------

_BUCKETS = ("pile", "job", "placed", "wasted", "disposed")
_SLEEPER_BUCKETS = ("store", "job", "installed", "scrapped")


def _bucket_sums(
    store: Store,
    table: str,
    buckets: tuple[str, ...],
    where: str,
    params: tuple[Any, ...],
) -> dict[str, int]:
    # ``table``/``where`` are closed literals from the call sites
    # below; the values always travel as bound parameters.
    columns = ", ".join(
        f"COALESCE(SUM({bucket}_delta), 0) AS {bucket}" for bucket in buckets
    )
    row = store.one(
        f"SELECT {columns} FROM {table} WHERE {where}",  # noqa: S608
        params,
    )
    return {bucket: int(row[bucket]) if row else 0 for bucket in buckets}


def pile_balances(store: Store, stockpile_id: int) -> dict[str, int]:
    """Where stone that touched one pile currently sits, by bucket."""
    return _bucket_sums(
        store, "ballast_movements", _BUCKETS, "stockpile_id = ?", (stockpile_id,)
    )


def pile_balance_kg(store: Store, stockpile_id: int) -> int:
    """Kilograms physically on one stockpile, from the ledger."""
    return pile_balances(store, stockpile_id)["pile"]


def job_balances(store: Store, job_id: int) -> dict[str, int]:
    """One job's stone: outstanding, placed, wasted, from the ledger."""
    return _bucket_sums(store, "ballast_movements", _BUCKETS, "job_id = ?", (job_id,))


def job_outstanding_kg(store: Store, job_id: int) -> int:
    """Stone issued to a job and not yet placed, returned or wasted."""
    return job_balances(store, job_id)["job"]


def job_pile_outstanding_kg(store: Store, job_id: int, stockpile_id: int) -> int:
    """Stone a job still holds that came out of one particular pile."""
    sums = _bucket_sums(
        store,
        "ballast_movements",
        _BUCKETS,
        "job_id = ? AND stockpile_id = ?",
        (job_id, stockpile_id),
    )
    return sums["job"]


def sleeper_batch_balances(store: Store, batch_id: int) -> dict[str, int]:
    """Where every sleeper of a batch currently sits, by bucket."""
    return _bucket_sums(
        store,
        "ballast_sleeper_movements",
        _SLEEPER_BUCKETS,
        "batch_id = ?",
        (batch_id,),
    )


def sleeper_job_balances(store: Store, job_id: int) -> dict[str, int]:
    """One job's sleepers: outstanding, installed, scrapped."""
    return _bucket_sums(
        store, "ballast_sleeper_movements", _SLEEPER_BUCKETS, "job_id = ?", (job_id,)
    )


def _record_movement(
    store: Store,
    *,
    stockpile_id: int,
    kind: str,
    quantity_kg: int,
    at: datetime,
    by_id: int,
    other_stockpile_id: int | None = None,
    delivery_id: int | None = None,
    job_id: int | None = None,
    stocktake_id: int | None = None,
    deltas: dict[str, int] | None = None,
    value_cents: int = 0,
    reason: str = "",
) -> int:
    """Write one ballast ledger row; caller has checked balances.

    ``deltas`` names the bucket changes; kinds with a fixed shape
    get it derived from ``quantity_kg`` here so no call site can
    write an issue that forgets to take stone off the pile.
    """
    shapes: dict[str, dict[str, int]] = {
        "receipt": {"pile": quantity_kg},
        "issue": {"pile": -quantity_kg, "job": quantity_kg},
        "return": {"job": -quantity_kg, "pile": quantity_kg},
        "place": {"job": -quantity_kg, "placed": quantity_kg},
        "waste": {"job": -quantity_kg, "wasted": quantity_kg},
        "transfer_out": {"pile": -quantity_kg},
        "transfer_in": {"pile": quantity_kg},
        "condemn": {"pile": -quantity_kg, "disposed": quantity_kg},
    }
    if deltas is None:
        if kind not in shapes:
            raise ValidationError(f"movement kind {kind!r} needs explicit deltas")
        deltas = shapes[kind]
    code = next_code(store, "ballast_movements", "BALM")
    return store.execute(
        "INSERT INTO ballast_movements (code, stockpile_id,"
        " other_stockpile_id, delivery_id, job_id, stocktake_id, kind,"
        " quantity_kg, pile_delta, job_delta, placed_delta,"
        " wasted_delta, disposed_delta, value_cents, at, by_id,"
        " reason, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            stockpile_id,
            other_stockpile_id,
            delivery_id,
            job_id,
            stocktake_id,
            kind,
            quantity_kg,
            deltas.get("pile", 0),
            deltas.get("job", 0),
            deltas.get("placed", 0),
            deltas.get("wasted", 0),
            deltas.get("disposed", 0),
            value_cents,
            format_moment(at),
            by_id,
            reason.strip()[:300],
            now_iso(),
        ),
    )


def _record_sleeper_movement(
    store: Store,
    *,
    batch_id: int,
    kind: str,
    quantity: int,
    at: datetime,
    by_id: int,
    job_id: int | None = None,
    reason: str = "",
) -> int:
    """Write one sleeper ledger row; caller has checked balances."""
    shapes: dict[str, dict[str, int]] = {
        "receipt": {"store": quantity},
        "issue": {"store": -quantity, "job": quantity},
        "return": {"job": -quantity, "store": quantity},
        "install": {"job": -quantity, "installed": quantity},
        "scrap_store": {"store": -quantity, "scrapped": quantity},
        "scrap_job": {"job": -quantity, "scrapped": quantity},
    }
    if kind not in shapes:
        raise ValidationError(f"sleeper movement kind {kind!r} is unknown")
    deltas = shapes[kind]
    code = next_code(store, "ballast_sleeper_movements", "SLPM")
    return store.execute(
        "INSERT INTO ballast_sleeper_movements (code, batch_id, job_id,"
        " kind, quantity, store_delta, job_delta, installed_delta,"
        " scrapped_delta, at, by_id, reason, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            batch_id,
            job_id,
            kind,
            quantity,
            deltas.get("store", 0),
            deltas.get("job", 0),
            deltas.get("installed", 0),
            deltas.get("scrapped", 0),
            format_moment(at),
            by_id,
            reason.strip()[:300],
            now_iso(),
        ),
    )


def _open_stocktake(store: Store, stockpile_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM ballast_stocktakes WHERE stockpile_id = ?"
        " AND status = 'open' ORDER BY id",
        (stockpile_id,),
    )


def _pile_blockers(store: Store, stockpile_id: int) -> list[str]:
    """Reasons a pile is frozen: an unresolved count discrepancy."""
    blockers: list[str] = []
    open_count = _open_stocktake(store, stockpile_id)
    if open_count is not None:
        blockers.append(
            f"stocktake {open_count['code']} found a discrepancy of"
            f" {open_count['discrepancy_kg']}kg and is unresolved;"
            " the pile is frozen until it is settled"
        )
    return blockers


def _require_pile_active(row: dict[str, Any]) -> None:
    if row["status"] != "active":
        raise ConflictError(f"stockpile {row['code']} is {row['status']}")


def _require_pile_unfrozen(store: Store, row: dict[str, Any]) -> None:
    blockers = _pile_blockers(store, int(row["id"]))
    if blockers:
        raise ConflictError(f"{row['code']}: {blockers[0]}")


def _require_capacity(
    store: Store, row: dict[str, Any], adding_kg: int, what: str
) -> None:
    held = pile_balance_kg(store, int(row["id"]))
    if held + adding_kg > int(row["capacity_kg"]):
        raise ConflictError(
            f"{row['code']} holds {format_tonnes(held)} of its"
            f" {format_tonnes(int(row['capacity_kg']))} capacity;"
            f" {what} of {format_tonnes(adding_kg)} would overfill"
            " the stockpile"
        )


def _source_live_on(source: dict[str, Any], on: date) -> bool:
    """Approval in force on ``on``: approved and not yet expired."""
    if source["status"] != "approved":
        return False
    expires = source["approval_expires_on"]
    approved = source["approved_on"]
    return bool(
        approved is not None
        and expires is not None
        and str(approved) <= on.isoformat() <= str(expires)
    )


def _require_source_live(source: dict[str, Any], on: date) -> None:
    if source["status"] == "pending":
        raise ConflictError(
            f"source {source['code']} has never been approved;"
            " unapproved stone does not go on the line"
        )
    if source["status"] == "suspended":
        raise ConflictError(
            f"source {source['code']} is suspended"
            f" ({source['suspended_reason']}); no deliveries"
            " are accepted from it"
        )
    if not _source_live_on(source, on):
        raise ConflictError(
            f"source {source['code']} approval ran"
            f" {source['approved_on']} to"
            f" {source['approval_expires_on']}; it is not live"
            f" on {on.isoformat()}"
        )


def _pile_average_value_cents(store: Store, stockpile_id: int, quantity_kg: int) -> int:
    """Value of stone leaving a pile at its weighted average cost.

    The pile is mixed stone from every accepted delivery, so the
    honest unit value is total accepted cost over total accepted
    kilograms; the placed value floors to whole cents.
    """
    row = store.one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS cost,"
        " COALESCE(SUM(net_kg), 0) AS kg FROM ballast_deliveries"
        " WHERE stockpile_id = ? AND status = 'accepted'",
        (stockpile_id,),
    )
    if row is None or int(row["kg"]) == 0:
        return 0
    return quantity_kg * int(row["cost"]) // int(row["kg"])


# ------------------------------------------------------------------
# Views: plain dicts, balances always derived from the ledgers.
# ------------------------------------------------------------------


def _source_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    deliveries = store.one(
        "SELECT COUNT(*) AS n,"
        " COALESCE(SUM(CASE WHEN status = 'accepted'"
        "   THEN net_kg ELSE 0 END), 0) AS accepted_kg,"
        " COALESCE(SUM(CASE WHEN status = 'accepted'"
        "   THEN cost_cents ELSE 0 END), 0) AS accepted_cost,"
        " COALESCE(SUM(CASE WHEN status = 'rejected'"
        "   THEN 1 ELSE 0 END), 0) AS rejected"
        " FROM ballast_deliveries WHERE source_id = ?",
        (row["id"],),
    )
    expires = row["approval_expires_on"]
    days_left = (parse_stored_date(expires) - on).days if expires is not None else None
    live = _source_live_on(row, on)
    problems: list[str] = []
    if row["status"] == "pending":
        problems.append("never approved")
    elif row["status"] == "suspended":
        problems.append(f"suspended: {row['suspended_reason']}")
    elif not live:
        problems.append(f"approval expired {expires}")
    elif days_left is not None and days_left <= APPROVAL_WARN_DAYS:
        problems.append(f"approval expires in {days_left} days")
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "supplier": row["supplier"],
        "location": row["location"],
        "material": row["material"],
        "gradation_min_mm": row["gradation_min_mm"],
        "gradation_max_mm": row["gradation_max_mm"],
        "gradation": f"{row['gradation_min_mm']}/{row['gradation_max_mm']}mm",
        "max_fines_permille": row["max_fines_permille"],
        "price_per_tonne_cents": row["price_per_tonne_cents"],
        "price_per_tonne": format_money(int(row["price_per_tonne_cents"])),
        "haul_distance_m": row["haul_distance_m"],
        "status": row["status"],
        "approved_on": row["approved_on"],
        "approval_expires_on": expires,
        "approved_by": person_code(store, row["approved_by_id"]),
        "approval_live": live,
        "days_to_expiry": days_left,
        "expiring_soon": bool(
            live and days_left is not None and days_left <= APPROVAL_WARN_DAYS
        ),
        "suspended_reason": row["suspended_reason"] or None,
        "deliveries": int(deliveries["n"]) if deliveries else 0,
        "accepted_kg": int(deliveries["accepted_kg"]) if deliveries else 0,
        "accepted_cost_cents": (int(deliveries["accepted_cost"]) if deliveries else 0),
        "rejected_deliveries": int(deliveries["rejected"]) if deliveries else 0,
        "problems": problems,
        "notes": row["notes"] or None,
    }


def _pile_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    balances = pile_balances(store, int(row["id"]))
    held = balances["pile"]
    by_source = store.all(
        "SELECT s.code AS source, COUNT(*) AS loads,"
        " COALESCE(SUM(d.net_kg), 0) AS kg,"
        " COALESCE(SUM(d.cost_cents), 0) AS cost_cents"
        " FROM ballast_deliveries d"
        " JOIN ballast_sources s ON s.id = d.source_id"
        " WHERE d.stockpile_id = ? AND d.status = 'accepted'"
        " GROUP BY s.code ORDER BY s.code",
        (row["id"],),
    )
    pending = store.one(
        "SELECT COUNT(*) AS n FROM ballast_deliveries"
        " WHERE stockpile_id = ? AND status = 'pending'",
        (row["id"],),
    )
    last_count = store.one(
        "SELECT * FROM ballast_stocktakes WHERE stockpile_id = ?"
        " ORDER BY at DESC, id DESC",
        (row["id"],),
    )
    blockers = _pile_blockers(store, int(row["id"]))
    problems: list[str] = list(blockers)
    if row["status"] == "active" and held < int(row["min_stock_kg"]):
        problems.append(
            f"stock {format_tonnes(held)} is below the minimum"
            f" {format_tonnes(int(row['min_stock_kg']))}"
        )
    if pending is not None and int(pending["n"]):
        problems.append(f"{int(pending['n'])} deliveries await a decision")
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "station": get_station(store, int(row["station_id"]))["code"],
        "location": row["location"],
        "material": row["material"],
        "keeper": person_code(store, row["keeper_id"]),
        "status": row["status"],
        "capacity_kg": row["capacity_kg"],
        "min_stock_kg": row["min_stock_kg"],
        "balance_kg": held,
        "balance": format_tonnes(held),
        "out_to_jobs_kg": balances["job"],
        "placed_kg": balances["placed"],
        "wasted_kg": balances["wasted"],
        "condemned_kg": balances["disposed"],
        "headroom_kg": int(row["capacity_kg"]) - held,
        "low_stock": row["status"] == "active" and held < int(row["min_stock_kg"]),
        "shortfall_kg": max(0, int(row["min_stock_kg"]) - held),
        "stock_value_cents": _pile_average_value_cents(store, int(row["id"]), held),
        "frozen": bool(blockers),
        "freeze_blockers": blockers,
        "pending_deliveries": int(pending["n"]) if pending else 0,
        "receipts_by_source": [
            {
                "source": r["source"],
                "loads": int(r["loads"]),
                "kg": int(r["kg"]),
                "cost_cents": int(r["cost_cents"]),
            }
            for r in by_source
        ],
        "last_stocktake": last_count["code"] if last_count else None,
        "last_stocktake_status": last_count["status"] if last_count else None,
        "problems": problems,
        "closed_at": row["closed_at"],
        "close_reason": row["close_reason"] or None,
        "notes": row["notes"] or None,
    }


def _delivery_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    source = get_source(store, int(row["source_id"]))
    age_days = (at.date() - _moment(row["delivered_at"]).date()).days
    return {
        "id": row["id"],
        "code": row["code"],
        "source": source["code"],
        "material": source["material"],
        "stockpile": get_stockpile(store, int(row["stockpile_id"]))["code"],
        "weighbridge_ticket": row["weighbridge_ticket"],
        "vehicle_reg": row["vehicle_reg"],
        "gross_kg": row["gross_kg"],
        "tare_kg": row["tare_kg"],
        "net_kg": row["net_kg"],
        "net": format_tonnes(int(row["net_kg"])),
        "contamination_permille": row["contamination_permille"],
        "over_contamination_limit": int(row["contamination_permille"])
        > MAX_CONTAMINATION_PERMILLE,
        "delivered_at": row["delivered_at"],
        "received_by": person_code(store, row["received_by_id"]),
        "status": row["status"],
        "decided_at": row["decided_at"],
        "decided_by": person_code(store, row["decided_by_id"]),
        "decision_reason": row["decision_reason"] or None,
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
        "pending_age_days": age_days if row["status"] == "pending" else None,
        "notes": row["notes"] or None,
    }


def _sleeper_batch_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    balances = sleeper_batch_balances(store, int(row["id"]))
    accounted = sum(balances.values())
    received = parse_stored_date(row["received_on"])
    age_years = (on - received).days // 365
    in_store = balances["store"]
    if in_store == 0 and balances["job"] == 0:
        status = "exhausted"
    elif in_store < LOW_SLEEPER_STORE:
        status = "low"
    else:
        status = "active"
    return {
        "id": row["id"],
        "code": row["code"],
        "supplier": row["supplier"],
        "supplier_batch": row["supplier_batch"],
        "material": row["material"],
        "treatment": row["treatment"],
        "length_mm": row["length_mm"],
        "quantity_received": row["quantity_received"],
        "unit_cost_cents": row["unit_cost_cents"],
        "total_cost_cents": int(row["quantity_received"]) * int(row["unit_cost_cents"]),
        "total_cost": format_money(
            int(row["quantity_received"]) * int(row["unit_cost_cents"])
        ),
        "expected_life_years": row["expected_life_years"],
        "station": get_station(store, int(row["station_id"]))["code"],
        "storage_location": row["storage_location"],
        "received_on": row["received_on"],
        "received_by": person_code(store, row["received_by_id"]),
        "age_years": age_years,
        "status": status,
        "in_store": in_store,
        "out_to_jobs": balances["job"],
        "installed": balances["installed"],
        "scrapped": balances["scrapped"],
        "accounted": accounted,
        "unaccounted": int(row["quantity_received"]) - accounted,
        "installed_value_cents": balances["installed"] * int(row["unit_cost_cents"]),
        "notes": row["notes"] or None,
    }


def _profile_readings(store: Store, profile_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM ballast_profile_readings WHERE profile_id = ?"
        " ORDER BY offset_m",
        (profile_id,),
    )


def _profile_verdict(
    job: dict[str, Any], readings: list[dict[str, Any]]
) -> dict[str, Any]:
    """Depth/cross-level/shoulder verdict against the job's design."""
    planned = int(job["planned_depth_mm"])
    tolerance = int(job["tolerance_mm"])
    depths = [int(r["depth_mm"]) for r in readings]
    failures: list[str] = []
    for reading in readings:
        depth = int(reading["depth_mm"])
        if depth < planned - tolerance:
            failures.append(
                f"offset {reading['offset_m']}m depth {depth}mm is"
                f" below {planned - tolerance}mm"
            )
        elif depth > planned + tolerance:
            failures.append(
                f"offset {reading['offset_m']}m depth {depth}mm is"
                f" above {planned + tolerance}mm"
            )
        if abs(int(reading["cross_level_mm"])) > MAX_CROSS_LEVEL_MM:
            failures.append(
                f"offset {reading['offset_m']}m cross-level"
                f" {reading['cross_level_mm']}mm exceeds"
                f" {MAX_CROSS_LEVEL_MM}mm"
            )
        if int(reading["shoulder_width_mm"]) < MIN_SHOULDER_MM:
            failures.append(
                f"offset {reading['offset_m']}m shoulder"
                f" {reading['shoulder_width_mm']}mm is under"
                f" {MIN_SHOULDER_MM}mm"
            )
    return {
        "reading_count": len(readings),
        "min_depth_mm": min(depths) if depths else None,
        "max_depth_mm": max(depths) if depths else None,
        "average_depth_mm": (sum(depths) // len(depths) if depths else None),
        "max_abs_cross_level_mm": (
            max(abs(int(r["cross_level_mm"])) for r in readings) if readings else None
        ),
        "min_shoulder_mm": (
            min(int(r["shoulder_width_mm"]) for r in readings) if readings else None
        ),
        "within_tolerance": bool(readings) and not failures,
        "failures": failures,
    }


def _profile_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    job = get_job(store, int(row["job_id"]))
    readings = _profile_readings(store, int(row["id"]))
    verdict = _profile_verdict(job, readings)
    return {
        "id": row["id"],
        "code": row["code"],
        "job": job["code"],
        "phase": row["phase"],
        "measured_at": row["measured_at"],
        "measured_by": person_code(store, row["measured_by_id"]),
        "planned_depth_mm": job["planned_depth_mm"],
        "tolerance_mm": job["tolerance_mm"],
        "readings": [
            {
                "offset_m": r["offset_m"],
                "depth_mm": r["depth_mm"],
                "cross_level_mm": r["cross_level_mm"],
                "shoulder_width_mm": r["shoulder_width_mm"],
            }
            for r in readings
        ],
        **verdict,
        "notes": row["notes"] or None,
    }


def _latest_profile(store: Store, job_id: int, phase: str) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM ballast_profiles WHERE job_id = ? AND phase = ?"
        " ORDER BY measured_at DESC, id DESC",
        (job_id, phase),
    )


def _job_quantities(store: Store, job_id: int) -> dict[str, int]:
    """Derived quantities for one job, all from ledgers and loads."""
    stone = job_balances(store, job_id)
    sleepers = sleeper_job_balances(store, job_id)
    excavated = store.one(
        "SELECT COALESCE(SUM(quantity_kg), 0) AS kg"
        " FROM ballast_excavations WHERE job_id = ?",
        (job_id,),
    )
    spoil = store.one(
        "SELECT COALESCE(SUM(quantity_kg), 0) AS kg,"
        " COALESCE(SUM(cost_cents), 0) AS cost, COUNT(*) AS loads"
        " FROM ballast_spoil_loads WHERE job_id = ?",
        (job_id,),
    )
    direct = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS cost"
        " FROM ballast_job_costs WHERE job_id = ?",
        (job_id,),
    )
    placed_value = store.one(
        "SELECT COALESCE(SUM(value_cents), 0) AS cost"
        " FROM ballast_movements WHERE job_id = ? AND kind = 'place'",
        (job_id,),
    )
    sleeper_value = store.one(
        "SELECT COALESCE(SUM(m.installed_delta * b.unit_cost_cents), 0)"
        " AS cost FROM ballast_sleeper_movements m"
        " JOIN ballast_sleeper_batches b ON b.id = m.batch_id"
        " WHERE m.job_id = ?",
        (job_id,),
    )
    tamping = store.one(
        "SELECT COUNT(*) AS n, MAX(at) AS last_at"
        " FROM ballast_tamping_passes WHERE job_id = ?",
        (job_id,),
    )
    excavated_kg = int(excavated["kg"]) if excavated else 0
    spoil_kg = int(spoil["kg"]) if spoil else 0
    return {
        "outstanding_kg": stone["job"],
        "placed_kg": stone["placed"],
        "wasted_kg": stone["wasted"],
        "sleepers_outstanding": sleepers["job"],
        "sleepers_installed": sleepers["installed"],
        "sleepers_scrapped": sleepers["scrapped"],
        "excavated_kg": excavated_kg,
        "spoil_removed_kg": spoil_kg,
        "spoil_outstanding_kg": excavated_kg - spoil_kg,
        "spoil_loads": int(spoil["loads"]) if spoil else 0,
        "spoil_cost_cents": int(spoil["cost"]) if spoil else 0,
        "direct_cost_cents": int(direct["cost"]) if direct else 0,
        "placed_value_cents": (int(placed_value["cost"]) if placed_value else 0),
        "sleeper_value_cents": (int(sleeper_value["cost"]) if sleeper_value else 0),
        "tamping_passes": int(tamping["n"]) if tamping else 0,
    }


def _job_total_cost_cents(quantities: dict[str, int]) -> int:
    return (
        quantities["direct_cost_cents"]
        + quantities["spoil_cost_cents"]
        + quantities["placed_value_cents"]
        + quantities["sleeper_value_cents"]
    )


def _completion_blockers(
    store: Store, job: dict[str, Any], quantities: dict[str, int]
) -> list[str]:
    """Everything still between an in-progress job and sign-off."""
    blockers: list[str] = []
    kind = str(job["kind"])
    if kind in DIGGING_KINDS:
        if _latest_profile(store, int(job["id"]), "before") is None:
            blockers.append("no before-profile recorded")
        if quantities["excavated_kg"] == 0:
            blockers.append("no excavation recorded")
    planned_kg = int(job["planned_ballast_kg"])
    if planned_kg:
        placed = quantities["placed_kg"]
        if placed * PLACED_MIN_DEN < planned_kg * PLACED_MIN_NUM:
            blockers.append(
                f"placed {format_tonnes(placed)} is under 90% of the"
                f" planned {format_tonnes(planned_kg)}"
            )
        if placed * PLACED_MAX_DEN > planned_kg * PLACED_MAX_NUM:
            blockers.append(
                f"placed {format_tonnes(placed)} is over 115% of the"
                f" planned {format_tonnes(planned_kg)}"
            )
    planned_sleepers = int(job["planned_sleepers"])
    if planned_sleepers:
        installed = quantities["sleepers_installed"]
        if installed * PLACED_MIN_DEN < planned_sleepers * PLACED_MIN_NUM:
            blockers.append(
                f"installed {installed} sleepers is under 90% of the"
                f" planned {planned_sleepers}"
            )
        if installed * PLACED_MAX_DEN > planned_sleepers * PLACED_MAX_NUM:
            blockers.append(
                f"installed {installed} sleepers is over 115% of the"
                f" planned {planned_sleepers}"
            )
    if quantities["outstanding_kg"]:
        blockers.append(
            f"{format_tonnes(quantities['outstanding_kg'])} issued"
            " stone is neither placed, returned nor wasted"
        )
    if quantities["sleepers_outstanding"]:
        blockers.append(
            f"{quantities['sleepers_outstanding']} issued sleepers"
            " are neither installed, returned nor scrapped"
        )
    needed_passes = MIN_TAMPING_PASSES[kind]
    if quantities["tamping_passes"] < needed_passes:
        blockers.append(
            f"{quantities['tamping_passes']} tamping passes recorded;"
            f" {kind} owes {needed_passes}"
        )
    excavated = quantities["excavated_kg"]
    outstanding_spoil = quantities["spoil_outstanding_kg"]
    if excavated and (
        outstanding_spoil * SPOIL_REMAINDER_DEN > excavated * SPOIL_REMAINDER_NUM
    ):
        blockers.append(
            f"{format_tonnes(outstanding_spoil)} of excavated spoil"
            " still on site (over the 2% remainder allowed)"
        )
    after = _latest_profile(store, int(job["id"]), "after")
    if after is None:
        blockers.append("no after-profile recorded")
    else:
        verdict = _profile_verdict(job, _profile_readings(store, int(after["id"])))
        if not verdict["within_tolerance"]:
            blockers.append(
                f"after-profile {after['code']} is outside tolerance: "
                + "; ".join(verdict["failures"][:3])
            )
        last_tamp = store.one(
            "SELECT MAX(at) AS last_at FROM ballast_tamping_passes" " WHERE job_id = ?",
            (job["id"],),
        )
        if (
            last_tamp is not None
            and last_tamp["last_at"] is not None
            and str(after["measured_at"]) < str(last_tamp["last_at"])
        ):
            blockers.append(
                "after-profile predates the last tamping pass;"
                " measure the finished bed"
            )
        last_place = store.one(
            "SELECT MAX(at) AS last_at FROM ballast_movements"
            " WHERE job_id = ? AND kind = 'place'",
            (job["id"],),
        )
        if (
            last_place is not None
            and last_place["last_at"] is not None
            and str(after["measured_at"]) < str(last_place["last_at"])
        ):
            blockers.append(
                "after-profile predates the last stone placed;"
                " measure the finished bed"
            )
    worst_settlement = store.one(
        "SELECT COALESCE(MAX(settlement_mm), 0) AS worst"
        " FROM ballast_settlement_readings WHERE job_id = ?",
        (job["id"],),
    )
    if worst_settlement is not None and int(worst_settlement["worst"]) > (
        MAX_SETTLEMENT_MM
    ):
        blockers.append(
            f"settlement of {worst_settlement['worst']}mm recorded;"
            f" over the {MAX_SETTLEMENT_MM}mm sign-off limit"
        )
    return blockers


def _job_view(store: Store, row: dict[str, Any], at: datetime) -> dict[str, Any]:
    section = get_section(store, int(row["section_id"]))
    quantities = _job_quantities(store, int(row["id"]))
    total_cost = _job_total_cost_cents(quantities)
    length_m = int(row["to_m"]) - int(row["from_m"])
    estimate = estimated_ballast_kg(length_m, int(row["planned_depth_mm"]))
    before = _latest_profile(store, int(row["id"]), "before")
    after = _latest_profile(store, int(row["id"]), "after")
    after_verdict = (
        _profile_verdict(row, _profile_readings(store, int(after["id"])))
        if after is not None
        else None
    )
    blockers = (
        _completion_blockers(store, row, quantities)
        if row["status"] == "in_progress"
        else []
    )
    problems: list[str] = list(blockers)
    if row["status"] in ("approved", "in_progress") and (
        str(row["possession_end"]) < format_moment(at)
    ):
        problems.append(
            f"possession ended {row['possession_end']} with the job"
            f" still {row['status']}"
        )
    if int(row["budget_cents"]) and total_cost > int(row["budget_cents"]):
        problems.append(
            f"cost {format_money(total_cost)} is over the"
            f" {format_money(int(row['budget_cents']))} budget"
        )
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "section": section["code"],
        "kind": row["kind"],
        "from_m": row["from_m"],
        "to_m": row["to_m"],
        "length_m": length_m,
        "planned_ballast_kg": row["planned_ballast_kg"],
        "planned_ballast": format_tonnes(int(row["planned_ballast_kg"])),
        "estimated_ballast_kg": estimate,
        "planned_sleepers": row["planned_sleepers"],
        "planned_depth_mm": row["planned_depth_mm"],
        "tolerance_mm": row["tolerance_mm"],
        "possession_start": row["possession_start"],
        "possession_end": row["possession_end"],
        "supervisor": person_code(store, row["supervisor_id"]),
        "budget_cents": row["budget_cents"],
        "budget": format_money(int(row["budget_cents"])),
        "status": row["status"],
        "approved_by": person_code(store, row["approved_by_id"]),
        "approved_at": row["approved_at"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "completed_by": person_code(store, row["completed_by_id"]),
        "overrun_reason": row["overrun_reason"] or None,
        "cancelled_at": row["cancelled_at"],
        "cancel_reason": row["cancel_reason"] or None,
        **quantities,
        "placed_percent_of_plan": (
            round(quantities["placed_kg"] * 100 / int(row["planned_ballast_kg"]), 1)
            if int(row["planned_ballast_kg"])
            else None
        ),
        "total_cost_cents": total_cost,
        "total_cost": format_money(total_cost),
        "budget_variance_cents": int(row["budget_cents"]) - total_cost,
        "cost_per_metre_cents": total_cost // length_m if length_m else 0,
        "min_tamping_passes": MIN_TAMPING_PASSES[str(row["kind"])],
        "before_profile": before["code"] if before else None,
        "after_profile": after["code"] if after else None,
        "after_within_tolerance": (
            after_verdict["within_tolerance"] if after_verdict else None
        ),
        "completion_blockers": blockers,
        "ready_to_complete": row["status"] == "in_progress" and not blockers,
        "problems": problems,
        "notes": row["notes"] or None,
    }


def _stocktake_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "stockpile": get_stockpile(store, int(row["stockpile_id"]))["code"],
        "inspector": person_code(store, row["inspector_id"]),
        "second_checker": person_code(store, row["second_checker_id"]),
        "counted_kg": row["counted_kg"],
        "expected_kg": row["expected_kg"],
        "discrepancy_kg": row["discrepancy_kg"],
        "status": row["status"],
        "at": row["at"],
        "findings": row["findings"] or None,
        "recount_kg": row["recount_kg"],
        "resolved_at": row["resolved_at"],
        "resolved_by": person_code(store, row["resolved_by_id"]),
        "resolution": row["resolution"] or None,
    }


def _movement_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    def code_of(table: str, row_id: Any) -> str | None:
        if row_id is None:
            return None
        found = store.one(
            f"SELECT code FROM {table} WHERE id = ?",  # noqa: S608
            (int(row_id),),
        )
        return str(found["code"]) if found else None

    return {
        "id": row["id"],
        "code": row["code"],
        "stockpile": code_of("ballast_stockpiles", row["stockpile_id"]),
        "other_stockpile": code_of("ballast_stockpiles", row["other_stockpile_id"]),
        "delivery": code_of("ballast_deliveries", row["delivery_id"]),
        "job": code_of("ballast_jobs", row["job_id"]),
        "stocktake": code_of("ballast_stocktakes", row["stocktake_id"]),
        "kind": row["kind"],
        "quantity_kg": row["quantity_kg"],
        "quantity": format_tonnes(int(row["quantity_kg"])),
        "pile_delta": row["pile_delta"],
        "job_delta": row["job_delta"],
        "placed_delta": row["placed_delta"],
        "wasted_delta": row["wasted_delta"],
        "disposed_delta": row["disposed_delta"],
        "value_cents": row["value_cents"],
        "at": row["at"],
        "by": person_code(store, row["by_id"]),
        "reason": row["reason"] or None,
    }


# ------------------------------------------------------------------
# Sources, stockpiles and deliveries.
# ------------------------------------------------------------------


def add_source(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    supplier: str,
    location: str,
    material: str,
    gradation_min_mm: int,
    gradation_max_mm: int,
    max_fines_permille: int = 50,
    price_per_tonne_cents: int = 0,
    haul_distance_m: int = 0,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Register a quarry source; it buys nothing until approved."""
    actor = require_actor(actor)
    at = _now(at)
    code = normalize_code(code, what="ballast source code")
    name = require_text(name, what="source name", max_len=120)
    supplier = require_text(supplier, what="supplier", max_len=120)
    location = require_text(location, what="quarry location", max_len=200)
    require_choice(material, MATERIALS, "material")
    require_int_range(gradation_min_mm, what="gradation_min_mm", low=5, high=60)
    require_int_range(gradation_max_mm, what="gradation_max_mm", low=10, high=90)
    if gradation_max_mm <= gradation_min_mm:
        raise ValidationError(
            f"gradation {gradation_min_mm}/{gradation_max_mm}mm is"
            " empty; the top size must exceed the bottom size"
        )
    require_int_range(max_fines_permille, what="max_fines_permille", low=0, high=200)
    require_int_range(
        price_per_tonne_cents, what="price_per_tonne_cents", low=0, high=10_000_000
    )
    require_int_range(haul_distance_m, what="haul_distance_m", low=0, high=10**7)
    with store.write():
        try:
            source_id = store.execute(
                "INSERT INTO ballast_sources (code, name, supplier,"
                " location, material, gradation_min_mm,"
                " gradation_max_mm, max_fines_permille,"
                " price_per_tonne_cents, haul_distance_m, notes,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    supplier,
                    location,
                    material,
                    gradation_min_mm,
                    gradation_max_mm,
                    max_fines_permille,
                    price_per_tonne_cents,
                    haul_distance_m,
                    notes.strip()[:500],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"ballast source code already exists: {code}"
            ) from exc
        _audit(
            store,
            actor,
            "ballast.source.add",
            "ballast_source",
            source_id,
            {"code": code, "material": material},
        )
        return _source_view(store, get_source(store, source_id), at.date())


def approve_source(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    approved_by_ref: Ref,
    approved_on: date,
    approval_expires_on: date,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Approve (or renew) a source's gradation for a bounded term."""
    actor = require_actor(actor)
    at = _now(at)
    if approval_expires_on <= approved_on:
        raise ValidationError("approval expiry must be after approval")
    if (approval_expires_on - approved_on).days > MAX_APPROVAL_DAYS:
        raise ValidationError(
            "approval runs longer than five years; gradation is"
            " re-proved more often than that"
        )
    if approved_on > at.date():
        raise ValidationError("approval cannot be dated in the future")
    with store.write():
        row = get_source(store, ref)
        approver = get_person(store, approved_by_ref)
        _require_any_competency(store, approver, APPROVER_ROLES, at.date())
        if (
            row["status"] == "approved"
            and row["approval_expires_on"]
            and (approval_expires_on.isoformat() <= str(row["approval_expires_on"]))
        ):
            raise ValidationError(
                f"{row['code']} is already approved until"
                f" {row['approval_expires_on']}; a renewal must extend it"
            )
        store.execute(
            "UPDATE ballast_sources SET status = 'approved',"
            " approved_on = ?, approval_expires_on = ?,"
            " approved_by_id = ?, suspended_reason = '' WHERE id = ?",
            (
                approved_on.isoformat(),
                approval_expires_on.isoformat(),
                approver["id"],
                row["id"],
            ),
        )
        _audit(
            store,
            actor,
            "ballast.source.approve",
            "ballast_source",
            int(row["id"]),
            {"code": row["code"], "expires_on": approval_expires_on.isoformat()},
        )
        return _source_view(store, get_source(store, row["id"]), at.date())


def suspend_source(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    suspended_by_ref: Ref,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Suspend a source; pending loads from it stop being acceptable."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="suspension reason", max_len=300)
    with store.write():
        row = get_source(store, ref)
        check_transition("ballast source", row["status"], "suspended", SOURCE_STATUSES)
        by = get_person(store, suspended_by_ref)
        _require_any_competency(store, by, APPROVER_ROLES, at.date())
        store.execute(
            "UPDATE ballast_sources SET status = 'suspended',"
            " suspended_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        _audit(
            store,
            actor,
            "ballast.source.suspend",
            "ballast_source",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _source_view(store, get_source(store, row["id"]), at.date())


def set_source_price(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    price_per_tonne_cents: int,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Reset the delivered price; accepted loads keep their cost."""
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(
        price_per_tonne_cents, what="price_per_tonne_cents", low=0, high=10_000_000
    )
    with store.write():
        row = get_source(store, ref)
        by = get_person(store, by_ref)
        _require_any_competency(store, by, APPROVER_ROLES, at.date())
        store.execute(
            "UPDATE ballast_sources SET price_per_tonne_cents = ?" " WHERE id = ?",
            (price_per_tonne_cents, row["id"]),
        )
        _audit(
            store,
            actor,
            "ballast.source.price",
            "ballast_source",
            int(row["id"]),
            {"code": row["code"], "price_per_tonne_cents": price_per_tonne_cents},
        )
        return _source_view(store, get_source(store, row["id"]), at.date())


def add_stockpile(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    station_ref: Ref,
    location: str,
    material: str,
    keeper_ref: Ref,
    capacity_kg: int,
    min_stock_kg: int = 0,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Register a stockpile of one material under a named keeper."""
    actor = require_actor(actor)
    at = _now(at)
    code = normalize_code(code, what="stockpile code")
    name = require_text(name, what="stockpile name", max_len=120)
    location = require_text(location, what="pile location", max_len=200)
    require_choice(material, MATERIALS, "material")
    require_int_range(capacity_kg, what="capacity_kg", low=1000, high=10**8)
    require_int_range(min_stock_kg, what="min_stock_kg", low=0, high=10**8)
    if min_stock_kg > capacity_kg:
        raise ValidationError(
            f"minimum stock {format_tonnes(min_stock_kg)} exceeds"
            f" capacity {format_tonnes(capacity_kg)}"
        )
    with store.write():
        station = get_station(store, station_ref)
        if station["status"] == "closed":
            raise ConflictError(
                f"{station['code']} is closed; stone is not stockpiled"
                " at a closed station"
            )
        keeper = get_person(store, keeper_ref)
        _require_any_competency(store, keeper, KEEPER_ROLES, at.date())
        try:
            pile_id = store.execute(
                "INSERT INTO ballast_stockpiles (code, name, station_id,"
                " location, material, capacity_kg, min_stock_kg,"
                " keeper_id, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    station["id"],
                    location,
                    material,
                    capacity_kg,
                    min_stock_kg,
                    keeper["id"],
                    notes.strip()[:500],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"stockpile code already exists: {code}"
            ) from exc
        _audit(
            store,
            actor,
            "ballast.stockpile.add",
            "ballast_stockpile",
            pile_id,
            {"code": code, "station": station["code"]},
        )
        return _pile_view(store, get_stockpile(store, pile_id), at)


def set_stockpile_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Close a pile (empty, decided and counted only) or reopen it."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_stockpile(store, ref)
        check_transition("stockpile", row["status"], status, PILE_STATUSES)
        if status == "closed":
            reason = require_text(reason, what="close reason", max_len=300)
            held = pile_balance_kg(store, int(row["id"]))
            pending = store.one(
                "SELECT COUNT(*) AS n FROM ballast_deliveries"
                " WHERE stockpile_id = ? AND status = 'pending'",
                (row["id"],),
            )
            blockers = _pile_blockers(store, int(row["id"]))
            if held or blockers or (pending and int(pending["n"])):
                raise ConflictError(
                    f"{row['code']} still holds {format_tonnes(held)},"
                    f" has {int(pending['n']) if pending else 0} pending"
                    " deliveries and"
                    f" {'an unresolved stocktake' if blockers else 'no freeze'};"
                    " clear the book before closing"
                )
            store.execute(
                "UPDATE ballast_stockpiles SET status = 'closed',"
                " closed_at = ?, close_reason = ? WHERE id = ?",
                (format_moment(at), reason, row["id"]),
            )
        else:
            station = get_station(store, int(row["station_id"]))
            if station["status"] == "closed":
                raise ConflictError(f"{station['code']} is closed; the pile stays shut")
            store.execute(
                "UPDATE ballast_stockpiles SET status = 'active',"
                " closed_at = NULL, close_reason = '' WHERE id = ?",
                (row["id"],),
            )
        _audit(
            store,
            actor,
            "ballast.stockpile.status",
            "ballast_stockpile",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _pile_view(store, get_stockpile(store, row["id"]), at)


def set_stockpile_limits(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    min_stock_kg: int,
    by_ref: Ref,
    capacity_kg: int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Reset a pile's minimum (and optionally capacity) holding."""
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(min_stock_kg, what="min_stock_kg", low=0, high=10**8)
    if capacity_kg is not None:
        require_int_range(capacity_kg, what="capacity_kg", low=1000, high=10**8)
    with store.write():
        row = get_stockpile(store, ref)
        _require_pile_active(row)
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        new_capacity = (
            capacity_kg if capacity_kg is not None else int(row["capacity_kg"])
        )
        if min_stock_kg > new_capacity:
            raise ValidationError(
                f"minimum stock {format_tonnes(min_stock_kg)} exceeds"
                f" capacity {format_tonnes(new_capacity)}"
            )
        held = pile_balance_kg(store, int(row["id"]))
        if new_capacity < held:
            raise ConflictError(
                f"{row['code']} holds {format_tonnes(held)}; capacity"
                f" cannot be set below the pile at"
                f" {format_tonnes(new_capacity)}"
            )
        store.execute(
            "UPDATE ballast_stockpiles SET min_stock_kg = ?,"
            " capacity_kg = ? WHERE id = ?",
            (min_stock_kg, new_capacity, row["id"]),
        )
        _audit(
            store,
            actor,
            "ballast.stockpile.limits",
            "ballast_stockpile",
            int(row["id"]),
            {"code": row["code"], "min_stock_kg": min_stock_kg},
        )
        return _pile_view(store, get_stockpile(store, row["id"]), at)


def book_delivery(
    store: Store,
    actor: str | None,
    *,
    source_ref: Ref,
    stockpile_ref: Ref,
    weighbridge_ticket: str,
    vehicle_reg: str,
    gross_kg: int,
    tare_kg: int,
    received_by_ref: Ref,
    contamination_permille: int = 0,
    delivered_at: datetime | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Book a weighbridge load in; it is not stock until accepted."""
    actor = require_actor(actor)
    at = _now(at)
    delivered_at = delivered_at or at
    ticket = require_text(weighbridge_ticket, what="weighbridge ticket", max_len=60)
    vehicle = require_text(vehicle_reg, what="vehicle registration", max_len=20)
    require_int_range(gross_kg, what="gross_kg", low=1, high=60_000)
    require_int_range(tare_kg, what="tare_kg", low=1, high=40_000)
    require_int_range(
        contamination_permille, what="contamination_permille", low=0, high=1000
    )
    if gross_kg <= tare_kg:
        raise ValidationError(
            f"gross {gross_kg}kg does not exceed tare {tare_kg}kg;"
            " the weighbridge ticket is wrong"
        )
    if delivered_at > at:
        raise ValidationError("delivery is dated after it was booked in")
    with store.write():
        source = get_source(store, source_ref)
        _require_source_live(source, delivered_at.date())
        pile = get_stockpile(store, stockpile_ref)
        _require_pile_active(pile)
        if pile["material"] != source["material"]:
            raise ConflictError(
                f"{pile['code']} is a {pile['material']} pile;"
                f" {source['code']} supplies {source['material']}"
            )
        receiver = get_person(store, received_by_ref)
        _require_any_competency(store, receiver, KEEPER_ROLES, at.date())
        code = next_code(store, "ballast_deliveries", "BALD")
        try:
            delivery_id = store.execute(
                "INSERT INTO ballast_deliveries (code, source_id,"
                " stockpile_id, weighbridge_ticket, vehicle_reg,"
                " gross_kg, tare_kg, net_kg, contamination_permille,"
                " delivered_at, received_by_id, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    source["id"],
                    pile["id"],
                    ticket,
                    vehicle,
                    gross_kg,
                    tare_kg,
                    gross_kg - tare_kg,
                    contamination_permille,
                    format_moment(delivered_at),
                    receiver["id"],
                    notes.strip()[:500],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"weighbridge ticket already booked: {ticket}"
            ) from exc
        _audit(
            store,
            actor,
            "ballast.delivery.book",
            "ballast_delivery",
            delivery_id,
            {"code": code, "ticket": ticket, "net_kg": gross_kg - tare_kg},
        )
        return _delivery_view(store, get_delivery(store, delivery_id), at)


def decide_delivery(
    store: Store,
    actor: str | None,
    ref: Ref,
    decision: str,
    *,
    decided_by_ref: Ref,
    reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Accept a load onto the pile (ledger + cost) or reject it.

    Acceptance re-checks everything that could have changed since
    booking: the source approval must still be live, the pile
    unfrozen and with room, and the contamination inside the
    limit.  A rejected load never touches the ledger.
    """
    actor = require_actor(actor)
    at = _now(at)
    require_choice(decision, ("accepted", "rejected"), "decision")
    with store.write():
        row = get_delivery(store, ref)
        if row["status"] != "pending":
            raise ConflictError(f"delivery {row['code']} is already {row['status']}")
        if at < _moment(row["delivered_at"]):
            raise ValidationError("decision predates the delivery")
        decider = get_person(store, decided_by_ref)
        _require_any_competency(store, decider, KEEPER_ROLES, at.date())
        pile = get_stockpile(store, int(row["stockpile_id"]))
        if decision == "rejected":
            reason = require_text(reason, what="rejection reason", max_len=300)
            store.execute(
                "UPDATE ballast_deliveries SET status = 'rejected',"
                " decided_at = ?, decided_by_id = ?,"
                " decision_reason = ? WHERE id = ?",
                (format_moment(at), decider["id"], reason, row["id"]),
            )
            _audit(
                store,
                actor,
                "ballast.delivery.reject",
                "ballast_delivery",
                int(row["id"]),
                {"code": row["code"], "reason": reason},
            )
            return _delivery_view(store, get_delivery(store, row["id"]), at)
        source = get_source(store, int(row["source_id"]))
        _require_source_live(source, at.date())
        _require_pile_active(pile)
        _require_pile_unfrozen(store, pile)
        if int(row["contamination_permille"]) > MAX_CONTAMINATION_PERMILLE:
            raise ConflictError(
                f"{row['code']} carries"
                f" {row['contamination_permille']} permille"
                f" contamination, over the {MAX_CONTAMINATION_PERMILLE}"
                " limit; reject the load, do not tip it"
            )
        _require_capacity(store, pile, int(row["net_kg"]), "this load")
        cost = _delivery_cost_cents(
            int(row["net_kg"]), int(source["price_per_tonne_cents"])
        )
        store.execute(
            "UPDATE ballast_deliveries SET status = 'accepted',"
            " decided_at = ?, decided_by_id = ?, decision_reason = ?,"
            " cost_cents = ? WHERE id = ?",
            (format_moment(at), decider["id"], reason.strip()[:300], cost, row["id"]),
        )
        _record_movement(
            store,
            stockpile_id=int(pile["id"]),
            kind="receipt",
            quantity_kg=int(row["net_kg"]),
            at=at,
            by_id=int(decider["id"]),
            delivery_id=int(row["id"]),
            value_cents=cost,
        )
        _audit(
            store,
            actor,
            "ballast.delivery.accept",
            "ballast_delivery",
            int(row["id"]),
            {"code": row["code"], "net_kg": row["net_kg"], "cost_cents": cost},
        )
        return _delivery_view(store, get_delivery(store, row["id"]), at)


def transfer_ballast(
    store: Store,
    actor: str | None,
    *,
    from_stockpile_ref: Ref,
    to_stockpile_ref: Ref,
    quantity_kg: int,
    by_ref: Ref,
    reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Move stone pile to pile as a matched out/in ledger pair."""
    actor = require_actor(actor)
    at = _now(at)
    _kg(quantity_kg)
    with store.write():
        source_pile = get_stockpile(store, from_stockpile_ref)
        dest_pile = get_stockpile(store, to_stockpile_ref)
        if source_pile["id"] == dest_pile["id"]:
            raise ValidationError("transfer needs two different stockpiles")
        if source_pile["material"] != dest_pile["material"]:
            raise ConflictError(
                f"{source_pile['code']} is {source_pile['material']},"
                f" {dest_pile['code']} is {dest_pile['material']};"
                " materials are not mixed"
            )
        for pile in (source_pile, dest_pile):
            _require_pile_active(pile)
            _require_pile_unfrozen(store, pile)
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        held = pile_balance_kg(store, int(source_pile["id"]))
        if quantity_kg > held:
            raise ConflictError(
                f"{source_pile['code']} holds {format_tonnes(held)};"
                f" cannot transfer {format_tonnes(quantity_kg)}"
            )
        _require_capacity(store, dest_pile, quantity_kg, "this transfer")
        value = _pile_average_value_cents(store, int(source_pile["id"]), quantity_kg)
        _record_movement(
            store,
            stockpile_id=int(source_pile["id"]),
            kind="transfer_out",
            quantity_kg=quantity_kg,
            at=at,
            by_id=int(by["id"]),
            other_stockpile_id=int(dest_pile["id"]),
            value_cents=value,
            reason=reason,
        )
        _record_movement(
            store,
            stockpile_id=int(dest_pile["id"]),
            kind="transfer_in",
            quantity_kg=quantity_kg,
            at=at,
            by_id=int(by["id"]),
            other_stockpile_id=int(source_pile["id"]),
            value_cents=value,
            reason=reason,
        )
        _audit(
            store,
            actor,
            "ballast.transfer",
            "ballast_stockpile",
            int(source_pile["id"]),
            {
                "from": source_pile["code"],
                "to": dest_pile["code"],
                "quantity_kg": quantity_kg,
            },
        )
        return {
            "from_stockpile": _pile_view(
                store, get_stockpile(store, source_pile["id"]), at
            ),
            "to_stockpile": _pile_view(
                store, get_stockpile(store, dest_pile["id"]), at
            ),
            "quantity_kg": quantity_kg,
            "value_cents": value,
        }


def condemn_ballast(
    store: Store,
    actor: str | None,
    stockpile_ref: Ref,
    *,
    quantity_kg: int,
    by_ref: Ref,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Write contaminated pile stone off to disposal, with a reason."""
    actor = require_actor(actor)
    at = _now(at)
    _kg(quantity_kg)
    reason = require_text(reason, what="condemnation reason", max_len=300)
    with store.write():
        pile = get_stockpile(store, stockpile_ref)
        _require_pile_active(pile)
        _require_pile_unfrozen(store, pile)
        by = get_person(store, by_ref)
        _require_any_competency(store, by, SIGNOFF_ROLES, at.date())
        held = pile_balance_kg(store, int(pile["id"]))
        if quantity_kg > held:
            raise ConflictError(
                f"{pile['code']} holds {format_tonnes(held)};"
                f" cannot condemn {format_tonnes(quantity_kg)}"
            )
        _record_movement(
            store,
            stockpile_id=int(pile["id"]),
            kind="condemn",
            quantity_kg=quantity_kg,
            at=at,
            by_id=int(by["id"]),
            reason=reason,
        )
        _audit(
            store,
            actor,
            "ballast.condemn",
            "ballast_stockpile",
            int(pile["id"]),
            {"code": pile["code"], "quantity_kg": quantity_kg, "reason": reason},
        )
        return _pile_view(store, get_stockpile(store, pile["id"]), at)


# ------------------------------------------------------------------
# Sleeper batches.
# ------------------------------------------------------------------


def receive_sleepers(
    store: Store,
    actor: str | None,
    *,
    supplier: str,
    supplier_batch: str,
    material: str,
    treatment: str,
    length_mm: int,
    quantity: int,
    station_ref: Ref,
    storage_location: str,
    received_by_ref: Ref,
    unit_cost_cents: int = 0,
    expected_life_years: int | None = None,
    received_on: date | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Book a sleeper batch into store; the ledger starts here."""
    actor = require_actor(actor)
    at = _now(at)
    received_on = received_on or at.date()
    supplier = require_text(supplier, what="supplier", max_len=120)
    supplier_batch = require_text(supplier_batch, what="supplier batch", max_len=60)
    storage_location = require_text(
        storage_location, what="storage location", max_len=200
    )
    require_choice(material, SLEEPER_MATERIALS, "sleeper material")
    if treatment not in SLEEPER_TREATMENTS[material]:
        raise ValidationError(
            f"{material} sleepers take"
            f" {'/'.join(SLEEPER_TREATMENTS[material])} treatment,"
            f" not {treatment!r}"
        )
    require_int_range(length_mm, what="length_mm", low=1800, high=3200)
    require_int_range(quantity, what="quantity", low=1, high=100_000)
    require_int_range(unit_cost_cents, what="unit_cost_cents", low=0, high=10**7)
    low, high = SLEEPER_LIFE_YEARS[material]
    life = expected_life_years if expected_life_years is not None else low
    if not low <= life <= high:
        raise ValidationError(
            f"{material} sleeper life of {life} years is outside the"
            f" plausible {low}-{high} year band"
        )
    if received_on > at.date():
        raise ValidationError("sleeper receipt is dated in the future")
    with store.write():
        station = get_station(store, station_ref)
        if station["status"] == "closed":
            raise ConflictError(
                f"{station['code']} is closed; sleepers are not stored"
                " at a closed station"
            )
        receiver = get_person(store, received_by_ref)
        _require_active(receiver, "receiving sleepers")
        code = next_code(store, "ballast_sleeper_batches", "SLPB")
        try:
            batch_id = store.execute(
                "INSERT INTO ballast_sleeper_batches (code, supplier,"
                " supplier_batch, material, treatment, length_mm,"
                " quantity_received, unit_cost_cents,"
                " expected_life_years, station_id, storage_location,"
                " received_on, received_by_id, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    supplier,
                    supplier_batch,
                    material,
                    treatment,
                    length_mm,
                    quantity,
                    unit_cost_cents,
                    life,
                    station["id"],
                    storage_location,
                    received_on.isoformat(),
                    receiver["id"],
                    notes.strip()[:500],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc,
                f"sleeper batch already booked: {supplier} {supplier_batch}",
            ) from exc
        _record_sleeper_movement(
            store,
            batch_id=batch_id,
            kind="receipt",
            quantity=quantity,
            at=at,
            by_id=int(receiver["id"]),
        )
        _audit(
            store,
            actor,
            "ballast.sleepers.receive",
            "ballast_sleeper_batch",
            batch_id,
            {"code": code, "quantity": quantity},
        )
        return _sleeper_batch_view(store, get_sleeper_batch(store, batch_id), at.date())


def scrap_sleepers(
    store: Store,
    actor: str | None,
    batch_ref: Ref,
    *,
    quantity: int,
    by_ref: Ref,
    reason: str,
    job_ref: Ref | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Scrap sleepers from store, or from a job that drew them."""
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(quantity, what="quantity", low=1, high=100_000)
    reason = require_text(reason, what="scrap reason", max_len=300)
    with store.write():
        batch = get_sleeper_batch(store, batch_ref)
        by = get_person(store, by_ref)
        _require_active(by, "scrapping sleepers")
        balances = sleeper_batch_balances(store, int(batch["id"]))
        if job_ref is None:
            if quantity > balances["store"]:
                raise ConflictError(
                    f"{batch['code']} holds {balances['store']} in"
                    f" store; cannot scrap {quantity}"
                )
            _record_sleeper_movement(
                store,
                batch_id=int(batch["id"]),
                kind="scrap_store",
                quantity=quantity,
                at=at,
                by_id=int(by["id"]),
                reason=reason,
            )
            job_id = None
        else:
            job = get_job(store, job_ref)
            held = _sleeper_job_batch_outstanding(
                store, int(job["id"]), int(batch["id"])
            )
            if quantity > held:
                raise ConflictError(
                    f"{job['code']} holds {held} sleepers of"
                    f" {batch['code']}; cannot scrap {quantity}"
                )
            _record_sleeper_movement(
                store,
                batch_id=int(batch["id"]),
                kind="scrap_job",
                quantity=quantity,
                at=at,
                by_id=int(by["id"]),
                job_id=int(job["id"]),
                reason=reason,
            )
            job_id = int(job["id"])
        _audit(
            store,
            actor,
            "ballast.sleepers.scrap",
            "ballast_sleeper_batch",
            int(batch["id"]),
            {
                "code": batch["code"],
                "quantity": quantity,
                "job_id": job_id,
                "reason": reason,
            },
        )
        return _sleeper_batch_view(
            store, get_sleeper_batch(store, batch["id"]), at.date()
        )


def _sleeper_job_batch_outstanding(store: Store, job_id: int, batch_id: int) -> int:
    sums = _bucket_sums(
        store,
        "ballast_sleeper_movements",
        _SLEEPER_BUCKETS,
        "job_id = ? AND batch_id = ?",
        (job_id, batch_id),
    )
    return sums["job"]


# ------------------------------------------------------------------
# Renewal jobs and their possessions.
# ------------------------------------------------------------------


def _possession_clashes(
    store: Store,
    section_id: int,
    start: datetime,
    end: datetime,
    exclude_job_id: int | None = None,
) -> list[dict[str, Any]]:
    rows = store.all(
        "SELECT * FROM ballast_jobs WHERE section_id = ?"
        " AND status IN ('approved', 'in_progress')"
        " AND possession_start < ? AND possession_end > ?"
        " ORDER BY possession_start, code",
        (section_id, format_moment(end), format_moment(start)),
    )
    return [r for r in rows if r["id"] != exclude_job_id]


def plan_job(
    store: Store,
    actor: str | None,
    *,
    title: str,
    section_ref: Ref,
    kind: str,
    from_m: int,
    to_m: int,
    planned_depth_mm: int,
    possession_start: datetime,
    possession_end: datetime,
    supervisor_ref: Ref,
    planned_ballast_kg: int = 0,
    planned_sleepers: int = 0,
    tolerance_mm: int = 25,
    budget_cents: int = 0,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Plan a renewal job inside one section and one possession.

    The planned tonnage is checked against the bed geometry: a
    full renewal claiming a tenth of the stone its length and
    depth need is a thin bed waiting to happen, and ten times the
    stone is money buried.  Top-ups and spot work are exempt from
    the lower bound because they patch, not rebuild.
    """
    actor = require_actor(actor)
    at = _now(at)
    title = require_text(title, what="job title", max_len=160)
    require_choice(kind, JOB_KINDS, "job kind")
    require_int_range(from_m, what="from_m", low=0, high=10**7)
    require_int_range(to_m, what="to_m", low=1, high=10**7)
    if to_m <= from_m:
        raise ValidationError(f"chainage {from_m}m to {to_m}m is empty")
    require_int_range(planned_depth_mm, what="planned_depth_mm", low=25, high=500)
    require_int_range(tolerance_mm, what="tolerance_mm", low=5, high=100)
    require_int_range(planned_ballast_kg, what="planned_ballast_kg", low=0, high=10**8)
    require_int_range(planned_sleepers, what="planned_sleepers", low=0, high=100_000)
    require_int_range(budget_cents, what="budget_cents", low=0, high=10**10)
    if possession_end <= possession_start:
        raise ValidationError("possession ends before it starts")
    if (possession_end - possession_start) > timedelta(days=31):
        raise ValidationError("possession runs longer than 31 days; split the job")
    if kind in DIGGING_KINDS and planned_depth_mm < 200:
        raise ValidationError(
            f"{kind} rebuilds the bed; planned depth"
            f" {planned_depth_mm}mm is under the 200mm minimum"
        )
    if kind == "top_up" and planned_depth_mm > 200:
        raise ValidationError(
            "a top-up adds at most 200mm; deeper work is reballasting"
        )
    if kind in ("full_renewal", "reballasting", "top_up") and (planned_ballast_kg == 0):
        raise ValidationError(f"{kind} must plan a ballast quantity")
    if kind in ("full_renewal", "sleeper_renewal", "spot_replacement") and (
        planned_sleepers == 0
    ):
        raise ValidationError(f"{kind} must plan a sleeper quantity")
    if kind == "spot_replacement" and to_m - from_m > 500:
        raise ValidationError(
            "spot replacement over more than 500m is a renewal, not a spot"
        )
    length_m = to_m - from_m
    estimate = estimated_ballast_kg(length_m, planned_depth_mm)
    if kind in DIGGING_KINDS and planned_ballast_kg * 2 < estimate:
        raise ValidationError(
            f"planned {format_tonnes(planned_ballast_kg)} is under half"
            f" the {format_tonnes(estimate)} a {length_m}m bed"
            f" {planned_depth_mm}mm deep needs"
        )
    if planned_ballast_kg > estimate * 2 and kind != "top_up":
        raise ValidationError(
            f"planned {format_tonnes(planned_ballast_kg)} is over twice"
            f" the {format_tonnes(estimate)} a {length_m}m bed"
            f" {planned_depth_mm}mm deep needs"
        )
    if planned_sleepers > length_m * 3:
        raise ValidationError(
            f"{planned_sleepers} sleepers in {length_m}m is denser"
            " than one every 333mm; check the quantity"
        )
    with store.write():
        section = get_section(store, section_ref)
        if to_m > int(section["length_m"]):
            raise ValidationError(
                f"chainage to {to_m}m runs past {section['code']},"
                f" which is {section['length_m']}m long"
            )
        supervisor = get_person(store, supervisor_ref)
        _require_any_competency(
            store, supervisor, SUPERVISOR_ROLES, possession_start.date()
        )
        code = next_code(store, "ballast_jobs", "BALJ")
        job_id = store.execute(
            "INSERT INTO ballast_jobs (code, title, section_id, kind,"
            " from_m, to_m, planned_ballast_kg, planned_sleepers,"
            " planned_depth_mm, tolerance_mm, possession_start,"
            " possession_end, supervisor_id, budget_cents, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?)",
            (
                code,
                title,
                section["id"],
                kind,
                from_m,
                to_m,
                planned_ballast_kg,
                planned_sleepers,
                planned_depth_mm,
                tolerance_mm,
                format_moment(possession_start),
                format_moment(possession_end),
                supervisor["id"],
                budget_cents,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "ballast.job.plan",
            "ballast_job",
            job_id,
            {"code": code, "section": section["code"], "kind": kind},
        )
        return _job_view(store, get_job(store, job_id), at)


def approve_job(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    approved_by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Approve a job: possession free, section open, budget named."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        job = get_job(store, ref)
        check_transition("ballast job", job["status"], "approved", JOB_STATUSES)
        approver = get_person(store, approved_by_ref)
        _require_any_competency(store, approver, SIGNOFF_ROLES, at.date())
        if at > _moment(job["possession_start"]):
            raise ConflictError(
                f"{job['code']} possession started"
                f" {job['possession_start']}; approval after the fact"
                " is not approval"
            )
        section = get_section(store, int(job["section_id"]))
        if section["status"] == "closed":
            raise ConflictError(
                f"{section['code']} is closed; no possession is granted"
                " over a closed section"
            )
        supervisor = get_person(store, int(job["supervisor_id"]))
        _require_any_competency(
            store, supervisor, SUPERVISOR_ROLES, _moment(job["possession_start"]).date()
        )
        clashes = _possession_clashes(
            store,
            int(job["section_id"]),
            _moment(job["possession_start"]),
            _moment(job["possession_end"]),
            int(job["id"]),
        )
        if clashes:
            names = ", ".join(str(c["code"]) for c in clashes)
            raise ConflictError(
                f"possession on {section['code']} clashes with {names};"
                " one gang owns a section at a time"
            )
        if int(job["budget_cents"]) == 0:
            raise ConflictError(
                f"{job['code']} has no budget; approve a number," " not a hope"
            )
        store.execute(
            "UPDATE ballast_jobs SET status = 'approved',"
            " approved_by_id = ?, approved_at = ? WHERE id = ?",
            (approver["id"], format_moment(at), job["id"]),
        )
        _audit(
            store,
            actor,
            "ballast.job.approve",
            "ballast_job",
            int(job["id"]),
            {"code": job["code"]},
        )
        return _job_view(store, get_job(store, job["id"]), at)


def start_job(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    started_by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Take the possession: inside the window, baseline measured."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        job = get_job(store, ref)
        check_transition("ballast job", job["status"], "in_progress", JOB_STATUSES)
        starter = get_person(store, started_by_ref)
        _require_any_competency(store, starter, SUPERVISOR_ROLES, at.date())
        if at < _moment(job["possession_start"]):
            raise ConflictError(
                f"{job['code']} possession starts"
                f" {job['possession_start']}; the line is not yours yet"
            )
        if at >= _moment(job["possession_end"]):
            raise ConflictError(
                f"{job['code']} possession ended"
                f" {job['possession_end']}; replan the job"
            )
        if job["kind"] in DIGGING_KINDS and (
            _latest_profile(store, int(job["id"]), "before") is None
        ):
            raise ConflictError(
                f"{job['code']} digs the bed out; record the"
                " before-profile first or the improvement is unprovable"
            )
        store.execute(
            "UPDATE ballast_jobs SET status = 'in_progress',"
            " started_at = ? WHERE id = ?",
            (format_moment(at), job["id"]),
        )
        _audit(
            store,
            actor,
            "ballast.job.start",
            "ballast_job",
            int(job["id"]),
            {"code": job["code"]},
        )
        return _job_view(store, get_job(store, job["id"]), at)


def complete_job(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    completed_by_ref: Ref,
    overrun_reason: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Sign a job off, or name every blocker that stops sign-off.

    The signer is not the supervisor: the person who ran the gang
    does not mark their own homework.  A cost overrun completes
    only with its reason stated on the record.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        job = get_job(store, ref)
        check_transition("ballast job", job["status"], "completed", JOB_STATUSES)
        completer = get_person(store, completed_by_ref)
        _require_any_competency(store, completer, SIGNOFF_ROLES, at.date())
        if int(completer["id"]) == int(job["supervisor_id"]):
            raise ConflictError(
                f"{completer['code']} supervised {job['code']};"
                " sign-off is somebody else's signature"
            )
        quantities = _job_quantities(store, int(job["id"]))
        blockers = _completion_blockers(store, job, quantities)
        if blockers:
            raise ConflictError(
                f"{job['code']} cannot complete: " + "; ".join(blockers)
            )
        total_cost = _job_total_cost_cents(quantities)
        if total_cost > int(job["budget_cents"]):
            overrun_reason = require_text(
                overrun_reason, what="overrun reason", max_len=300
            )
        store.execute(
            "UPDATE ballast_jobs SET status = 'completed',"
            " completed_at = ?, completed_by_id = ?,"
            " overrun_reason = ? WHERE id = ?",
            (
                format_moment(at),
                completer["id"],
                overrun_reason.strip()[:300],
                job["id"],
            ),
        )
        _audit(
            store,
            actor,
            "ballast.job.complete",
            "ballast_job",
            int(job["id"]),
            {"code": job["code"], "total_cost_cents": total_cost},
        )
        return _job_view(store, get_job(store, job["id"]), at)


def cancel_job(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    cancelled_by_ref: Ref,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Cancel a job with nothing outstanding against its name."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="cancel reason", max_len=300)
    with store.write():
        job = get_job(store, ref)
        check_transition("ballast job", job["status"], "cancelled", JOB_STATUSES)
        by = get_person(store, cancelled_by_ref)
        _require_any_competency(store, by, SIGNOFF_ROLES, at.date())
        quantities = _job_quantities(store, int(job["id"]))
        if quantities["outstanding_kg"] or quantities["sleepers_outstanding"]:
            raise ConflictError(
                f"{job['code']} still holds"
                f" {format_tonnes(quantities['outstanding_kg'])} stone"
                f" and {quantities['sleepers_outstanding']} sleepers;"
                " return them before cancelling"
            )
        if quantities["spoil_outstanding_kg"] > 0:
            raise ConflictError(
                f"{job['code']} has"
                f" {format_tonnes(quantities['spoil_outstanding_kg'])}"
                " spoil on site; clear it before cancelling"
            )
        store.execute(
            "UPDATE ballast_jobs SET status = 'cancelled',"
            " cancelled_at = ?, cancel_reason = ? WHERE id = ?",
            (format_moment(at), reason, job["id"]),
        )
        _audit(
            store,
            actor,
            "ballast.job.cancel",
            "ballast_job",
            int(job["id"]),
            {"code": job["code"], "reason": reason},
        )
        return _job_view(store, get_job(store, job["id"]), at)


def _require_job_drawable(job: dict[str, Any]) -> None:
    if job["status"] not in ("approved", "in_progress"):
        raise ConflictError(
            f"job {job['code']} is {job['status']}; material is drawn"
            " only for approved or running jobs"
        )


def _require_job_running(job: dict[str, Any], what: str) -> None:
    if job["status"] != "in_progress":
        raise ConflictError(
            f"job {job['code']} is {job['status']}; {what} happens"
            " inside the possession, not before it"
        )


def issue_ballast(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    stockpile_ref: Ref,
    quantity_kg: int,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Issue stone from a pile to a job, capped near the plan."""
    actor = require_actor(actor)
    at = _now(at)
    _kg(quantity_kg)
    with store.write():
        job = get_job(store, job_ref)
        _require_job_drawable(job)
        pile = get_stockpile(store, stockpile_ref)
        _require_pile_active(pile)
        _require_pile_unfrozen(store, pile)
        by = get_person(store, by_ref)
        _require_any_competency(store, by, KEEPER_ROLES, at.date())
        planned = int(job["planned_ballast_kg"])
        if planned == 0:
            raise ConflictError(
                f"{job['code']} plans no ballast; stone is not issued"
                " against a sleeper-only job"
            )
        quantities = _job_quantities(store, int(job["id"]))
        drawn = (
            quantities["outstanding_kg"]
            + quantities["placed_kg"]
            + quantities["wasted_kg"]
        )
        if (drawn + quantity_kg) * ISSUE_MAX_DEN > planned * ISSUE_MAX_NUM:
            raise ConflictError(
                f"{job['code']} has drawn {format_tonnes(drawn)} of"
                f" {format_tonnes(planned)} planned; issuing"
                f" {format_tonnes(quantity_kg)} passes the 115% cap"
            )
        held = pile_balance_kg(store, int(pile["id"]))
        if quantity_kg > held:
            raise ConflictError(
                f"{pile['code']} holds {format_tonnes(held)};"
                f" cannot issue {format_tonnes(quantity_kg)}"
            )
        _record_movement(
            store,
            stockpile_id=int(pile["id"]),
            kind="issue",
            quantity_kg=quantity_kg,
            at=at,
            by_id=int(by["id"]),
            job_id=int(job["id"]),
            value_cents=_pile_average_value_cents(store, int(pile["id"]), quantity_kg),
        )
        _audit(
            store,
            actor,
            "ballast.issue",
            "ballast_job",
            int(job["id"]),
            {
                "code": job["code"],
                "stockpile": pile["code"],
                "quantity_kg": quantity_kg,
            },
        )
        return _job_view(store, get_job(store, job["id"]), at)


def _job_pile_movement(
    store: Store,
    actor: str,
    *,
    job_ref: Ref,
    stockpile_ref: Ref,
    quantity_kg: int,
    by_ref: Ref,
    kind: str,
    reason: str,
    at: datetime,
) -> dict[str, Any]:
    """Shared body for place/return/waste against one pile's issue."""
    with store.write():
        job = get_job(store, job_ref)
        if kind == "return":
            _require_job_drawable(job)
        else:
            _require_job_running(
                job, "placing stone" if kind == "place" else "wasting stone"
            )
        pile = get_stockpile(store, stockpile_ref)
        if kind == "return":
            _require_pile_active(pile)
            _require_pile_unfrozen(store, pile)
            _require_capacity(store, pile, quantity_kg, "this return")
        by = get_person(store, by_ref)
        _require_active(by, "permanent-way work")
        held = job_pile_outstanding_kg(store, int(job["id"]), int(pile["id"]))
        if quantity_kg > held:
            raise ConflictError(
                f"{job['code']} holds {format_tonnes(held)} from"
                f" {pile['code']}; cannot {kind}"
                f" {format_tonnes(quantity_kg)}"
            )
        value = (
            _pile_average_value_cents(store, int(pile["id"]), quantity_kg)
            if kind == "place"
            else 0
        )
        _record_movement(
            store,
            stockpile_id=int(pile["id"]),
            kind=kind,
            quantity_kg=quantity_kg,
            at=at,
            by_id=int(by["id"]),
            job_id=int(job["id"]),
            value_cents=value,
            reason=reason,
        )
        _audit(
            store,
            actor,
            f"ballast.{kind}",
            "ballast_job",
            int(job["id"]),
            {
                "code": job["code"],
                "stockpile": pile["code"],
                "quantity_kg": quantity_kg,
                "reason": reason,
            },
        )
        return _job_view(store, get_job(store, job["id"]), at)


def place_ballast(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    stockpile_ref: Ref,
    quantity_kg: int,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Place issued stone in the track; its value lands on the job."""
    actor = require_actor(actor)
    _kg(quantity_kg)
    return _job_pile_movement(
        store,
        actor,
        job_ref=job_ref,
        stockpile_ref=stockpile_ref,
        quantity_kg=quantity_kg,
        by_ref=by_ref,
        kind="place",
        reason="",
        at=_now(at),
    )


def return_ballast(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    stockpile_ref: Ref,
    quantity_kg: int,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Return surplus issued stone to the pile it came from."""
    actor = require_actor(actor)
    _kg(quantity_kg)
    return _job_pile_movement(
        store,
        actor,
        job_ref=job_ref,
        stockpile_ref=stockpile_ref,
        quantity_kg=quantity_kg,
        by_ref=by_ref,
        kind="return",
        reason="",
        at=_now(at),
    )


def waste_ballast(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    stockpile_ref: Ref,
    quantity_kg: int,
    by_ref: Ref,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Write issued stone off as spilled/fouled, with a reason."""
    actor = require_actor(actor)
    _kg(quantity_kg)
    reason = require_text(reason, what="waste reason", max_len=300)
    return _job_pile_movement(
        store,
        actor,
        job_ref=job_ref,
        stockpile_ref=stockpile_ref,
        quantity_kg=quantity_kg,
        by_ref=by_ref,
        kind="waste",
        reason=reason,
        at=_now(at),
    )


def issue_sleepers(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    batch_ref: Ref,
    quantity: int,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Issue sleepers from a batch to a job, capped near the plan."""
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(quantity, what="quantity", low=1, high=100_000)
    with store.write():
        job = get_job(store, job_ref)
        _require_job_drawable(job)
        batch = get_sleeper_batch(store, batch_ref)
        by = get_person(store, by_ref)
        _require_active(by, "issuing sleepers")
        planned = int(job["planned_sleepers"])
        if planned == 0:
            raise ConflictError(f"{job['code']} plans no sleepers; none are issued")
        quantities = _job_quantities(store, int(job["id"]))
        drawn = (
            quantities["sleepers_outstanding"]
            + quantities["sleepers_installed"]
            + quantities["sleepers_scrapped"]
        )
        if (drawn + quantity) * ISSUE_MAX_DEN > planned * ISSUE_MAX_NUM:
            raise ConflictError(
                f"{job['code']} has drawn {drawn} of {planned}"
                f" planned sleepers; issuing {quantity} passes"
                " the 115% cap"
            )
        balances = sleeper_batch_balances(store, int(batch["id"]))
        if quantity > balances["store"]:
            raise ConflictError(
                f"{batch['code']} holds {balances['store']} in store;"
                f" cannot issue {quantity}"
            )
        _record_sleeper_movement(
            store,
            batch_id=int(batch["id"]),
            kind="issue",
            quantity=quantity,
            at=at,
            by_id=int(by["id"]),
            job_id=int(job["id"]),
        )
        _audit(
            store,
            actor,
            "ballast.sleepers.issue",
            "ballast_job",
            int(job["id"]),
            {"code": job["code"], "batch": batch["code"], "quantity": quantity},
        )
        return _job_view(store, get_job(store, job["id"]), at)


def _sleeper_job_movement(
    store: Store,
    actor: str,
    *,
    job_ref: Ref,
    batch_ref: Ref,
    quantity: int,
    by_ref: Ref,
    kind: str,
    at: datetime,
) -> dict[str, Any]:
    with store.write():
        job = get_job(store, job_ref)
        if kind == "return":
            _require_job_drawable(job)
        else:
            _require_job_running(job, "installing sleepers")
        batch = get_sleeper_batch(store, batch_ref)
        by = get_person(store, by_ref)
        _require_active(by, "permanent-way work")
        held = _sleeper_job_batch_outstanding(store, int(job["id"]), int(batch["id"]))
        if quantity > held:
            raise ConflictError(
                f"{job['code']} holds {held} sleepers of"
                f" {batch['code']}; cannot {kind} {quantity}"
            )
        _record_sleeper_movement(
            store,
            batch_id=int(batch["id"]),
            kind=kind,
            quantity=quantity,
            at=at,
            by_id=int(by["id"]),
            job_id=int(job["id"]),
        )
        _audit(
            store,
            actor,
            f"ballast.sleepers.{kind}",
            "ballast_job",
            int(job["id"]),
            {"code": job["code"], "batch": batch["code"], "quantity": quantity},
        )
        return _job_view(store, get_job(store, job["id"]), at)


def install_sleepers(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    batch_ref: Ref,
    quantity: int,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Install issued sleepers in the track."""
    actor = require_actor(actor)
    require_int_range(quantity, what="quantity", low=1, high=100_000)
    return _sleeper_job_movement(
        store,
        actor,
        job_ref=job_ref,
        batch_ref=batch_ref,
        quantity=quantity,
        by_ref=by_ref,
        kind="install",
        at=_now(at),
    )


def return_sleepers(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    batch_ref: Ref,
    quantity: int,
    by_ref: Ref,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Return surplus issued sleepers to store."""
    actor = require_actor(actor)
    require_int_range(quantity, what="quantity", low=1, high=100_000)
    return _sleeper_job_movement(
        store,
        actor,
        job_ref=job_ref,
        batch_ref=batch_ref,
        quantity=quantity,
        by_ref=by_ref,
        kind="return",
        at=_now(at),
    )


# ------------------------------------------------------------------
# Profiles, tamping, settlement, excavation and spoil.
# ------------------------------------------------------------------


def record_profile(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    phase: str,
    readings: list[tuple[int, int, int, int]],
    measured_by_ref: Ref,
    measured_at: datetime | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record a depth profile: (offset_m, depth, cross, shoulder).

    Readings must cover the job -- at least three, spread from
    near the start to near the end -- because a profile of the
    easy middle proves nothing about the ends.  A before-profile
    belongs to planning/approval, an after-profile to the
    possession itself.
    """
    actor = require_actor(actor)
    at = _now(at)
    measured_at = measured_at or at
    require_choice(phase, PROFILE_PHASES, "profile phase")
    if len(readings) < 3:
        raise ValidationError("a profile needs at least three readings along the job")
    offsets = [r[0] for r in readings]
    if offsets != sorted(offsets) or len(set(offsets)) != len(offsets):
        raise ValidationError("profile offsets must rise without repeats")
    for offset, depth, cross, shoulder in readings:
        require_int_range(offset, what="offset_m", low=0, high=10**7)
        require_int_range(depth, what="depth_mm", low=0, high=800)
        require_int_range(cross, what="cross_level_mm", low=-200, high=200)
        require_int_range(shoulder, what="shoulder_width_mm", low=0, high=2000)
    with store.write():
        job = get_job(store, job_ref)
        length_m = int(job["to_m"]) - int(job["from_m"])
        if offsets[-1] > length_m:
            raise ValidationError(
                f"offset {offsets[-1]}m runs past {job['code']},"
                f" which is {length_m}m long"
            )
        if offsets[0] > 25 or offsets[-1] < length_m - 25:
            raise ValidationError(
                "profile readings must cover the job from within 25m" " of each end"
            )
        if phase == "before" and job["status"] not in (
            "planned",
            "approved",
            "in_progress",
        ):
            raise ConflictError(
                f"job {job['code']} is {job['status']}; a before-profile"
                " now proves nothing"
            )
        if phase in ("interim", "after"):
            _require_job_running(job, f"an {phase}-profile")
        measurer = get_person(store, measured_by_ref)
        _require_any_competency(store, measurer, MEASURER_ROLES, measured_at.date())
        code = next_code(store, "ballast_profiles", "BALP")
        profile_id = store.execute(
            "INSERT INTO ballast_profiles (code, job_id, phase,"
            " measured_at, measured_by_id, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                job["id"],
                phase,
                format_moment(measured_at),
                measurer["id"],
                notes.strip()[:500],
                now_iso(),
            ),
        )
        for offset, depth, cross, shoulder in readings:
            store.execute(
                "INSERT INTO ballast_profile_readings (profile_id,"
                " offset_m, depth_mm, cross_level_mm,"
                " shoulder_width_mm, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (profile_id, offset, depth, cross, shoulder, now_iso()),
            )
        _audit(
            store,
            actor,
            "ballast.profile.record",
            "ballast_profile",
            profile_id,
            {"code": code, "job": job["code"], "phase": phase},
        )
        return _profile_view(store, get_profile(store, profile_id))


def record_tamping(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    machine: str,
    operator_ref: Ref,
    from_offset_m: int,
    to_offset_m: int,
    lift_mm: int,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record one tamping pass by a competent machine operator."""
    actor = require_actor(actor)
    at = _now(at)
    machine = require_text(machine, what="machine", max_len=80)
    require_int_range(from_offset_m, what="from_offset_m", low=0, high=10**7)
    require_int_range(to_offset_m, what="to_offset_m", low=1, high=10**7)
    require_int_range(lift_mm, what="lift_mm", low=0, high=80)
    if to_offset_m <= from_offset_m:
        raise ValidationError("tamping pass covers no length")
    with store.write():
        job = get_job(store, job_ref)
        _require_job_running(job, "tamping")
        length_m = int(job["to_m"]) - int(job["from_m"])
        if to_offset_m > length_m:
            raise ValidationError(
                f"tamping to {to_offset_m}m runs past {job['code']},"
                f" which is {length_m}m long"
            )
        operator = get_person(store, operator_ref)
        _require_any_competency(store, operator, OPERATOR_ROLES, at.date())
        previous = store.one(
            "SELECT COUNT(*) AS n, MAX(at) AS last_at"
            " FROM ballast_tamping_passes WHERE job_id = ?",
            (job["id"],),
        )
        if (
            previous is not None
            and previous["last_at"] is not None
            and format_moment(at) < str(previous["last_at"])
        ):
            raise ValidationError("tamping pass is dated before the previous pass")
        pass_number = (int(previous["n"]) if previous else 0) + 1
        code = next_code(store, "ballast_tamping_passes", "BALT")
        pass_id = store.execute(
            "INSERT INTO ballast_tamping_passes (code, job_id,"
            " pass_number, machine, operator_id, at, from_offset_m,"
            " to_offset_m, lift_mm, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                job["id"],
                pass_number,
                machine,
                operator["id"],
                format_moment(at),
                from_offset_m,
                to_offset_m,
                lift_mm,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "ballast.tamping.record",
            "ballast_job",
            int(job["id"]),
            {"code": code, "job": job["code"], "pass_number": pass_number},
        )
        row = store.one("SELECT * FROM ballast_tamping_passes WHERE id = ?", (pass_id,))
        assert row is not None  # noqa: S101 - just inserted
        return {
            "id": row["id"],
            "code": row["code"],
            "job": job["code"],
            "pass_number": row["pass_number"],
            "machine": row["machine"],
            "operator": person_code(store, row["operator_id"]),
            "at": row["at"],
            "from_offset_m": row["from_offset_m"],
            "to_offset_m": row["to_offset_m"],
            "length_m": int(row["to_offset_m"]) - int(row["from_offset_m"]),
            "lift_mm": row["lift_mm"],
            "notes": row["notes"] or None,
        }


def record_settlement(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    offset_m: int,
    settlement_mm: int,
    measured_by_ref: Ref,
    measured_at: datetime | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record cumulative settlement at one offset after tamping.

    Settlement is cumulative: a later reading at the same offset
    smaller than the last is a measuring error, not the track
    rising.  Readings continue after completion as monitoring.
    """
    actor = require_actor(actor)
    at = _now(at)
    measured_at = measured_at or at
    require_int_range(offset_m, what="offset_m", low=0, high=10**7)
    require_int_range(settlement_mm, what="settlement_mm", low=0, high=300)
    with store.write():
        job = get_job(store, job_ref)
        if job["status"] not in ("in_progress", "completed"):
            raise ConflictError(
                f"job {job['code']} is {job['status']}; settlement"
                " is measured on tamped track"
            )
        length_m = int(job["to_m"]) - int(job["from_m"])
        if offset_m > length_m:
            raise ValidationError(
                f"offset {offset_m}m runs past {job['code']},"
                f" which is {length_m}m long"
            )
        passes = store.one(
            "SELECT MAX(at) AS last_at FROM ballast_tamping_passes" " WHERE job_id = ?",
            (job["id"],),
        )
        if passes is None or passes["last_at"] is None:
            raise ConflictError(
                f"{job['code']} has no tamping pass; there is no"
                " consolidated bed to settle"
            )
        if format_moment(measured_at) < str(passes["last_at"]):
            raise ValidationError("settlement reading predates the last tamping pass")
        measurer = get_person(store, measured_by_ref)
        _require_any_competency(store, measurer, MEASURER_ROLES, measured_at.date())
        previous = store.one(
            "SELECT settlement_mm, measured_at"
            " FROM ballast_settlement_readings"
            " WHERE job_id = ? AND offset_m = ?"
            " ORDER BY measured_at DESC, id DESC",
            (job["id"], offset_m),
        )
        if previous is not None:
            if format_moment(measured_at) < str(previous["measured_at"]):
                raise ValidationError(
                    "settlement reading predates the previous reading" " at this offset"
                )
            if settlement_mm < int(previous["settlement_mm"]):
                raise ConflictError(
                    f"settlement at {offset_m}m was"
                    f" {previous['settlement_mm']}mm; cumulative"
                    f" settlement does not fall to {settlement_mm}mm"
                )
        code = next_code(store, "ballast_settlement_readings", "BALS")
        reading_id = store.execute(
            "INSERT INTO ballast_settlement_readings (code, job_id,"
            " offset_m, measured_at, measured_by_id, settlement_mm,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                job["id"],
                offset_m,
                format_moment(measured_at),
                measurer["id"],
                settlement_mm,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "ballast.settlement.record",
            "ballast_job",
            int(job["id"]),
            {"code": code, "job": job["code"], "settlement_mm": settlement_mm},
        )
        return {
            "id": reading_id,
            "code": code,
            "job": job["code"],
            "offset_m": offset_m,
            "measured_at": format_moment(measured_at),
            "measured_by": person_code(store, measurer["id"]),
            "settlement_mm": settlement_mm,
            "warning": settlement_mm > SETTLEMENT_WARN_MM,
            "over_signoff_limit": settlement_mm > MAX_SETTLEMENT_MM,
            "notes": notes.strip()[:500] or None,
        }


def record_excavation(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    quantity_kg: int,
    depth_mm: int,
    by_ref: Ref,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record fouled stone dug out; spoil out is capped by this."""
    actor = require_actor(actor)
    at = _now(at)
    _kg(quantity_kg)
    require_int_range(depth_mm, what="depth_mm", low=25, high=800)
    with store.write():
        job = get_job(store, job_ref)
        _require_job_running(job, "excavation")
        by = get_person(store, by_ref)
        _require_active(by, "excavation")
        code = next_code(store, "ballast_excavations", "BALX")
        excavation_id = store.execute(
            "INSERT INTO ballast_excavations (code, job_id,"
            " quantity_kg, depth_mm, at, by_id, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                job["id"],
                quantity_kg,
                depth_mm,
                format_moment(at),
                by["id"],
                notes.strip()[:500],
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "ballast.excavation.record",
            "ballast_job",
            int(job["id"]),
            {"code": code, "job": job["code"], "quantity_kg": quantity_kg},
        )
        quantities = _job_quantities(store, int(job["id"]))
        return {
            "id": excavation_id,
            "code": code,
            "job": job["code"],
            "quantity_kg": quantity_kg,
            "quantity": format_tonnes(quantity_kg),
            "depth_mm": depth_mm,
            "at": format_moment(at),
            "by": person_code(store, by["id"]),
            "excavated_kg": quantities["excavated_kg"],
            "spoil_outstanding_kg": quantities["spoil_outstanding_kg"],
            "notes": notes.strip()[:500] or None,
        }


def remove_spoil(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    quantity_kg: int,
    carrier: str,
    destination: str,
    waste_transfer_note: str,
    removed_by_ref: Ref,
    contaminated: bool = False,
    carrier_licence: str = "",
    cost_cents: int = 0,
    removed_at: datetime | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Send one spoil load away under a waste transfer note.

    Spoil out never exceeds spoil excavated: a load that would
    take the total past the dig is either fresh stone leaving by
    the back gate or a bookkeeping error, and both stop here.
    Contaminated spoil travels only with a licensed carrier.
    """
    actor = require_actor(actor)
    at = _now(at)
    removed_at = removed_at or at
    _kg(quantity_kg, high=45_000)
    carrier = require_text(carrier, what="carrier", max_len=120)
    destination = require_text(destination, what="destination", max_len=160)
    note_ref = require_text(waste_transfer_note, what="waste transfer note", max_len=60)
    require_int_range(cost_cents, what="cost_cents", low=0, high=10**9)
    if contaminated and not carrier_licence.strip():
        raise ValidationError(
            "contaminated spoil needs the carrier's licence reference"
        )
    with store.write():
        job = get_job(store, job_ref)
        if job["status"] not in ("in_progress", "completed"):
            raise ConflictError(
                f"job {job['code']} is {job['status']}; spoil leaves"
                " during or after the possession"
            )
        by = get_person(store, removed_by_ref)
        _require_active(by, "spoil removal")
        quantities = _job_quantities(store, int(job["id"]))
        if quantity_kg > quantities["spoil_outstanding_kg"]:
            raise ConflictError(
                f"{job['code']} excavated"
                f" {format_tonnes(quantities['excavated_kg'])} and"
                f" {format_tonnes(quantities['spoil_removed_kg'])}"
                " has already left; a load of"
                f" {format_tonnes(quantity_kg)} exceeds the spoil"
                " on site"
            )
        code = next_code(store, "ballast_spoil_loads", "BALW")
        try:
            load_id = store.execute(
                "INSERT INTO ballast_spoil_loads (code, job_id,"
                " quantity_kg, carrier, carrier_licence, destination,"
                " waste_transfer_note, contaminated, cost_cents,"
                " removed_at, removed_by_id, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    job["id"],
                    quantity_kg,
                    carrier,
                    carrier_licence.strip()[:60],
                    destination,
                    note_ref,
                    1 if contaminated else 0,
                    cost_cents,
                    format_moment(removed_at),
                    by["id"],
                    notes.strip()[:500],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"waste transfer note already used: {note_ref}"
            ) from exc
        _audit(
            store,
            actor,
            "ballast.spoil.remove",
            "ballast_job",
            int(job["id"]),
            {
                "code": code,
                "job": job["code"],
                "quantity_kg": quantity_kg,
                "note": note_ref,
            },
        )
        quantities = _job_quantities(store, int(job["id"]))
        return {
            "id": load_id,
            "code": code,
            "job": job["code"],
            "quantity_kg": quantity_kg,
            "quantity": format_tonnes(quantity_kg),
            "carrier": carrier,
            "carrier_licence": carrier_licence.strip()[:60] or None,
            "destination": destination,
            "waste_transfer_note": note_ref,
            "contaminated": contaminated,
            "cost_cents": cost_cents,
            "cost": format_money(cost_cents),
            "removed_at": format_moment(removed_at),
            "removed_by": person_code(store, by["id"]),
            "spoil_outstanding_kg": quantities["spoil_outstanding_kg"],
            "notes": notes.strip()[:500] or None,
        }


def add_job_cost(
    store: Store,
    actor: str | None,
    *,
    job_ref: Ref,
    kind: str,
    description: str,
    amount_cents: int,
    recorded_by_ref: Ref,
    supplier: str = "",
    incurred_on: date | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record a direct job cost (plant, labour, haulage, ...)."""
    actor = require_actor(actor)
    at = _now(at)
    incurred_on = incurred_on or at.date()
    require_choice(kind, COST_KINDS, "cost kind")
    description = require_text(description, what="description", max_len=200)
    require_int_range(amount_cents, what="amount_cents", low=1, high=10**10)
    if incurred_on > at.date():
        raise ValidationError("cost is incurred in the future")
    with store.write():
        job = get_job(store, job_ref)
        if job["status"] == "cancelled":
            raise ConflictError(f"job {job['code']} is cancelled; costs stop with it")
        by = get_person(store, recorded_by_ref)
        _require_active(by, "recording costs")
        code = next_code(store, "ballast_job_costs", "BALC")
        cost_id = store.execute(
            "INSERT INTO ballast_job_costs (code, job_id, kind,"
            " description, amount_cents, supplier, incurred_on,"
            " recorded_by_id, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                job["id"],
                kind,
                description,
                amount_cents,
                supplier.strip()[:120],
                incurred_on.isoformat(),
                by["id"],
                notes.strip()[:500],
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "ballast.job.cost",
            "ballast_job",
            int(job["id"]),
            {
                "code": code,
                "job": job["code"],
                "kind": kind,
                "amount_cents": amount_cents,
            },
        )
        quantities = _job_quantities(store, int(job["id"]))
        return {
            "id": cost_id,
            "code": code,
            "job": job["code"],
            "kind": kind,
            "description": description,
            "amount_cents": amount_cents,
            "amount": format_money(amount_cents),
            "supplier": supplier.strip()[:120] or None,
            "incurred_on": incurred_on.isoformat(),
            "recorded_by": person_code(store, by["id"]),
            "job_total_cost_cents": _job_total_cost_cents(quantities),
            "notes": notes.strip()[:500] or None,
        }


# ------------------------------------------------------------------
# Stocktakes: a discrepancy freezes the pile until settled.
# ------------------------------------------------------------------


def record_stocktake(
    store: Store,
    actor: str | None,
    *,
    stockpile_ref: Ref,
    counted_kg: int,
    inspector_ref: Ref,
    second_checker_ref: Ref,
    findings: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Count a pile with two people; a discrepancy freezes it."""
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(counted_kg, what="counted_kg", low=0, high=10**8)
    with store.write():
        pile = get_stockpile(store, stockpile_ref)
        _require_pile_active(pile)
        if _open_stocktake(store, int(pile["id"])) is not None:
            raise ConflictError(
                f"{pile['code']} already has an unresolved stocktake;"
                " settle it before counting again"
            )
        inspector = get_person(store, inspector_ref)
        checker = get_person(store, second_checker_ref)
        if inspector["id"] == checker["id"]:
            raise ValidationError(
                "a stocktake needs two people; the second checker"
                " cannot be the inspector"
            )
        _require_active(inspector, "stocktaking")
        _require_active(checker, "stocktaking")
        expected = pile_balance_kg(store, int(pile["id"]))
        discrepancy = counted_kg - expected
        status = "closed" if discrepancy == 0 else "open"
        code = next_code(store, "ballast_stocktakes", "BALN")
        stocktake_id = store.execute(
            "INSERT INTO ballast_stocktakes (code, stockpile_id,"
            " inspector_id, second_checker_id, counted_kg,"
            " expected_kg, discrepancy_kg, status, at, findings,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                pile["id"],
                inspector["id"],
                checker["id"],
                counted_kg,
                expected,
                discrepancy,
                status,
                format_moment(at),
                findings.strip()[:500],
                now_iso(),
            ),
        )
        _audit(
            store,
            actor,
            "ballast.stocktake.record",
            "ballast_stocktake",
            stocktake_id,
            {"code": code, "stockpile": pile["code"], "discrepancy_kg": discrepancy},
        )
        return _stocktake_view(store, get_stocktake(store, stocktake_id))


def resolve_stocktake(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    resolved_by_ref: Ref,
    resolution: str,
    recount_kg: int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Settle a discrepancy: recount to the book, or adjust to count.

    With ``recount_kg`` the pile is recounted and must agree with
    the ledger, leaving it untouched.  Without one, the counted
    figure is accepted and the ledger takes the adjustment, so
    the book and the pile agree from that moment.
    """
    actor = require_actor(actor)
    at = _now(at)
    resolution = require_text(resolution, what="resolution", max_len=300)
    if recount_kg is not None:
        require_int_range(recount_kg, what="recount_kg", low=0, high=10**8)
    with store.write():
        row = get_stocktake(store, ref)
        if row["status"] != "open":
            raise ConflictError(
                f"stocktake {row['code']} is {row['status']};"
                " only an open discrepancy resolves"
            )
        if at < _moment(row["at"]):
            raise ValidationError("resolution predates the stocktake")
        resolver = get_person(store, resolved_by_ref)
        _require_any_competency(store, resolver, SIGNOFF_ROLES, at.date())
        if int(resolver["id"]) == int(row["inspector_id"]):
            raise ConflictError(
                f"{resolver['code']} counted {row['code']};"
                " settlement is somebody else's signature"
            )
        pile = get_stockpile(store, int(row["stockpile_id"]))
        if recount_kg is not None:
            if recount_kg != int(row["expected_kg"]):
                raise ConflictError(
                    f"recount {format_tonnes(recount_kg)} still does"
                    f" not agree with the book"
                    f" {format_tonnes(int(row['expected_kg']))};"
                    " the pile stays frozen"
                )
        else:
            discrepancy = int(row["discrepancy_kg"])
            _record_movement(
                store,
                stockpile_id=int(pile["id"]),
                kind="stocktake_adjustment",
                quantity_kg=abs(discrepancy),
                at=at,
                by_id=int(resolver["id"]),
                stocktake_id=int(row["id"]),
                deltas={"pile": discrepancy},
                reason=resolution,
            )
        store.execute(
            "UPDATE ballast_stocktakes SET status = 'resolved',"
            " recount_kg = ?, resolved_at = ?, resolved_by_id = ?,"
            " resolution = ? WHERE id = ?",
            (
                recount_kg,
                format_moment(at),
                resolver["id"],
                resolution,
                row["id"],
            ),
        )
        _audit(
            store,
            actor,
            "ballast.stocktake.resolve",
            "ballast_stocktake",
            int(row["id"]),
            {"code": row["code"], "resolution": resolution},
        )
        return _stocktake_view(store, get_stocktake(store, row["id"]))


# ------------------------------------------------------------------
# Lists and reports.
# ------------------------------------------------------------------


def list_sources(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(SOURCE_STATUSES), "source status")
    sql = "SELECT * FROM ballast_sources WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY code"
    return [
        _source_view(store, r, on or date.today())
        for r in store.all(sql, tuple(params))
    ]


def show_source(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    return _source_view(store, get_source(store, ref), on or date.today())


def list_stockpiles(
    store: Store, *, status: str | None = None, at: datetime | None = None
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(PILE_STATUSES), "stockpile status")
    sql = "SELECT * FROM ballast_stockpiles WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY code"
    return [_pile_view(store, r, _now(at)) for r in store.all(sql, tuple(params))]


def show_stockpile(
    store: Store, ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    return _pile_view(store, get_stockpile(store, ref), _now(at))


def list_deliveries(
    store: Store,
    *,
    stockpile_ref: Ref | None = None,
    source_ref: Ref | None = None,
    status: str | None = None,
    at: datetime | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, DELIVERY_STATUSES, "delivery status")
    sql = "SELECT * FROM ballast_deliveries WHERE 1 = 1"
    params: list[Any] = []
    if stockpile_ref is not None:
        sql += " AND stockpile_id = ?"
        params.append(get_stockpile(store, stockpile_ref)["id"])
    if source_ref is not None:
        sql += " AND source_id = ?"
        params.append(get_source(store, source_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY delivered_at, code"
    return [_delivery_view(store, r, _now(at)) for r in store.all(sql, tuple(params))]


def show_delivery(
    store: Store, ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    return _delivery_view(store, get_delivery(store, ref), _now(at))


def list_sleeper_batches(
    store: Store,
    *,
    material: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if material is not None:
        require_choice(material, SLEEPER_MATERIALS, "sleeper material")
    sql = "SELECT * FROM ballast_sleeper_batches WHERE 1 = 1"
    params: list[Any] = []
    if material is not None:
        sql += " AND material = ?"
        params.append(material)
    sql += " ORDER BY code"
    return [
        _sleeper_batch_view(store, r, on or date.today())
        for r in store.all(sql, tuple(params))
    ]


def show_sleeper_batch(
    store: Store, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    return _sleeper_batch_view(store, get_sleeper_batch(store, ref), on or date.today())


def list_jobs(
    store: Store,
    *,
    status: str | None = None,
    section_ref: Ref | None = None,
    at: datetime | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(JOB_STATUSES), "job status")
    sql = "SELECT * FROM ballast_jobs WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    sql += " ORDER BY possession_start, code"
    return [_job_view(store, r, _now(at)) for r in store.all(sql, tuple(params))]


def show_job(store: Store, ref: Ref, *, at: datetime | None = None) -> dict[str, Any]:
    return _job_view(store, get_job(store, ref), _now(at))


def list_profiles(
    store: Store, job_ref: Ref, *, phase: str | None = None
) -> list[dict[str, Any]]:
    if phase is not None:
        require_choice(phase, PROFILE_PHASES, "profile phase")
    job = get_job(store, job_ref)
    sql = "SELECT * FROM ballast_profiles WHERE job_id = ?"
    params: list[Any] = [job["id"]]
    if phase is not None:
        sql += " AND phase = ?"
        params.append(phase)
    sql += " ORDER BY measured_at, code"
    return [_profile_view(store, r) for r in store.all(sql, tuple(params))]


def show_profile(store: Store, ref: Ref) -> dict[str, Any]:
    return _profile_view(store, get_profile(store, ref))


def list_movements(
    store: Store,
    *,
    stockpile_ref: Ref | None = None,
    job_ref: Ref | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    if kind is not None:
        require_choice(kind, MOVEMENT_KINDS, "movement kind")
    sql = "SELECT * FROM ballast_movements WHERE 1 = 1"
    params: list[Any] = []
    if stockpile_ref is not None:
        sql += " AND stockpile_id = ?"
        params.append(get_stockpile(store, stockpile_ref)["id"])
    if job_ref is not None:
        sql += " AND job_id = ?"
        params.append(get_job(store, job_ref)["id"])
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY at, id"
    return [_movement_view(store, r) for r in store.all(sql, tuple(params))]


def list_stocktakes(
    store: Store,
    *,
    stockpile_ref: Ref | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, ("open", "closed", "resolved"), "stocktake status")
    sql = "SELECT * FROM ballast_stocktakes WHERE 1 = 1"
    params: list[Any] = []
    if stockpile_ref is not None:
        sql += " AND stockpile_id = ?"
        params.append(get_stockpile(store, stockpile_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY at, code"
    return [_stocktake_view(store, r) for r in store.all(sql, tuple(params))]


def low_stock(store: Store, *, at: datetime | None = None) -> dict[str, Any]:
    """Piles below minimum and sleeper batches running low."""
    at = _now(at)
    piles = [
        p for p in list_stockpiles(store, status="active", at=at) if p["low_stock"]
    ]
    batches = [
        b for b in list_sleeper_batches(store, on=at.date()) if b["status"] == "low"
    ]
    return {
        "stockpiles": piles,
        "sleeper_batches": batches,
        "count": len(piles) + len(batches),
        "total_shortfall_kg": sum(int(p["shortfall_kg"]) for p in piles),
    }


def due_list(store: Store, *, at: datetime | None = None) -> dict[str, Any]:
    """Everything the materials book wants done, in one list."""
    at = _now(at)
    on = at.date()
    items: list[dict[str, Any]] = []
    for source in list_sources(store, on=on):
        if source["expiring_soon"]:
            items.append(
                {
                    "kind": "source_approval_expiring",
                    "ref": source["code"],
                    "detail": (
                        f"approval expires {source['approval_expires_on']}"
                        f" ({source['days_to_expiry']} days)"
                    ),
                }
            )
        elif source["status"] == "approved" and not source["approval_live"]:
            items.append(
                {
                    "kind": "source_approval_expired",
                    "ref": source["code"],
                    "detail": f"approval expired {source['approval_expires_on']}",
                }
            )
    for delivery in list_deliveries(store, status="pending", at=at):
        if int(delivery["pending_age_days"] or 0) > PENDING_DELIVERY_WARN_DAYS:
            items.append(
                {
                    "kind": "delivery_undecided",
                    "ref": delivery["code"],
                    "detail": (
                        f"{delivery['net']} from {delivery['source']}"
                        f" undecided for {delivery['pending_age_days']} days"
                    ),
                }
            )
    for pile in list_stockpiles(store, status="active", at=at):
        if pile["frozen"]:
            items.append(
                {
                    "kind": "stockpile_frozen",
                    "ref": pile["code"],
                    "detail": pile["freeze_blockers"][0],
                }
            )
        if pile["low_stock"]:
            items.append(
                {
                    "kind": "stockpile_low",
                    "ref": pile["code"],
                    "detail": (
                        f"{pile['balance']} held, minimum"
                        f" {format_tonnes(int(pile['min_stock_kg']))}"
                    ),
                }
            )
    for job in list_jobs(store, at=at):
        if job["status"] == "planned" and (
            _moment(job["possession_start"]) - at <= timedelta(days=14)
        ):
            items.append(
                {
                    "kind": "job_unapproved",
                    "ref": job["code"],
                    "detail": (
                        f"possession starts {job['possession_start']}"
                        " and the job is still planned"
                    ),
                }
            )
        if job["status"] in ("approved", "in_progress") and (
            str(job["possession_end"]) < format_moment(at)
        ):
            items.append(
                {
                    "kind": "job_overdue",
                    "ref": job["code"],
                    "detail": (
                        f"possession ended {job['possession_end']}"
                        f" with the job {job['status']}"
                    ),
                }
            )
        if int(job["spoil_outstanding_kg"]) > 0 and job["status"] in (
            "in_progress",
            "completed",
        ):
            items.append(
                {
                    "kind": "spoil_on_site",
                    "ref": job["code"],
                    "detail": (
                        f"{format_tonnes(int(job['spoil_outstanding_kg']))}"
                        " spoil still on site"
                    ),
                }
            )
    worst = store.all(
        "SELECT j.code AS job, MAX(s.settlement_mm) AS worst"
        " FROM ballast_settlement_readings s"
        " JOIN ballast_jobs j ON j.id = s.job_id"
        " GROUP BY j.code HAVING worst > ? ORDER BY worst DESC",
        (SETTLEMENT_WARN_MM,),
    )
    for row in worst:
        items.append(
            {
                "kind": "settlement_warning",
                "ref": row["job"],
                "detail": f"settlement up to {row['worst']}mm recorded",
            }
        )
    return {"at": format_moment(at), "items": items, "count": len(items)}


def section_history(
    store: Store, section_ref: Ref, *, at: datetime | None = None
) -> dict[str, Any]:
    """Renewal history of one section: jobs, metres, last renewal."""
    at = _now(at)
    section = get_section(store, section_ref)
    jobs = list_jobs(store, section_ref=section["code"], at=at)
    completed = [j for j in jobs if j["status"] == "completed"]
    renewed_m = sum(int(j["length_m"]) for j in completed)
    last = max(completed, key=lambda j: str(j["completed_at"]), default=None)
    return {
        "section": section["code"],
        "section_length_m": section["length_m"],
        "jobs": jobs,
        "job_count": len(jobs),
        "completed_jobs": len(completed),
        "renewed_metres": renewed_m,
        "renewed_percent": (
            round(renewed_m * 100 / int(section["length_m"]), 1)
            if int(section["length_m"])
            else None
        ),
        "last_renewal_job": last["code"] if last else None,
        "last_renewed_at": last["completed_at"] if last else None,
        "total_placed_kg": sum(int(j["placed_kg"]) for j in jobs),
        "total_sleepers_installed": sum(int(j["sleepers_installed"]) for j in jobs),
        "total_cost_cents": sum(int(j["total_cost_cents"]) for j in jobs),
    }


def report(store: Store, *, at: datetime | None = None) -> dict[str, Any]:
    """The whole permanent-way materials book in one payload."""
    at = _now(at)
    on = at.date()
    sources = list_sources(store, on=on)
    piles = list_stockpiles(store, at=at)
    batches = list_sleeper_batches(store, on=on)
    jobs = list_jobs(store, at=at)
    deliveries = list_deliveries(store, at=at)
    accepted = [d for d in deliveries if d["status"] == "accepted"]
    completed = [j for j in jobs if j["status"] == "completed"]
    return {
        "at": format_moment(at),
        "sources": sources,
        "live_sources": sum(1 for s in sources if s["approval_live"]),
        "stockpiles": piles,
        "total_stock_kg": sum(
            int(p["balance_kg"]) for p in piles if p["status"] == "active"
        ),
        "total_stock_value_cents": sum(
            int(p["stock_value_cents"]) for p in piles if p["status"] == "active"
        ),
        "frozen_stockpiles": sum(1 for p in piles if p["frozen"]),
        "sleeper_batches": batches,
        "sleepers_in_store": sum(int(b["in_store"]) for b in batches),
        "sleepers_installed": sum(int(b["installed"]) for b in batches),
        "deliveries": {
            "total": len(deliveries),
            "accepted": len(accepted),
            "rejected": sum(1 for d in deliveries if d["status"] == "rejected"),
            "pending": sum(1 for d in deliveries if d["status"] == "pending"),
            "accepted_kg": sum(int(d["net_kg"]) for d in accepted),
            "accepted_cost_cents": sum(int(d["cost_cents"]) for d in accepted),
        },
        "jobs": jobs,
        "jobs_by_status": {
            status: sum(1 for j in jobs if j["status"] == status)
            for status in JOB_STATUSES
        },
        "completed_metres": sum(int(j["length_m"]) for j in completed),
        "total_placed_kg": sum(int(j["placed_kg"]) for j in jobs),
        "total_excavated_kg": sum(int(j["excavated_kg"]) for j in jobs),
        "spoil_outstanding_kg": sum(int(j["spoil_outstanding_kg"]) for j in jobs),
        "total_job_cost_cents": sum(int(j["total_cost_cents"]) for j in jobs),
        "low_stock": low_stock(store, at=at),
        "due": due_list(store, at=at),
    }
