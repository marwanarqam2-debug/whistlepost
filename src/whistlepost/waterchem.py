"""Boiler water treatment: the chemistry that keeps tubes alive.

A steam boiler is a pressure vessel being slowly attacked by its
own water: hardness lays scale on the tubes, dissolved solids
foam and carry over into the cylinders, and the wrong alkalinity
eats the plates.  Heritage lines dose treatment into the tender
and test the boiler water on a regime, and the test results --
not habit -- decide the blowdown.

This book records each sample taken from a steam locomotive
(pH and alkalinity in tenths, hardness and total dissolved
solids in parts per million, all integer-exact), derives whether
it is in specification from published limits, and tracks the
treatment actions that follow: dosing, blowdown, washout
brought forward.  An out-of-specification sample opens an action
that stays open until a later in-specification sample from the
same locomotive closes it -- dosing without retesting proves
nothing.  Diesel locomotives have no boiler and are refused, so
the book cannot fill with samples that were never taken.  The
report names locomotives with open actions, samples overdue
against the testing interval, and the fleet's in-spec rate.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person, require_active_person
from .errors import ConflictError, ValidationError
from .lookups import child_rows, person_code
from .mutations import require_actor
from .stock import get_locomotive
from .store import Store, get_record, next_code, now_iso
from .values import require_choice, require_int_range, require_text

# Published boiler-water limits.  pH and alkalinity are stored in
# tenths (105 means pH 10.5); hardness and TDS in ppm.
PH_MIN_TENTHS = 100
PH_MAX_TENTHS = 120
ALKALINITY_MIN_TENTHS = 15000
ALKALINITY_MAX_TENTHS = 35000
HARDNESS_MAX_PPM = 10
TDS_MAX_PPM = 3000
ACTION_KINDS = ("dose", "blowdown", "washout", "inspect")
DEFAULT_INTERVAL_DAYS = 14


def get_sample(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "boiler_water_samples", ref, "water sample")


def get_action(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "boiler_water_actions", ref, "water treatment action")


def _breaches(row: dict[str, Any]) -> list[str]:
    breaches: list[str] = []
    if int(row["ph_tenths"]) < PH_MIN_TENTHS:
        breaches.append(
            f"pH {int(row['ph_tenths']) / 10:.1f} below" f" {PH_MIN_TENTHS / 10:.1f}"
        )
    if int(row["ph_tenths"]) > PH_MAX_TENTHS:
        breaches.append(
            f"pH {int(row['ph_tenths']) / 10:.1f} above" f" {PH_MAX_TENTHS / 10:.1f}"
        )
    if int(row["alkalinity_tenths"]) < ALKALINITY_MIN_TENTHS:
        breaches.append(
            f"alkalinity {int(row['alkalinity_tenths']) / 10:.0f} ppm"
            f" below {ALKALINITY_MIN_TENTHS // 10} ppm"
        )
    if int(row["alkalinity_tenths"]) > ALKALINITY_MAX_TENTHS:
        breaches.append(
            f"alkalinity {int(row['alkalinity_tenths']) / 10:.0f} ppm"
            f" above {ALKALINITY_MAX_TENTHS // 10} ppm"
        )
    if int(row["hardness_ppm"]) > HARDNESS_MAX_PPM:
        breaches.append(
            f"hardness {row['hardness_ppm']} ppm above {HARDNESS_MAX_PPM} ppm"
        )
    if int(row["tds_ppm"]) > TDS_MAX_PPM:
        breaches.append(f"TDS {row['tds_ppm']} ppm above {TDS_MAX_PPM} ppm")
    return breaches


def _sample_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    loco = get_locomotive(store, int(row["locomotive_id"]))
    breaches = _breaches(row)
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": loco["number"],
        "sampled_by": person_code(store, row["sampled_by_id"]),
        "on": row["on_date"],
        "ph": int(row["ph_tenths"]) / 10,
        "alkalinity_ppm": int(row["alkalinity_tenths"]) / 10,
        "hardness_ppm": row["hardness_ppm"],
        "tds_ppm": row["tds_ppm"],
        "in_spec": not breaches,
        "breaches": breaches,
        "notes": row["notes"],
    }


def _action_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    loco = get_locomotive(store, int(row["locomotive_id"]))
    opened = get_sample(store, int(row["sample_id"]))
    closed = (
        get_sample(store, int(row["closed_by_sample_id"]))
        if row["closed_by_sample_id"] is not None
        else None
    )
    treatments = child_rows(
        store, "boiler_water_treatments", "action_id", int(row["id"]), "id"
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": loco["number"],
        "status": row["status"],
        "opened_by_sample": opened["code"],
        "opened_on": row["opened_on"],
        "reason": row["reason"],
        "closed_by_sample": closed["code"] if closed else None,
        "closed_on": row["closed_on"],
        "treatments": [
            {
                "kind": t["kind"],
                "quantity_ml": t["quantity_ml"],
                "on": t["on_date"],
                "by": person_code(store, t["person_id"]),
                "notes": t["notes"],
            }
            for t in treatments
        ],
    }


def _open_action(store: Store, locomotive_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM boiler_water_actions"
        " WHERE locomotive_id = ? AND status = 'open'",
        (locomotive_id,),
    )


def record_sample(
    store: Store,
    actor: str | None,
    locomotive_ref: str | int,
    *,
    sampled_by_ref: str | int,
    ph_tenths: int,
    alkalinity_tenths: int,
    hardness_ppm: int,
    tds_ppm: int,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a boiler-water sample; the verdict is derived.

    Out of specification opens (or keeps) the locomotive's
    treatment action; back in specification closes it, and only
    that retest closes it.
    """
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(ph_tenths, what="pH tenths", low=0, high=140)
    require_int_range(alkalinity_tenths, what="alkalinity tenths", low=0, high=100_000)
    require_int_range(hardness_ppm, what="hardness ppm", low=0, high=10_000)
    require_int_range(tds_ppm, what="TDS ppm", low=0, high=100_000)
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        if loco["kind"] != "steam":
            raise ConflictError(
                f"locomotive {loco['number']} is {loco['kind']};"
                " boiler water samples come from steam locomotives"
            )
        if loco["status"] == "withdrawn":
            raise ConflictError(
                f"locomotive {loco['number']} is withdrawn;"
                " its boiler is not being treated"
            )
        sampler = get_person(store, sampled_by_ref)
        require_active_person(sampler, "boiler water sampling")
        provisional = {
            "ph_tenths": ph_tenths,
            "alkalinity_tenths": alkalinity_tenths,
            "hardness_ppm": hardness_ppm,
            "tds_ppm": tds_ppm,
        }
        breaches = _breaches(provisional)
        code = next_code(store, "boiler_water_samples", "WQS")
        sample_id = store.execute(
            "INSERT INTO boiler_water_samples (code, locomotive_id,"
            " sampled_by_id, on_date, ph_tenths, alkalinity_tenths,"
            " hardness_ppm, tds_ppm, in_spec, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                loco["id"],
                sampler["id"],
                on.isoformat(),
                ph_tenths,
                alkalinity_tenths,
                hardness_ppm,
                tds_ppm,
                0 if breaches else 1,
                notes,
                now_iso(),
            ),
        )
        action = _open_action(store, int(loco["id"]))
        action_code = action["code"] if action else None
        if breaches and action is None:
            action_code = next_code(store, "boiler_water_actions", "WQA")
            store.execute(
                "INSERT INTO boiler_water_actions (code, locomotive_id,"
                " sample_id, reason, opened_on, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    action_code,
                    loco["id"],
                    sample_id,
                    "; ".join(breaches),
                    on.isoformat(),
                    now_iso(),
                ),
            )
        elif not breaches and action is not None:
            store.execute(
                "UPDATE boiler_water_actions SET status = 'closed',"
                " closed_on = ?, closed_by_sample_id = ? WHERE id = ?",
                (on.isoformat(), sample_id, action["id"]),
            )
            action_code = None
        store.audit(
            actor,
            "waterchem.sample_in_spec" if not breaches else "waterchem.sample_out",
            "water_sample",
            sample_id,
            {"code": code, "locomotive": loco["number"], "action": action_code},
        )
        view = _sample_view(store, get_sample(store, sample_id))
        view["open_action"] = action_code
        return view


def record_treatment(
    store: Store,
    actor: str | None,
    action_ref: str | int,
    *,
    kind: str,
    person_ref: str | int,
    quantity_ml: int = 0,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Dose, blow down or wash out against an open action.

    The treatment is recorded, but the action stays open until a
    retest sample comes back in specification.
    """
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(kind, ACTION_KINDS, "treatment kind")
    require_int_range(quantity_ml, what="quantity ml", low=0, high=1_000_000)
    if kind == "dose" and quantity_ml == 0:
        raise ValidationError("a dose states how much treatment went in")
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    with store.write():
        action = get_action(store, action_ref)
        if action["status"] != "open":
            raise ConflictError(
                f"action {action['code']} is {action['status']};"
                " treatments belong to an open action"
            )
        person = get_person(store, person_ref)
        require_active_person(person, "boiler water treatment")
        store.execute(
            "INSERT INTO boiler_water_treatments (action_id, kind, quantity_ml,"
            " person_id, on_date, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                action["id"],
                kind,
                quantity_ml,
                person["id"],
                on.isoformat(),
                notes,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            f"waterchem.treatment_{kind}",
            "water_action",
            int(action["id"]),
            {"code": action["code"], "quantity_ml": quantity_ml},
        )
        return _action_view(store, get_action(store, int(action["id"])))


def list_samples(
    store: Store,
    *,
    locomotive_ref: str | int | None = None,
    in_spec: bool | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    require_int_range(limit, what="limit", low=1, high=1000)
    sql = "SELECT * FROM boiler_water_samples"
    clauses: list[str] = []
    params: list[Any] = []
    if locomotive_ref is not None:
        loco = get_locomotive(store, locomotive_ref)
        clauses.append("locomotive_id = ?")
        params.append(loco["id"])
    if in_spec is not None:
        clauses.append("in_spec = ?")
        params.append(1 if in_spec else 0)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY on_date DESC, id DESC LIMIT ?"
    params.append(limit)
    return [_sample_view(store, row) for row in store.all(sql, tuple(params))]


def list_actions(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, ("open", "closed"), "action status")
    sql = "SELECT * FROM boiler_water_actions"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY opened_on, id"
    return [_action_view(store, row) for row in store.all(sql, params)]


def show_sample(store: Store, ref: str | int) -> dict[str, Any]:
    return _sample_view(store, get_sample(store, ref))


def waterchem_report(
    store: Store,
    *,
    on: date | None = None,
    interval_days: int = DEFAULT_INTERVAL_DAYS,
) -> dict[str, Any]:
    """Open actions, overdue samples and the in-spec rate."""
    on = on or date.today()
    require_int_range(interval_days, what="interval days", low=1, high=90)
    due_from = (on - timedelta(days=interval_days)).isoformat()
    locos = store.all(
        "SELECT * FROM locomotives WHERE kind = 'steam'"
        " AND status != 'withdrawn' ORDER BY number"
    )
    overdue: list[str] = []
    for loco in locos:
        latest = store.one(
            "SELECT on_date FROM boiler_water_samples WHERE locomotive_id = ?"
            " ORDER BY on_date DESC, id DESC LIMIT 1",
            (loco["id"],),
        )
        if latest is None or str(latest["on_date"]) < due_from:
            overdue.append(str(loco["number"]))
    window = store.all(
        "SELECT in_spec, COUNT(*) AS n FROM boiler_water_samples"
        " WHERE on_date >= ? GROUP BY in_spec",
        (due_from,),
    )
    counts = {int(r["in_spec"]): int(r["n"]) for r in window}
    total = sum(counts.values())
    return {
        "on": on.isoformat(),
        "interval_days": interval_days,
        "steam_locomotives": len(locos),
        "open_actions": list_actions(store, status="open"),
        "samples_overdue": overdue,
        "samples_in_window": total,
        "in_spec_rate_percent": (
            round(100.0 * counts.get(1, 0) / total, 1) if total else None
        ),
    }
