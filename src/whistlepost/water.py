"""Water columns and boiler-water treatment.

Steam locomotives drink, and what they drink decides how long the
boiler lasts.  A water column stands at a station that has water,
draws from the mains, a borehole, a stream or a storage tank, and
carries a base treatment dose rate.  Tank-fed columns hold a level
that is arithmetic, not opinion: refills in, locomotive fills out,
never below empty and never above the tank.

The water itself is sampled -- hardness, pH and chloride -- and the
verdict is derived from fixed limits, worst measure wins.  A column
whose latest sample failed, or whose sample is more than thirty
days old, or which has never been sampled, does not fill a
locomotive: untreated hard water is how boilers scale up.  A warning
sample still fills, but the dose rises with the hardness, computed
in whole millilitres from the litres taken and the sampled
hardness, and drawn from a chemical stock that deliveries replenish
at a recorded cost.  No chemical in stock, no fill -- the dose is
part of the fill, not an afterthought.

Fills name the locomotive (steam only) and, where there is one, the
steaming they belong to, which must be that locomotive's steaming
on that day.  Taking a column out of service records why; putting
it back needs a fresh passing sample taken after it went out, so a
repaired column proves its water before it feeds a boiler again.
The due list names columns awaiting a sample, failing, low in the
tank, and a chemical stock running down.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .steamings import get_steaming
from .stock import get_locomotive
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, normalize_code, require_int_range, require_text

SOURCES = ("mains", "borehole", "stream", "tank")
COLUMN_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("out_of_service", "decommissioned"),
    "out_of_service": ("active", "decommissioned"),
    "decommissioned": (),
}
SAMPLE_MAX_AGE_DAYS = 30
# Sample limits: (pass at or below, warn at or below) per measure.
HARDNESS_LIMITS = (200, 350)  # mg/l as CaCO3
CHLORIDE_LIMITS = (100, 200)  # mg/l
PH_PASS = (70, 90)  # tenths: 7.0 to 9.0
PH_WARN = (65, 95)
CHEMICAL_LOW_ML = 5_000
TANK_LOW_PERCENT = 20


def get_column(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "water_columns", "code", ref, normalize=normalize_code
    )
    if row is None:
        raise NotFoundError(f"no such water column: {ref!r}")
    return row


def sample_verdict(hardness_mg_l: int, ph_tenths: int, chloride_mg_l: int) -> str:
    """Worst measure wins: pass, warn or fail."""
    verdict = "pass"

    def grade(value: int, limits: tuple[int, int]) -> None:
        nonlocal verdict
        if value > limits[1]:
            verdict = "fail"
        elif value > limits[0] and verdict == "pass":
            verdict = "warn"

    grade(hardness_mg_l, HARDNESS_LIMITS)
    grade(chloride_mg_l, CHLORIDE_LIMITS)
    if not PH_WARN[0] <= ph_tenths <= PH_WARN[1]:
        verdict = "fail"
    elif not PH_PASS[0] <= ph_tenths <= PH_PASS[1] and verdict == "pass":
        verdict = "warn"
    return verdict


def dose_ml(litres: int, base_rate_ml_per_kl: int, hardness_mg_l: int) -> int:
    """Treatment dose: base rate scaled by hardness against 200mg/l.

    Soft water needs less compound, hard water more; the dose is
    whole millilitres, rounded up so a fill is never under-dosed,
    and at least a quarter of the base rate however soft the water.
    """
    scaled = litres * base_rate_ml_per_kl * max(hardness_mg_l, 50) / (1000 * 200)
    return max(1, math.ceil(scaled))


def _latest_sample(store: Store, column_id: int, on: date) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM water_samples WHERE column_id = ? AND on_date <= ?"
        " ORDER BY on_date DESC, id DESC",
        (column_id, on.isoformat()),
    )


def _tank_level(store: Store, column_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(litres), 0) AS litres FROM water_tank_movements"
        " WHERE column_id = ?",
        (column_id,),
    )
    return int(row["litres"]) if row else 0


def chemical_stock_ml(store: Store) -> int:
    delivered = store.one(
        "SELECT COALESCE(SUM(quantity_ml), 0) AS ml FROM chemical_deliveries"
    )
    dosed = store.one("SELECT COALESCE(SUM(dose_ml), 0) AS ml FROM water_fills")
    wasted = store.one(
        "SELECT COALESCE(SUM(quantity_ml), 0) AS ml FROM chemical_wastage"
    )
    return (
        int(delivered["ml"] if delivered else 0)
        - int(dosed["ml"] if dosed else 0)
        - int(wasted["ml"] if wasted else 0)
    )


def _sample_state(store: Store, column: dict[str, Any], on: date) -> dict[str, Any]:
    sample = _latest_sample(store, int(column["id"]), on)
    if sample is None:
        return {
            "last_sample_on": None,
            "sample_verdict": None,
            "sample_due_on": None,
            "sample_overdue": True,
            "hardness_mg_l": None,
        }
    due = date.fromisoformat(str(sample["on_date"])) + timedelta(
        days=SAMPLE_MAX_AGE_DAYS
    )
    return {
        "last_sample_on": sample["on_date"],
        "sample_verdict": sample["verdict"],
        "sample_due_on": due.isoformat(),
        "sample_overdue": due < on,
        "hardness_mg_l": sample["hardness_mg_l"],
        "ph": int(sample["ph_tenths"]) / 10,
        "chloride_mg_l": sample["chloride_mg_l"],
    }


def _column_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    station = get_station(store, int(row["station_id"]))
    capacity = int(row["tank_capacity_litres"])
    level = _tank_level(store, int(row["id"])) if capacity else None
    fills = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(litres), 0) AS litres,"
        " COALESCE(SUM(dose_ml), 0) AS dose FROM water_fills"
        " WHERE column_id = ?",
        (row["id"],),
    )
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "station": station["code"],
        "source": row["source"],
        "status": row["status"],
        "flow_litres_per_min": row["flow_litres_per_min"],
        "tank_capacity_litres": capacity,
        "tank_level_litres": level,
        "tank_percent": (
            round(100 * level / capacity) if capacity and level is not None else None
        ),
        "dose_rate_ml_per_kl": row["dose_rate_ml_per_kl"],
        "fills": int(fills["n"]) if fills else 0,
        "litres_supplied": int(fills["litres"]) if fills else 0,
        "dose_supplied_ml": int(fills["dose"]) if fills else 0,
    }
    view.update(_sample_state(store, row, on))
    view["may_fill"] = (
        row["status"] == "active"
        and not view["sample_overdue"]
        and view["sample_verdict"] in ("pass", "warn")
    )
    return view


def add_column(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    station_ref: str | int,
    source: str,
    flow_litres_per_min: int,
    tank_capacity_litres: int = 0,
    dose_rate_ml_per_kl: int = 250,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="water column code")
    name = require_text(name, what="water column name", max_len=120)
    if source not in SOURCES:
        raise ValidationError(f"source must be one of {', '.join(SOURCES)}")
    require_int_range(
        flow_litres_per_min, what="flow litres per minute", low=50, high=5000
    )
    require_int_range(
        tank_capacity_litres, what="tank capacity litres", low=0, high=500_000
    )
    require_int_range(
        dose_rate_ml_per_kl, what="dose rate ml per kilolitre", low=10, high=5000
    )
    if source == "tank" and not tank_capacity_litres:
        raise ValidationError("a tank-fed column needs a tank capacity")
    if source != "tank" and tank_capacity_litres:
        raise ValidationError(
            "only a tank-fed column has a tank; other sources feed direct"
        )
    with store.write():
        if store.one("SELECT id FROM water_columns WHERE code = ?", (code,)):
            raise ConflictError(f"water column {code} already exists")
        station = get_station(store, station_ref)
        if not station["has_water"]:
            raise ConflictError(
                f"station {station['code']} has no water supply on the book"
            )
        if station["status"] == "closed":
            raise ConflictError(f"station {station['code']} is closed")
        column_id = store.execute(
            "INSERT INTO water_columns (code, name, station_id, source,"
            " flow_litres_per_min, tank_capacity_litres,"
            " dose_rate_ml_per_kl, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                name,
                station["id"],
                source,
                flow_litres_per_min,
                tank_capacity_litres,
                dose_rate_ml_per_kl,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "water.column_add",
            "water_column",
            column_id,
            {"code": code, "station": station["code"], "source": source},
        )
        return _column_view(store, get_column(store, column_id))


def record_sample(
    store: Store,
    actor: str | None,
    column_ref: str | int,
    *,
    sampled_by_ref: str | int,
    hardness_mg_l: int,
    ph_tenths: int,
    chloride_mg_l: int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(hardness_mg_l, what="hardness mg/l", low=0, high=2000)
    require_int_range(ph_tenths, what="pH tenths", low=0, high=140)
    require_int_range(chloride_mg_l, what="chloride mg/l", low=0, high=2000)
    with store.write():
        column = get_column(store, column_ref)
        if column["status"] == "decommissioned":
            raise ConflictError(f"water column {column['code']} is decommissioned")
        sampler = get_person(store, sampled_by_ref)
        if sampler["status"] != "active":
            raise ConflictError(f"sampler {sampler['code']} is not active")
        verdict = sample_verdict(hardness_mg_l, ph_tenths, chloride_mg_l)
        sample_id = store.execute(
            "INSERT INTO water_samples (column_id, sampled_by_id, on_date,"
            " hardness_mg_l, ph_tenths, chloride_mg_l, verdict, note,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                column["id"],
                sampler["id"],
                on.isoformat(),
                hardness_mg_l,
                ph_tenths,
                chloride_mg_l,
                verdict,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "water.sample",
            "water_column",
            int(column["id"]),
            {"code": column["code"], "verdict": verdict},
        )
        view = _column_view(store, get_column(store, int(column["id"])), on)
        view["sample_id"] = sample_id
        view["verdict"] = verdict
        return view


def refill_tank(
    store: Store,
    actor: str | None,
    column_ref: str | int,
    *,
    litres: int,
    on: date | None = None,
    cost_cents: int = 0,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(litres, what="refill litres", low=1, high=500_000)
    require_int_range(cost_cents, what="refill cost", low=0, high=10**9)
    with store.write():
        column = get_column(store, column_ref)
        if not int(column["tank_capacity_litres"]):
            raise ConflictError(
                f"water column {column['code']} is {column['source']}-fed"
                " and has no tank to refill"
            )
        if column["status"] == "decommissioned":
            raise ConflictError(f"water column {column['code']} is decommissioned")
        level = _tank_level(store, int(column["id"]))
        if level + litres > int(column["tank_capacity_litres"]):
            raise ConflictError(
                f"tank at {column['code']} holds {level} of"
                f" {column['tank_capacity_litres']} litres;"
                f" {litres} more would overflow it"
            )
        store.execute(
            "INSERT INTO water_tank_movements (column_id, litres, kind,"
            " on_date, cost_cents, note, created_at)"
            " VALUES (?, ?, 'refill', ?, ?, ?, ?)",
            (
                column["id"],
                litres,
                on.isoformat(),
                cost_cents,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "water.tank_refill",
            "water_column",
            int(column["id"]),
            {"code": column["code"], "litres": litres, "cost_cents": cost_cents},
        )
        return _column_view(store, get_column(store, int(column["id"])), on)


def deliver_chemical(
    store: Store,
    actor: str | None,
    *,
    quantity_ml: int,
    cost_cents: int,
    supplier: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(quantity_ml, what="chemical quantity ml", low=1, high=10**7)
    require_int_range(cost_cents, what="chemical cost", low=0, high=10**9)
    with store.write():
        delivery_id = store.execute(
            "INSERT INTO chemical_deliveries (quantity_ml, cost_cents,"
            " supplier, on_date, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                quantity_ml,
                cost_cents,
                supplier.strip()[:120],
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "water.chemical_delivery",
            "chemical_delivery",
            delivery_id,
            {"quantity_ml": quantity_ml, "cost_cents": cost_cents},
        )
        return chemical_view(store)


def waste_chemical(
    store: Store,
    actor: str | None,
    *,
    quantity_ml: int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="wastage reason", max_len=300)
    require_int_range(quantity_ml, what="wastage ml", low=1, high=10**7)
    with store.write():
        stock = chemical_stock_ml(store)
        if quantity_ml > stock:
            raise ConflictError(
                f"only {stock}ml of treatment chemical in stock;"
                f" cannot waste {quantity_ml}ml"
            )
        wastage_id = store.execute(
            "INSERT INTO chemical_wastage (quantity_ml, reason, on_date,"
            " created_at) VALUES (?, ?, ?, ?)",
            (quantity_ml, reason, on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "water.chemical_wastage",
            "chemical_wastage",
            wastage_id,
            {"quantity_ml": quantity_ml, "reason": reason},
        )
        return chemical_view(store)


def chemical_view(store: Store) -> dict[str, Any]:
    delivered = store.one(
        "SELECT COALESCE(SUM(quantity_ml), 0) AS ml,"
        " COALESCE(SUM(cost_cents), 0) AS cents FROM chemical_deliveries"
    )
    dosed = store.one("SELECT COALESCE(SUM(dose_ml), 0) AS ml FROM water_fills")
    wasted = store.one(
        "SELECT COALESCE(SUM(quantity_ml), 0) AS ml FROM chemical_wastage"
    )
    stock = chemical_stock_ml(store)
    delivered_ml = int(delivered["ml"]) if delivered else 0
    delivered_cents = int(delivered["cents"]) if delivered else 0
    return {
        "stock_ml": stock,
        "delivered_ml": delivered_ml,
        "dosed_ml": int(dosed["ml"]) if dosed else 0,
        "wasted_ml": int(wasted["ml"]) if wasted else 0,
        "spent_cents": delivered_cents,
        "spent": format_money(delivered_cents),
        "cost_per_litre_cents": (
            round(delivered_cents * 1000 / delivered_ml) if delivered_ml else None
        ),
        "low": stock < CHEMICAL_LOW_ML,
    }


def fill_locomotive(
    store: Store,
    actor: str | None,
    column_ref: str | int,
    *,
    locomotive_ref: str | int,
    litres: int,
    steaming_ref: str | int | None = None,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(litres, what="fill litres", low=100, high=30_000)
    with store.write():
        column = get_column(store, column_ref)
        if column["status"] != "active":
            raise ConflictError(f"water column {column['code']} is {column['status']}")
        state = _sample_state(store, column, on)
        if state["last_sample_on"] is None:
            raise ConflictError(
                f"water column {column['code']} has never been sampled;"
                " sample it before filling a boiler"
            )
        if state["sample_overdue"]:
            raise ConflictError(
                f"water column {column['code']} sample was due"
                f" {state['sample_due_on']}; resample before filling"
            )
        if state["sample_verdict"] == "fail":
            raise ConflictError(
                f"water column {column['code']} latest sample failed"
                f" (hardness {state['hardness_mg_l']}mg/l,"
                f" chloride {state['chloride_mg_l']}mg/l);"
                " treat or resample before filling"
            )
        loco = get_locomotive(store, locomotive_ref)
        if loco["kind"] != "steam":
            raise ConflictError(
                f"locomotive {loco['number']} is a {loco['kind']};"
                " only steam locomotives take boiler water"
            )
        if loco["status"] == "withdrawn":
            raise ConflictError(f"locomotive {loco['number']} is withdrawn")
        steaming_id = None
        if steaming_ref is not None:
            steaming = get_steaming(store, steaming_ref)
            if int(steaming["locomotive_id"]) != int(loco["id"]):
                raise ConflictError(
                    f"steaming {steaming['code']} is not locomotive"
                    f" {loco['number']}'s steaming"
                )
            if str(steaming["steaming_date"]) != on.isoformat():
                raise ConflictError(
                    f"steaming {steaming['code']} is dated"
                    f" {steaming['steaming_date']}, not {on.isoformat()}"
                )
            if steaming["status"] == "cancelled":
                raise ConflictError(f"steaming {steaming['code']} was cancelled")
            steaming_id = int(steaming["id"])
        capacity = int(column["tank_capacity_litres"])
        if capacity:
            level = _tank_level(store, int(column["id"]))
            if litres > level:
                raise ConflictError(
                    f"tank at {column['code']} holds {level} litres;"
                    f" a {litres}-litre fill would run it dry"
                )
        dose = dose_ml(
            litres,
            int(column["dose_rate_ml_per_kl"]),
            int(state["hardness_mg_l"] or 0),
        )
        stock = chemical_stock_ml(store)
        if dose > stock:
            raise ConflictError(
                f"this fill needs {dose}ml of treatment chemical"
                f" and only {stock}ml is in stock"
            )
        code = next_code(store, "water_fills", "WFL")
        fill_id = store.execute(
            "INSERT INTO water_fills (code, column_id, locomotive_id,"
            " steaming_id, litres, dose_ml, on_date, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                column["id"],
                loco["id"],
                steaming_id,
                litres,
                dose,
                on.isoformat(),
                note.strip()[:300],
                now_iso(),
            ),
        )
        if capacity:
            store.execute(
                "INSERT INTO water_tank_movements (column_id, litres, kind,"
                " on_date, cost_cents, note, created_at)"
                " VALUES (?, ?, 'fill', ?, 0, ?, ?)",
                (column["id"], -litres, on.isoformat(), code, now_iso()),
            )
        store.audit(
            actor,
            "water.fill",
            "water_fill",
            fill_id,
            {
                "code": code,
                "column": column["code"],
                "locomotive": loco["number"],
                "litres": litres,
                "dose_ml": dose,
            },
        )
        return _fill_view(store, fill_id)


def _fill_view(store: Store, fill_id: int) -> dict[str, Any]:
    row = store.one("SELECT * FROM water_fills WHERE id = ?", (fill_id,))
    if row is None:  # pragma: no cover - just inserted
        raise NotFoundError(f"no such water fill: {fill_id}")
    column = get_column(store, int(row["column_id"]))
    loco = get_locomotive(store, int(row["locomotive_id"]))
    steaming = (
        get_steaming(store, int(row["steaming_id"]))["code"]
        if row["steaming_id"]
        else None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "column": column["code"],
        "locomotive": loco["number"],
        "steaming": steaming,
        "litres": row["litres"],
        "dose_ml": row["dose_ml"],
        "on": row["on_date"],
        "chemical_stock_ml": chemical_stock_ml(store),
    }


def set_column_status(
    store: Store,
    actor: str | None,
    column_ref: str | int,
    *,
    status: str,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        column = get_column(store, column_ref)
        check_transition("water column", str(column["status"]), status, COLUMN_STATUSES)
        if status == "out_of_service":
            reason = require_text(reason, what="out-of-service reason", max_len=300)
        if status == "active":
            # Back in service only on a fresh passing sample taken
            # after the column went out.
            event = store.one(
                "SELECT on_date FROM water_column_events WHERE column_id = ?"
                " AND status = 'out_of_service' ORDER BY id DESC",
                (column["id"],),
            )
            since = str(event["on_date"]) if event else "0000-01-01"
            sample = store.one(
                "SELECT * FROM water_samples WHERE column_id = ?"
                " AND on_date >= ? AND on_date <= ?"
                " ORDER BY on_date DESC, id DESC",
                (column["id"], since, on.isoformat()),
            )
            if sample is None or sample["verdict"] == "fail":
                raise ConflictError(
                    f"water column {column['code']} needs a fresh passing"
                    " sample taken since it went out of service"
                    " before it fills a boiler again"
                )
            if (
                date.fromisoformat(str(sample["on_date"]))
                + timedelta(days=SAMPLE_MAX_AGE_DAYS)
                < on
            ):
                raise ConflictError(
                    f"water column {column['code']} fresh sample is already"
                    " stale; resample before returning it to service"
                )
        if status == "decommissioned" and int(column["tank_capacity_litres"]):
            level = _tank_level(store, int(column["id"]))
            if level:
                raise ConflictError(
                    f"tank at {column['code']} still holds {level} litres;"
                    " drain it before decommissioning"
                )
        store.execute(
            "UPDATE water_columns SET status = ? WHERE id = ?",
            (status, column["id"]),
        )
        store.execute(
            "INSERT INTO water_column_events (column_id, status, reason,"
            " on_date, created_at) VALUES (?, ?, ?, ?, ?)",
            (column["id"], status, reason.strip()[:300], on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "water.column_status",
            "water_column",
            int(column["id"]),
            {"code": column["code"], "status": status, "reason": reason},
        )
        return _column_view(store, get_column(store, int(column["id"])), on)


def list_columns(
    store: Store,
    *,
    station_ref: str | int | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in COLUMN_STATUSES:
        raise ValidationError(
            f"status must be one of {', '.join(sorted(COLUMN_STATUSES))}"
        )
    sql = "SELECT * FROM water_columns WHERE 1 = 1"
    params: list[Any] = []
    if station_ref is not None:
        sql += " AND station_id = ?"
        params.append(get_station(store, station_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY code"
    return [_column_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_column(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _column_view(store, get_column(store, ref), on)


def list_fills(
    store: Store,
    *,
    locomotive_ref: str | int | None = None,
    column_ref: str | int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> list[dict[str, Any]]:
    sql = "SELECT id FROM water_fills WHERE 1 = 1"
    params: list[Any] = []
    if locomotive_ref is not None:
        sql += " AND locomotive_id = ?"
        params.append(get_locomotive(store, locomotive_ref)["id"])
    if column_ref is not None:
        sql += " AND column_id = ?"
        params.append(get_column(store, column_ref)["id"])
    if from_date is not None:
        sql += " AND on_date >= ?"
        params.append(from_date.isoformat())
    if to_date is not None:
        sql += " AND on_date <= ?"
        params.append(to_date.isoformat())
    sql += " ORDER BY on_date, code"
    return [_fill_view(store, int(r["id"])) for r in store.all(sql, tuple(params))]


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    columns = list_columns(store, on=on)
    chemical = chemical_view(store)
    return {
        "on": on.isoformat(),
        "sample_overdue": [
            c for c in columns if c["status"] == "active" and c["sample_overdue"]
        ],
        "sample_failing": [
            c
            for c in columns
            if c["status"] == "active" and c["sample_verdict"] == "fail"
        ],
        "tank_low": [
            c
            for c in columns
            if c["status"] == "active"
            and c["tank_percent"] is not None
            and c["tank_percent"] < TANK_LOW_PERCENT
        ],
        "out_of_service": [c for c in columns if c["status"] == "out_of_service"],
        "chemical": chemical,
        "chemical_low": chemical["low"],
    }


def report(
    store: Store,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    on = on or date.today()
    fills = list_fills(store, from_date=from_date, to_date=to_date)
    by_loco: dict[str, dict[str, int]] = {}
    for fill in fills:
        entry = by_loco.setdefault(
            str(fill["locomotive"]), {"fills": 0, "litres": 0, "dose_ml": 0}
        )
        entry["fills"] += 1
        entry["litres"] += int(fill["litres"])
        entry["dose_ml"] += int(fill["dose_ml"])
    columns = list_columns(store, on=on)
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "from": from_date.isoformat() if from_date else None,
        "to": to_date.isoformat() if to_date else None,
        "columns": len(columns),
        "active_columns": sum(1 for c in columns if c["status"] == "active"),
        "fills": len(fills),
        "litres": sum(int(f["litres"]) for f in fills),
        "dose_ml": sum(int(f["dose_ml"]) for f in fills),
        "by_locomotive": by_loco,
        "chemical": chemical_view(store),
        "sample_overdue": [c["code"] for c in due["sample_overdue"]],
        "sample_failing": [c["code"] for c in due["sample_failing"]],
        "tank_low": [c["code"] for c in due["tank_low"]],
    }
