"""Utilities, generation and carbon: meters, bills, solar, projects.

This is the station buildings' energy ledger, distinct from ``fuel``
(coal, diesel and locomotive water).  A meter is one supply point at
one station for one utility -- electricity or gas in kWh, water in
cubic metres -- with a serial, a tariff in cents per unit and a
standing charge in cents per day.  One active main meter per station
and utility; extra meters must declare themselves submeters (and may
name the main meter they sit behind).

Readings are cumulative dial values.  Consumption and its cost are
derived once, when the reading lands, and frozen on the reading row:
units since the previous reading, times the tariff then in force,
plus the standing charge for the days between readings.  A later
tariff change therefore never rewrites history.  A dial that goes
backwards is a rollover only when the meter declares its dial digits
and the implied consumption is plausible for the elapsed days;
otherwise the reading is refused rather than guessed at.

Bills reconcile against the readings covering their period: metered
units are the consumption of readings dated inside ``(from, to]``, and
the variance against billed units is derived, never asserted.  A bill
may be queried, and paying one whose amount differs from the bill, or
whose units vary from the metered figure by more than ten percent,
needs a written explanation on record.

Solar arrays generate against a cumulative inverter reading.  Each
generation period splits into exported and self-used kWh by the
array's export percentage, export earns the export rate, and actual
output is scored against a simple seasonal expected yield per kWp so
an underperforming array is visible instead of anecdotal.

Carbon factors are versioned per utility (grams CO2e per unit from an
effective date; the latest applicable factor wins, applied per
reading date).  Efficiency projects move proposed -> approved ->
installed -> verified; verification is earned from the meter itself,
comparing average daily consumption before and after installation,
and payback is derived from cost over annual saving throughout.
Consumption spikes -- a period averaging more than twice the meter's
trailing daily average -- surface as anomalies in the due list and
the report.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from fractions import Fraction
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import format_money, require_choice, require_int_range, require_text

Ref = str | int
UTILITIES = ("electricity", "gas", "water")
UNITS = {"electricity": "kwh", "gas": "kwh", "water": "m3"}
METER_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
ARRAY_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
BILL_STATUSES: dict[str, tuple[str, ...]] = {
    "issued": ("queried", "paid"),
    "queried": ("issued", "paid"),
    "paid": (),
}
PROJECT_KINDS = ("led", "insulation", "heat_pump", "draught")
PROJECT_STATUSES: dict[str, tuple[str, ...]] = {
    "proposed": ("approved",),
    "approved": ("installed",),
    "installed": ("verified",),
    "verified": (),
}
# Plausibility ceiling for a rollover, units per day by utility.  A
# heritage station drawing more than this has a misread dial, not a
# busy week.
MAX_DAILY_UNITS = {"electricity": 5000, "gas": 5000, "water": 1000}
# Expected solar yield, kWh per kWp per calendar month (Jan..Dec),
# a temperate-climate rule of thumb totalling 960 kWh/kWp/year.
EXPECTED_YIELD_PER_KWP = (35, 50, 80, 105, 120, 125, 120, 110, 85, 60, 40, 30)
UNDERPERFORMANCE_PERCENT = 70
MIN_PERFORMANCE_DAYS = 28
BILL_VARIANCE_PERCENT = 10
STALE_READING_DAYS = 45
DUE_WINDOW_DAYS = 14
VERIFY_MIN_DAYS = 28
SPIKE_RATIO_PERCENT = 200
SPIKE_MIN_EXCESS_UNITS = 50


def _round_half_away(value: Fraction) -> int:
    """Nearest integer, halves away from zero (money/percent maths)."""
    if value >= 0:
        return int(value + Fraction(1, 2))
    return -int(-value + Fraction(1, 2))


def percent_of(part: int, whole: int) -> int | None:
    """``part`` as a whole-number percentage of ``whole``."""
    if whole == 0:
        return None
    return _round_half_away(Fraction(part * 100, whole))


def consumption_between(
    previous: int,
    current: int,
    *,
    dial_digits: int | None,
    utility: str,
    days: int,
) -> tuple[int, bool]:
    """Units between two cumulative readings, and whether it rolled.

    A backwards dial is accepted as a rollover only when the meter
    declares its dial digits and the implied consumption fits the
    utility's plausible daily ceiling for the elapsed days.
    """
    if current >= previous:
        return current - previous, False
    if dial_digits is None:
        raise ConflictError(
            f"reading {current} is below the previous {previous} and the"
            " meter declares no dial digits; refusing to guess a rollover"
        )
    modulus = 10**dial_digits
    units = (modulus - previous) + current
    ceiling = MAX_DAILY_UNITS[utility] * days
    if units > ceiling:
        raise ConflictError(
            f"rollover from {previous} to {current} implies {units} units"
            f" in {days} days, over the plausible {ceiling}; check the dial"
        )
    return units, True


def reading_cost_cents(
    units: int, tariff_cents_per_unit: int, standing_cents_per_day: int, days: int
) -> int:
    """Unit charge plus standing charge for the elapsed days."""
    return units * tariff_cents_per_unit + standing_cents_per_day * days


def expected_kwh_for(capacity_watts: int, start: date, end: date) -> int:
    """Seasonal expected generation for the period ``(start, end]``.

    Each calendar month contributes its per-kWp yield pro-rated by
    the days of the period falling in it, scaled by capacity.
    """
    total = Fraction(0)
    cursor = start + timedelta(days=1)
    while cursor <= end:
        month_days = calendar.monthrange(cursor.year, cursor.month)[1]
        month_end = date(cursor.year, cursor.month, month_days)
        segment_end = min(month_end, end)
        segment_days = (segment_end - cursor).days + 1
        total += Fraction(
            capacity_watts * EXPECTED_YIELD_PER_KWP[cursor.month - 1] * segment_days,
            1000 * month_days,
        )
        cursor = segment_end + timedelta(days=1)
    return _round_half_away(total)


def payback_years(cost_cents: int, annual_saving_cents: int) -> float | None:
    """Years for annual savings to repay a project's cost."""
    if annual_saving_cents <= 0:
        return None
    return round(cost_cents / annual_saving_cents, 2)


def _get(store: Store, table: str, ref: Ref, what: str) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {what}: {ref!r}")
    return row


def get_meter(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "energy_meters", ref, "energy meter")


def get_bill(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "energy_bills", ref, "energy bill")


def get_array(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "energy_arrays", ref, "generation array")


def get_project(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "energy_projects", ref, "efficiency project")


def _station_code(store: Store, station_id: int) -> str:
    return str(get_station(store, station_id)["code"])


def _meter_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    totals = store.one(
        "SELECT COUNT(*) AS readings,"
        " COALESCE(SUM(consumption_units), 0) AS units,"
        " COALESCE(SUM(cost_cents), 0) AS cost_cents,"
        " MAX(read_on) AS last_read_on FROM energy_readings"
        " WHERE meter_id = ?",
        (row["id"],),
    )
    bills = store.one(
        "SELECT COUNT(*) AS open_bills,"
        " COALESCE(SUM(amount_cents), 0) AS outstanding_cents"
        " FROM energy_bills WHERE meter_id = ?"
        " AND status IN ('issued', 'queried')",
        (row["id"],),
    )
    parent = None
    if row["parent_meter_id"] is not None:
        parent = get_meter(store, int(row["parent_meter_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "station": _station_code(store, int(row["station_id"])),
        "utility": row["utility"],
        "serial": row["serial"],
        "unit": row["unit"],
        "tariff_cents_per_unit": row["tariff_cents_per_unit"],
        "tariff": format_money(int(row["tariff_cents_per_unit"])),
        "standing_charge_cents_per_day": row["standing_charge_cents_per_day"],
        "standing_charge": format_money(int(row["standing_charge_cents_per_day"])),
        "dial_digits": row["dial_digits"],
        "is_submeter": bool(row["is_submeter"]),
        "parent_meter": parent,
        "status": row["status"],
        "installed_on": row["installed_on"],
        "retired_on": row["retired_on"],
        "readings": int(totals["readings"]) if totals else 0,
        "total_units": int(totals["units"]) if totals else 0,
        "total_cost_cents": int(totals["cost_cents"]) if totals else 0,
        "last_read_on": totals["last_read_on"] if totals else None,
        "open_bills": int(bills["open_bills"]) if bills else 0,
        "outstanding_cents": int(bills["outstanding_cents"]) if bills else 0,
    }


def _reading_view(row: dict[str, Any]) -> dict[str, Any]:
    cost = row["cost_cents"]
    return {
        "code": row["code"],
        "read_on": row["read_on"],
        "value_units": row["value_units"],
        "estimated": bool(row["estimated"]),
        "consumption_units": row["consumption_units"],
        "days": row["days"],
        "cost_cents": cost,
        "cost": format_money(int(cost)) if cost is not None else None,
        "rollover": bool(row["rollover"]),
        "daily_units": (
            round(int(row["consumption_units"]) / int(row["days"]), 2)
            if row["consumption_units"] is not None
            else None
        ),
    }


def _readings(store: Store, meter_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM energy_readings WHERE meter_id = ?" " ORDER BY read_on, id",
        (meter_id,),
    )


def add_meter(
    store: Store,
    actor: str | None,
    *,
    station_ref: Ref,
    utility: str,
    serial: str,
    tariff_cents_per_unit: int,
    standing_charge_cents_per_day: int = 0,
    unit: str | None = None,
    dial_digits: int | None = None,
    is_submeter: bool = False,
    parent_ref: Ref | None = None,
    installed_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(utility, UTILITIES, "utility")
    serial = require_text(serial, what="meter serial", max_len=40).upper()
    tariff_cents_per_unit = require_int_range(
        tariff_cents_per_unit,
        what="tariff_cents_per_unit",
        low=0,
        high=100_000,
    )
    standing_charge_cents_per_day = require_int_range(
        standing_charge_cents_per_day,
        what="standing_charge_cents_per_day",
        low=0,
        high=100_000,
    )
    if dial_digits is not None:
        dial_digits = require_int_range(dial_digits, what="dial_digits", low=3, high=8)
    expected_unit = UNITS[utility]
    if unit is not None and unit != expected_unit:
        raise ValidationError(f"{utility} is metered in {expected_unit}, not {unit!r}")
    if parent_ref is not None and not is_submeter:
        raise ValidationError("only a submeter may name a parent meter")
    on = on or date.today()
    installed_on = installed_on or on
    if installed_on > on:
        raise ValidationError("a meter cannot be installed in the future")
    with store.write():
        station = get_station(store, station_ref)
        if station["status"] == "closed":
            raise ConflictError(f"station {station['code']} is closed")
        parent_id: int | None = None
        if parent_ref is not None:
            parent = get_meter(store, parent_ref)
            if parent["is_submeter"]:
                raise ConflictError(
                    f"{parent['code']} is itself a submeter; submeters sit"
                    " behind the main meter"
                )
            if (
                int(parent["station_id"]) != int(station["id"])
                or parent["utility"] != utility
            ):
                raise ConflictError(
                    f"parent {parent['code']} is not a {utility} meter at"
                    f" {station['code']}"
                )
            if parent["status"] != "active":
                raise ConflictError(f"parent meter {parent['code']} is retired")
            parent_id = int(parent["id"])
        if not is_submeter:
            clash = store.one(
                "SELECT code FROM energy_meters WHERE station_id = ?"
                " AND utility = ? AND status = 'active'"
                " AND is_submeter = 0",
                (station["id"], utility),
            )
            if clash:
                raise ConflictError(
                    f"{station['code']} already has active {utility} meter"
                    f" {clash['code']}; retire it first or add a submeter"
                )
        if store.one(
            "SELECT id FROM energy_meters WHERE utility = ? AND serial = ?",
            (utility, serial),
        ):
            raise ConflictError(
                f"a {utility} meter with serial {serial} already exists"
            )
        code = next_code(store, "energy_meters", "ENM")
        meter_id = store.execute(
            "INSERT INTO energy_meters (code, station_id, utility, serial,"
            " unit, tariff_cents_per_unit, standing_charge_cents_per_day,"
            " dial_digits, is_submeter, parent_meter_id, status,"
            " installed_on, retired_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, NULL, ?)",
            (
                code,
                station["id"],
                utility,
                serial,
                expected_unit,
                tariff_cents_per_unit,
                standing_charge_cents_per_day,
                dial_digits,
                1 if is_submeter else 0,
                parent_id,
                installed_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "energy.meter.add",
            "energy_meters",
            meter_id,
            {"code": code, "station": station["code"], "utility": utility},
        )
        return _meter_view(store, get_meter(store, meter_id))


def set_meter_status(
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
    with store.write():
        row = get_meter(store, ref)
        check_transition("energy meter", str(row["status"]), status, METER_STATUSES)
        if status == "retired":
            if on.isoformat() < str(row["installed_on"]):
                raise ValidationError("a meter cannot retire before installation")
            open_bills = store.one(
                "SELECT COUNT(*) AS n FROM energy_bills WHERE meter_id = ?"
                " AND status IN ('issued', 'queried')",
                (row["id"],),
            )
            if open_bills and int(open_bills["n"]):
                raise ConflictError(
                    f"{row['code']} still has {open_bills['n']} open bills;"
                    " settle them before retiring it"
                )
            children = store.one(
                "SELECT COUNT(*) AS n FROM energy_meters"
                " WHERE parent_meter_id = ? AND status = 'active'",
                (row["id"],),
            )
            if children and int(children["n"]):
                raise ConflictError(
                    f"{row['code']} still has {children['n']} active"
                    " submeters behind it"
                )
        if status == "active" and not row["is_submeter"]:
            clash = store.one(
                "SELECT code FROM energy_meters WHERE station_id = ?"
                " AND utility = ? AND status = 'active'"
                " AND is_submeter = 0 AND id <> ?",
                (row["station_id"], row["utility"], row["id"]),
            )
            if clash:
                raise ConflictError(
                    f"{clash['code']} is already the active {row['utility']}"
                    " main meter at that station"
                )
        store.execute(
            "UPDATE energy_meters SET status = ?, retired_on = ? WHERE id = ?",
            (
                status,
                on.isoformat() if status == "retired" else None,
                row["id"],
            ),
        )
        store.audit(
            actor,
            "energy.meter.status",
            "energy_meters",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _meter_view(store, get_meter(store, int(row["id"])))


def update_meter_tariff(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    tariff_cents_per_unit: int,
    standing_charge_cents_per_day: int,
    on: date | None = None,
) -> dict[str, Any]:
    """New tariff for future readings; frozen reading costs stand."""
    actor = require_actor(actor)
    tariff_cents_per_unit = require_int_range(
        tariff_cents_per_unit, what="tariff_cents_per_unit", low=0, high=100_000
    )
    standing_charge_cents_per_day = require_int_range(
        standing_charge_cents_per_day,
        what="standing_charge_cents_per_day",
        low=0,
        high=100_000,
    )
    on = on or date.today()
    with store.write():
        row = get_meter(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"{row['code']} is retired; its tariff is history")
        store.execute(
            "UPDATE energy_meters SET tariff_cents_per_unit = ?,"
            " standing_charge_cents_per_day = ? WHERE id = ?",
            (tariff_cents_per_unit, standing_charge_cents_per_day, row["id"]),
        )
        store.audit(
            actor,
            "energy.meter.tariff",
            "energy_meters",
            int(row["id"]),
            {
                "code": row["code"],
                "tariff_cents_per_unit": tariff_cents_per_unit,
                "standing_charge_cents_per_day": standing_charge_cents_per_day,
                "on": on.isoformat(),
            },
        )
        return _meter_view(store, get_meter(store, int(row["id"])))


def record_reading(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    read_on: date,
    value_units: int,
    estimated: bool = False,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    value_units = require_int_range(
        value_units, what="value_units", low=0, high=99_999_999
    )
    on = on or date.today()
    if read_on > on:
        raise ValidationError("a meter cannot be read in the future")
    with store.write():
        meter = get_meter(store, ref)
        if meter["status"] != "active":
            raise ConflictError(f"{meter['code']} is retired; no more readings")
        if read_on.isoformat() < str(meter["installed_on"]):
            raise ValidationError(
                f"{meter['code']} was installed {meter['installed_on']};"
                " the reading predates it"
            )
        dial_digits = meter["dial_digits"]
        if dial_digits is not None and value_units >= 10 ** int(dial_digits):
            raise ValidationError(
                f"a {dial_digits}-digit dial cannot show {value_units}"
            )
        previous = store.one(
            "SELECT * FROM energy_readings WHERE meter_id = ?"
            " ORDER BY read_on DESC, id DESC LIMIT 1",
            (meter["id"],),
        )
        consumption: int | None = None
        days: int | None = None
        cost: int | None = None
        rollover = False
        if previous is not None:
            if read_on.isoformat() <= str(previous["read_on"]):
                raise ConflictError(
                    f"{meter['code']} already has a reading on"
                    f" {previous['read_on']}; readings land in date order"
                )
            days = (read_on - date.fromisoformat(str(previous["read_on"]))).days
            consumption, rollover = consumption_between(
                int(previous["value_units"]),
                value_units,
                dial_digits=int(dial_digits) if dial_digits is not None else None,
                utility=str(meter["utility"]),
                days=days,
            )
            cost = reading_cost_cents(
                consumption,
                int(meter["tariff_cents_per_unit"]),
                int(meter["standing_charge_cents_per_day"]),
                days,
            )
        code = next_code(store, "energy_readings", "ENR")
        reading_id = store.execute(
            "INSERT INTO energy_readings (code, meter_id, read_on,"
            " value_units, estimated, consumption_units, days, cost_cents,"
            " rollover, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                meter["id"],
                read_on.isoformat(),
                value_units,
                1 if estimated else 0,
                consumption,
                days,
                cost,
                1 if rollover else 0,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "energy.reading.add",
            "energy_readings",
            reading_id,
            {
                "code": code,
                "meter": meter["code"],
                "consumption_units": consumption,
                "rollover": rollover,
            },
        )
        view = _meter_view(store, get_meter(store, int(meter["id"])))
        row = store.one("SELECT * FROM energy_readings WHERE id = ?", (reading_id,))
        view["reading"] = _reading_view(row) if row else None
        return view


def list_meters(
    store: Store,
    *,
    utility: str | None = None,
    status: str | None = None,
    station_ref: Ref | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    for value, column, choices in (
        (utility, "utility", UTILITIES),
        (status, "status", tuple(METER_STATUSES)),
    ):
        if value is not None:
            require_choice(value, choices, column)
            clauses.append(f"{column} = ?")
            params.append(value)
    if station_ref is not None:
        clauses.append("station_id = ?")
        params.append(int(get_station(store, station_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM energy_meters{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_meter_view(store, row) for row in rows]


def list_readings(
    store: Store,
    ref: Ref,
    *,
    from_on: date | None = None,
    to_on: date | None = None,
) -> list[dict[str, Any]]:
    meter = get_meter(store, ref)
    return [
        _reading_view(row)
        for row in _readings(store, int(meter["id"]))
        if (from_on is None or str(row["read_on"]) >= from_on.isoformat())
        and (to_on is None or str(row["read_on"]) <= to_on.isoformat())
    ]


def show_meter(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_meter(store, ref)
    view = _meter_view(store, row)
    view["on"] = on.isoformat()
    view["readings_detail"] = [
        _reading_view(r) for r in _readings(store, int(row["id"]))
    ]
    view["bills"] = [
        _bill_view(store, b, on)
        for b in store.all(
            "SELECT * FROM energy_bills WHERE meter_id = ?" " ORDER BY period_from, id",
            (row["id"],),
        )
    ]
    view["anomalies"] = [
        a for a in detect_anomalies(store, on=on) if a["meter"] == row["code"]
    ]
    return view


def _bill_reconciliation(
    store: Store, meter: dict[str, Any], bill: dict[str, Any]
) -> dict[str, Any]:
    """Metered units and expected amount for a bill's period.

    Metered units are the frozen consumption of readings dated in
    ``(period_from, period_to]``.  Coverage is exact only when
    readings sit on both boundary dates; anything else is partial
    (or none), and the variance must be read with that in mind.
    """
    rows = store.all(
        "SELECT * FROM energy_readings WHERE meter_id = ?"
        " AND read_on > ? AND read_on <= ?"
        " AND consumption_units IS NOT NULL ORDER BY read_on",
        (meter["id"], bill["period_from"], bill["period_to"]),
    )
    boundaries = {
        str(r["read_on"])
        for r in store.all(
            "SELECT read_on FROM energy_readings WHERE meter_id = ?"
            " AND read_on IN (?, ?)",
            (meter["id"], bill["period_from"], bill["period_to"]),
        )
    }
    if not rows:
        coverage = "none"
        metered: int | None = None
    else:
        metered = sum(int(r["consumption_units"]) for r in rows)
        coverage = (
            "exact"
            if boundaries == {str(bill["period_from"]), str(bill["period_to"])}
            else "partial"
        )
    period_days = (
        date.fromisoformat(str(bill["period_to"]))
        - date.fromisoformat(str(bill["period_from"]))
    ).days
    expected = (
        reading_cost_cents(
            metered,
            int(meter["tariff_cents_per_unit"]),
            int(meter["standing_charge_cents_per_day"]),
            period_days,
        )
        if metered is not None
        else None
    )
    variance_units = (
        int(bill["units_billed"]) - metered if metered is not None else None
    )
    return {
        "metered_units": metered,
        "coverage": coverage,
        "period_days": period_days,
        "expected_amount_cents": expected,
        "variance_units": variance_units,
        "variance_percent": (
            percent_of(variance_units, metered)
            if variance_units is not None and metered
            else None
        ),
        "amount_variance_cents": (
            int(bill["amount_cents"]) - expected if expected is not None else None
        ),
    }


def _bill_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    meter = get_meter(store, int(row["meter_id"]))
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "meter": meter["code"],
        "station": _station_code(store, int(meter["station_id"])),
        "utility": meter["utility"],
        "unit": meter["unit"],
        "period_from": row["period_from"],
        "period_to": row["period_to"],
        "due_on": row["due_on"],
        "units_billed": row["units_billed"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "status": row["status"],
        "variance_explanation": row["variance_explanation"],
        "paid_on": row["paid_on"],
        "paid_amount_cents": row["paid_amount_cents"],
        "overdue": row["status"] in ("issued", "queried")
        and str(row["due_on"]) < on.isoformat(),
        "days_overdue": (
            (on - date.fromisoformat(str(row["due_on"]))).days
            if row["status"] in ("issued", "queried")
            and str(row["due_on"]) < on.isoformat()
            else 0
        ),
    }
    view.update(_bill_reconciliation(store, meter, row))
    return view


def record_bill(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    period_from: date,
    period_to: date,
    due_on: date,
    units_billed: int,
    amount_cents: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    units_billed = require_int_range(
        units_billed, what="units_billed", low=0, high=10_000_000
    )
    amount_cents = require_int_range(
        amount_cents, what="amount_cents", low=0, high=100_000_000
    )
    if period_from >= period_to:
        raise ValidationError("a bill period must run forwards")
    if due_on < period_from:
        raise ValidationError("a bill cannot fall due before its period starts")
    on = on or date.today()
    if period_to > on:
        raise ValidationError("a bill cannot cover a period that has not ended")
    with store.write():
        meter = get_meter(store, ref)
        overlap = store.one(
            "SELECT code FROM energy_bills WHERE meter_id = ?"
            " AND period_from < ? AND ? < period_to",
            (meter["id"], period_to.isoformat(), period_from.isoformat()),
        )
        if overlap:
            raise ConflictError(
                f"{overlap['code']} already bills {meter['code']} for an"
                " overlapping period"
            )
        code = next_code(store, "energy_bills", "ENB")
        bill_id = store.execute(
            "INSERT INTO energy_bills (code, meter_id, period_from,"
            " period_to, due_on, units_billed, amount_cents, status,"
            " variance_explanation, paid_on, paid_amount_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'issued', '', NULL, NULL, ?)",
            (
                code,
                meter["id"],
                period_from.isoformat(),
                period_to.isoformat(),
                due_on.isoformat(),
                units_billed,
                amount_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "energy.bill.add",
            "energy_bills",
            bill_id,
            {"code": code, "meter": meter["code"], "amount_cents": amount_cents},
        )
        return _bill_view(store, get_bill(store, bill_id), on)


def set_bill_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    explanation: str = "",
    paid_amount_cents: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    explanation = explanation.strip()[:300]
    if paid_amount_cents is not None:
        paid_amount_cents = require_int_range(
            paid_amount_cents,
            what="paid_amount_cents",
            low=0,
            high=100_000_000,
        )
        if status != "paid":
            raise ValidationError("a paid amount only lands with payment")
    with store.write():
        row = get_bill(store, ref)
        check_transition("energy bill", str(row["status"]), status, BILL_STATUSES)
        stored = str(row["variance_explanation"])
        effective = explanation or stored
        paid_amount: int | None = None
        if status == "queried" and not effective:
            raise ValidationError("querying a bill needs the reason on record")
        if status == "paid":
            paid_amount = (
                paid_amount_cents
                if paid_amount_cents is not None
                else int(row["amount_cents"])
            )
            if paid_amount != int(row["amount_cents"]) and not effective:
                raise ConflictError(
                    f"paying {format_money(paid_amount)} against a bill of"
                    f" {format_money(int(row['amount_cents']))} needs an"
                    " explanation on record"
                )
            meter = get_meter(store, int(row["meter_id"]))
            variance = _bill_reconciliation(store, meter, row)["variance_percent"]
            if (
                variance is not None
                and abs(int(variance)) > BILL_VARIANCE_PERCENT
                and not effective
            ):
                raise ConflictError(
                    f"billed units vary {variance}% from the metered"
                    " figure; explain the variance before paying"
                )
        store.execute(
            "UPDATE energy_bills SET status = ?, variance_explanation = ?,"
            " paid_on = ?, paid_amount_cents = ? WHERE id = ?",
            (
                status,
                effective,
                on.isoformat() if status == "paid" else None,
                paid_amount,
                row["id"],
            ),
        )
        store.audit(
            actor,
            "energy.bill.status",
            "energy_bills",
            int(row["id"]),
            {"code": row["code"], "status": status, "explanation": effective},
        )
        return _bill_view(store, get_bill(store, int(row["id"])), on)


def list_bills(
    store: Store,
    *,
    status: str | None = None,
    meter_ref: Ref | None = None,
    overdue_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, tuple(BILL_STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if meter_ref is not None:
        clauses.append("meter_id = ?")
        params.append(int(get_meter(store, meter_ref)["id"]))
    if overdue_only:
        clauses.append("status IN ('issued', 'queried') AND due_on < ?")
        params.append(on.isoformat())
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM energy_bills{where} ORDER BY due_on, code",  # noqa: S608
        tuple(params),
    )
    return [_bill_view(store, row, on) for row in rows]


def show_bill(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return _bill_view(store, get_bill(store, ref), on)


def _generation_view(row: dict[str, Any]) -> dict[str, Any]:
    performance = row["performance_percent"]
    return {
        "code": row["code"],
        "read_on": row["read_on"],
        "cumulative_kwh": row["cumulative_kwh"],
        "generated_kwh": row["generated_kwh"],
        "days": row["days"],
        "exported_kwh": row["exported_kwh"],
        "self_use_kwh": row["self_use_kwh"],
        "income_cents": row["income_cents"],
        "income": (
            format_money(int(row["income_cents"]))
            if row["income_cents"] is not None
            else None
        ),
        "expected_kwh": row["expected_kwh"],
        "performance_percent": performance,
        "underperforming": bool(
            performance is not None
            and int(performance) < UNDERPERFORMANCE_PERCENT
            and row["days"] is not None
            and int(row["days"]) >= MIN_PERFORMANCE_DAYS
        ),
    }


def _array_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    totals = store.one(
        "SELECT COUNT(*) AS readings,"
        " COALESCE(SUM(generated_kwh), 0) AS generated_kwh,"
        " COALESCE(SUM(exported_kwh), 0) AS exported_kwh,"
        " COALESCE(SUM(self_use_kwh), 0) AS self_use_kwh,"
        " COALESCE(SUM(income_cents), 0) AS income_cents"
        " FROM energy_generation WHERE array_id = ?",
        (row["id"],),
    )
    latest = store.one(
        "SELECT * FROM energy_generation WHERE array_id = ?"
        " AND generated_kwh IS NOT NULL ORDER BY read_on DESC, id DESC"
        " LIMIT 1",
        (row["id"],),
    )
    latest_view = _generation_view(latest) if latest else None
    return {
        "id": row["id"],
        "code": row["code"],
        "station": _station_code(store, int(row["station_id"])),
        "name": row["name"],
        "capacity_watts": row["capacity_watts"],
        "capacity_kwp": round(int(row["capacity_watts"]) / 1000, 3),
        "installed_on": row["installed_on"],
        "export_percent": row["export_percent"],
        "export_rate_cents_per_kwh": row["export_rate_cents_per_kwh"],
        "export_rate": format_money(int(row["export_rate_cents_per_kwh"])),
        "status": row["status"],
        "retired_on": row["retired_on"],
        "readings": int(totals["readings"]) if totals else 0,
        "generated_kwh": int(totals["generated_kwh"]) if totals else 0,
        "exported_kwh": int(totals["exported_kwh"]) if totals else 0,
        "self_use_kwh": int(totals["self_use_kwh"]) if totals else 0,
        "income_cents": int(totals["income_cents"]) if totals else 0,
        "income": format_money(int(totals["income_cents"]) if totals else 0),
        "latest": latest_view,
        "underperforming": bool(latest_view and latest_view["underperforming"]),
    }


def add_array(
    store: Store,
    actor: str | None,
    *,
    station_ref: Ref,
    name: str,
    capacity_watts: int,
    installed_on: date,
    export_percent: int,
    export_rate_cents_per_kwh: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    name = require_text(name, what="array name", max_len=120)
    capacity_watts = require_int_range(
        capacity_watts, what="capacity_watts", low=100, high=1_000_000
    )
    export_percent = require_int_range(
        export_percent, what="export_percent", low=0, high=100
    )
    export_rate_cents_per_kwh = require_int_range(
        export_rate_cents_per_kwh,
        what="export_rate_cents_per_kwh",
        low=0,
        high=100_000,
    )
    on = on or date.today()
    if installed_on > on:
        raise ValidationError("an array cannot be installed in the future")
    with store.write():
        station = get_station(store, station_ref)
        if station["status"] == "closed":
            raise ConflictError(f"station {station['code']} is closed")
        code = next_code(store, "energy_arrays", "ENA")
        array_id = store.execute(
            "INSERT INTO energy_arrays (code, station_id, name,"
            " capacity_watts, installed_on, export_percent,"
            " export_rate_cents_per_kwh, status, retired_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', NULL, ?)",
            (
                code,
                station["id"],
                name,
                capacity_watts,
                installed_on.isoformat(),
                export_percent,
                export_rate_cents_per_kwh,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "energy.array.add",
            "energy_arrays",
            array_id,
            {"code": code, "station": station["code"], "name": name},
        )
        return _array_view(store, get_array(store, array_id))


def set_array_status(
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
    with store.write():
        row = get_array(store, ref)
        check_transition("generation array", str(row["status"]), status, ARRAY_STATUSES)
        if status == "retired" and on.isoformat() < str(row["installed_on"]):
            raise ValidationError("an array cannot retire before installation")
        store.execute(
            "UPDATE energy_arrays SET status = ?, retired_on = ? WHERE id = ?",
            (status, on.isoformat() if status == "retired" else None, row["id"]),
        )
        store.audit(
            actor,
            "energy.array.status",
            "energy_arrays",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _array_view(store, get_array(store, int(row["id"])))


def record_generation(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    read_on: date,
    cumulative_kwh: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    cumulative_kwh = require_int_range(
        cumulative_kwh, what="cumulative_kwh", low=0, high=99_999_999
    )
    on = on or date.today()
    if read_on > on:
        raise ValidationError("generation cannot be read in the future")
    with store.write():
        array = get_array(store, ref)
        if array["status"] != "active":
            raise ConflictError(f"{array['code']} is retired; no more readings")
        if read_on.isoformat() < str(array["installed_on"]):
            raise ValidationError(
                f"{array['code']} was installed {array['installed_on']};"
                " the reading predates it"
            )
        previous = store.one(
            "SELECT * FROM energy_generation WHERE array_id = ?"
            " ORDER BY read_on DESC, id DESC LIMIT 1",
            (array["id"],),
        )
        generated: int | None = None
        days: int | None = None
        exported: int | None = None
        self_use: int | None = None
        income: int | None = None
        expected: int | None = None
        performance: int | None = None
        if previous is not None:
            if read_on.isoformat() <= str(previous["read_on"]):
                raise ConflictError(
                    f"{array['code']} already has a reading on"
                    f" {previous['read_on']}; readings land in date order"
                )
            if cumulative_kwh < int(previous["cumulative_kwh"]):
                raise ConflictError(
                    f"cumulative generation fell from"
                    f" {previous['cumulative_kwh']} to {cumulative_kwh} kWh;"
                    " check the inverter reading"
                )
            previous_on = date.fromisoformat(str(previous["read_on"]))
            days = (read_on - previous_on).days
            generated = cumulative_kwh - int(previous["cumulative_kwh"])
            exported = _round_half_away(
                Fraction(generated * int(array["export_percent"]), 100)
            )
            self_use = generated - exported
            income = exported * int(array["export_rate_cents_per_kwh"])
            expected = expected_kwh_for(
                int(array["capacity_watts"]), previous_on, read_on
            )
            performance = percent_of(generated, expected) if expected else None
        code = next_code(store, "energy_generation", "ENG")
        generation_id = store.execute(
            "INSERT INTO energy_generation (code, array_id, read_on,"
            " cumulative_kwh, generated_kwh, days, exported_kwh,"
            " self_use_kwh, income_cents, expected_kwh,"
            " performance_percent, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                array["id"],
                read_on.isoformat(),
                cumulative_kwh,
                generated,
                days,
                exported,
                self_use,
                income,
                expected,
                performance,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "energy.generation.add",
            "energy_generation",
            generation_id,
            {"code": code, "array": array["code"], "generated_kwh": generated},
        )
        view = _array_view(store, get_array(store, int(array["id"])))
        row = store.one(
            "SELECT * FROM energy_generation WHERE id = ?", (generation_id,)
        )
        view["generation"] = _generation_view(row) if row else None
        return view


def list_arrays(
    store: Store,
    *,
    status: str | None = None,
    station_ref: Ref | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, tuple(ARRAY_STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if station_ref is not None:
        clauses.append("station_id = ?")
        params.append(int(get_station(store, station_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM energy_arrays{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_array_view(store, row) for row in rows]


def show_array(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_array(store, ref)
    view = _array_view(store, row)
    view["on"] = on.isoformat()
    view["generation_detail"] = [
        _generation_view(r)
        for r in store.all(
            "SELECT * FROM energy_generation WHERE array_id = ?"
            " ORDER BY read_on, id",
            (row["id"],),
        )
    ]
    return view


def _factor_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": row["code"],
        "utility": row["utility"],
        "unit": UNITS[str(row["utility"])],
        "grams_per_unit": row["grams_per_unit"],
        "effective_from": row["effective_from"],
        "source": row["source"],
    }


def add_carbon_factor(
    store: Store,
    actor: str | None,
    *,
    utility: str,
    grams_per_unit: int,
    effective_from: date,
    source: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(utility, UTILITIES, "utility")
    grams_per_unit = require_int_range(
        grams_per_unit, what="grams_per_unit", low=0, high=100_000
    )
    with store.write():
        if store.one(
            "SELECT id FROM energy_carbon_factors"
            " WHERE utility = ? AND effective_from = ?",
            (utility, effective_from.isoformat()),
        ):
            raise ConflictError(
                f"a {utility} carbon factor already takes effect"
                f" {effective_from.isoformat()}"
            )
        code = next_code(store, "energy_carbon_factors", "ENC")
        factor_id = store.execute(
            "INSERT INTO energy_carbon_factors (code, utility,"
            " grams_per_unit, effective_from, source, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                utility,
                grams_per_unit,
                effective_from.isoformat(),
                source.strip()[:200],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "energy.carbon_factor.add",
            "energy_carbon_factors",
            factor_id,
            {"code": code, "utility": utility, "grams_per_unit": grams_per_unit},
        )
        row = store.one(
            "SELECT * FROM energy_carbon_factors WHERE id = ?", (factor_id,)
        )
        return _factor_view(row) if row else {}


def list_carbon_factors(
    store: Store, *, utility: str | None = None
) -> list[dict[str, Any]]:
    if utility is not None:
        require_choice(utility, UTILITIES, "utility")
        rows = store.all(
            "SELECT * FROM energy_carbon_factors WHERE utility = ?"
            " ORDER BY effective_from, id",
            (utility,),
        )
    else:
        rows = store.all(
            "SELECT * FROM energy_carbon_factors"
            " ORDER BY utility, effective_from, id"
        )
    return [_factor_view(row) for row in rows]


def factor_for(store: Store, utility: str, on: date) -> dict[str, Any] | None:
    """Latest factor effective on or before ``on``; None if none yet."""
    require_choice(utility, UTILITIES, "utility")
    row = store.one(
        "SELECT * FROM energy_carbon_factors WHERE utility = ?"
        " AND effective_from <= ? ORDER BY effective_from DESC, id DESC"
        " LIMIT 1",
        (utility, on.isoformat()),
    )
    return _factor_view(row) if row else None


def carbon_report(
    store: Store,
    *,
    from_on: date,
    to_on: date,
    operating_days: int | None = None,
) -> dict[str, Any]:
    """Units, cost and CO2e for readings dated in ``[from_on, to_on]``.

    Each reading is carbon-priced at the factor in force on its own
    date, so a factor change mid-period splits correctly.  Units
    read before any factor exists are reported as unfactored rather
    than silently zero-carbon.
    """
    if from_on > to_on:
        raise ValidationError("the carbon period must run forwards")
    if operating_days is not None:
        operating_days = require_int_range(
            operating_days, what="operating_days", low=1, high=3660
        )
    rows = store.all(
        "SELECT r.read_on, r.consumption_units, r.cost_cents, m.utility"
        " FROM energy_readings r JOIN energy_meters m ON m.id = r.meter_id"
        " WHERE r.consumption_units IS NOT NULL"
        " AND r.read_on >= ? AND r.read_on <= ? ORDER BY r.read_on, r.id",
        (from_on.isoformat(), to_on.isoformat()),
    )
    by_utility: dict[str, dict[str, Any]] = {
        utility: {
            "utility": utility,
            "unit": UNITS[utility],
            "units": 0,
            "cost_cents": 0,
            "grams_co2e": 0,
            "unfactored_units": 0,
            "readings": 0,
        }
        for utility in UTILITIES
    }
    for row in rows:
        bucket = by_utility[str(row["utility"])]
        units = int(row["consumption_units"])
        bucket["units"] += units
        bucket["cost_cents"] += int(row["cost_cents"] or 0)
        bucket["readings"] += 1
        factor = factor_for(
            store, str(row["utility"]), date.fromisoformat(str(row["read_on"]))
        )
        if factor is None:
            bucket["unfactored_units"] += units
        else:
            bucket["grams_co2e"] += units * int(factor["grams_per_unit"])
    utilities = []
    for utility in UTILITIES:
        bucket = by_utility[utility]
        bucket["kg_co2e"] = round(bucket["grams_co2e"] / 1000, 3)
        bucket["cost"] = format_money(int(bucket["cost_cents"]))
        utilities.append(bucket)
    total_grams = sum(int(b["grams_co2e"]) for b in utilities)
    calendar_days = (to_on - from_on).days + 1
    return {
        "from_on": from_on.isoformat(),
        "to_on": to_on.isoformat(),
        "calendar_days": calendar_days,
        "operating_days": operating_days,
        "utilities": utilities,
        "total_units": sum(int(b["units"]) for b in utilities),
        "total_cost_cents": sum(int(b["cost_cents"]) for b in utilities),
        "total_grams_co2e": total_grams,
        "total_kg_co2e": round(total_grams / 1000, 3),
        "unfactored_units": sum(int(b["unfactored_units"]) for b in utilities),
        "kg_per_calendar_day": round(total_grams / 1000 / calendar_days, 3),
        "kg_per_operating_day": (
            round(total_grams / 1000 / operating_days, 3) if operating_days else None
        ),
    }


def _project_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    meter_code = None
    if row["meter_id"] is not None:
        meter_code = get_meter(store, int(row["meter_id"]))["code"]
    verified_cents = row["verified_annual_saving_cents"]
    return {
        "id": row["id"],
        "code": row["code"],
        "station": _station_code(store, int(row["station_id"])),
        "meter": meter_code,
        "utility": row["utility"],
        "unit": UNITS[str(row["utility"])],
        "kind": row["kind"],
        "title": row["title"],
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
        "expected_annual_saving_units": row["expected_annual_saving_units"],
        "expected_annual_saving_cents": row["expected_annual_saving_cents"],
        "expected_annual_saving": format_money(
            int(row["expected_annual_saving_cents"])
        ),
        "payback_years": payback_years(
            int(row["cost_cents"]), int(row["expected_annual_saving_cents"])
        ),
        "status": row["status"],
        "approved_on": row["approved_on"],
        "installed_on": row["installed_on"],
        "verified_on": row["verified_on"],
        "verified_saving_percent": row["verified_saving_percent"],
        "verified_annual_saving_cents": verified_cents,
        "verified_payback_years": (
            payback_years(int(row["cost_cents"]), int(verified_cents))
            if verified_cents is not None
            else None
        ),
    }


def add_project(
    store: Store,
    actor: str | None,
    *,
    station_ref: Ref,
    utility: str,
    kind: str,
    title: str,
    cost_cents: int,
    expected_annual_saving_units: int,
    expected_annual_saving_cents: int,
    meter_ref: Ref | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(utility, UTILITIES, "utility")
    require_choice(kind, PROJECT_KINDS, "project kind")
    title = require_text(title, what="project title", max_len=120)
    cost_cents = require_int_range(
        cost_cents, what="cost_cents", low=0, high=100_000_000
    )
    expected_annual_saving_units = require_int_range(
        expected_annual_saving_units,
        what="expected_annual_saving_units",
        low=0,
        high=10_000_000,
    )
    expected_annual_saving_cents = require_int_range(
        expected_annual_saving_cents,
        what="expected_annual_saving_cents",
        low=0,
        high=100_000_000,
    )
    with store.write():
        station = get_station(store, station_ref)
        meter_id: int | None = None
        if meter_ref is not None:
            meter = get_meter(store, meter_ref)
            if (
                int(meter["station_id"]) != int(station["id"])
                or meter["utility"] != utility
            ):
                raise ConflictError(
                    f"meter {meter['code']} is not a {utility} meter at"
                    f" {station['code']}; savings must verify against the"
                    " supply they claim to cut"
                )
            meter_id = int(meter["id"])
        code = next_code(store, "energy_projects", "ENP")
        project_id = store.execute(
            "INSERT INTO energy_projects (code, station_id, meter_id,"
            " utility, kind, title, cost_cents,"
            " expected_annual_saving_units, expected_annual_saving_cents,"
            " status, approved_on, installed_on, verified_on,"
            " verified_saving_percent, verified_annual_saving_cents,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed',"
            " NULL, NULL, NULL, NULL, NULL, ?)",
            (
                code,
                station["id"],
                meter_id,
                utility,
                kind,
                title,
                cost_cents,
                expected_annual_saving_units,
                expected_annual_saving_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "energy.project.add",
            "energy_projects",
            project_id,
            {"code": code, "station": station["code"], "kind": kind},
        )
        return _project_view(store, get_project(store, project_id))


def _verification(store: Store, project: dict[str, Any]) -> tuple[int, int]:
    """Saving percent and annual cents from pre/post meter readings.

    Baseline is the weighted daily consumption of periods ending on
    or before installation; post-install is periods ending after it.
    Both sides need at least ``VERIFY_MIN_DAYS`` of metered days.
    """
    if project["meter_id"] is None:
        raise ConflictError(
            f"{project['code']} names no meter; there is nothing to"
            " verify its saving against"
        )
    installed_on = str(project["installed_on"])
    sides: dict[str, tuple[int, int]] = {}
    queries = (
        (
            "baseline",
            "SELECT COALESCE(SUM(consumption_units), 0) AS units,"
            " COALESCE(SUM(days), 0) AS days, COUNT(*) AS readings"
            " FROM energy_readings WHERE meter_id = ? AND read_on <= ?"
            " AND consumption_units IS NOT NULL",
        ),
        (
            "post-install",
            "SELECT COALESCE(SUM(consumption_units), 0) AS units,"
            " COALESCE(SUM(days), 0) AS days, COUNT(*) AS readings"
            " FROM energy_readings WHERE meter_id = ? AND read_on > ?"
            " AND consumption_units IS NOT NULL",
        ),
    )
    for label, query in queries:
        row = store.one(query, (project["meter_id"], installed_on))
        units = int(row["units"]) if row else 0
        days = int(row["days"]) if row else 0
        if days < VERIFY_MIN_DAYS or not units:
            raise ConflictError(
                f"{project['code']} cannot verify yet: {label} readings"
                f" cover {days} days and {units} units; {VERIFY_MIN_DAYS}"
                " metered days are needed on each side of installation"
            )
        sides[label] = (units, days)
    baseline_daily = Fraction(*sides["baseline"])
    post_daily = Fraction(*sides["post-install"])
    saving_percent = _round_half_away(
        (baseline_daily - post_daily) * 100 / baseline_daily
    )
    if saving_percent <= 0:
        raise ConflictError(
            f"{project['code']} shows no saving: daily use went from"
            f" {float(baseline_daily):.2f} to {float(post_daily):.2f} units"
        )
    meter = get_meter(store, int(project["meter_id"]))
    annual_cents = _round_half_away(
        (baseline_daily - post_daily) * 365 * int(meter["tariff_cents_per_unit"])
    )
    return saving_percent, annual_cents


def set_project_status(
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
    with store.write():
        row = get_project(store, ref)
        check_transition(
            "efficiency project", str(row["status"]), status, PROJECT_STATUSES
        )
        approved_on = row["approved_on"]
        installed_on = row["installed_on"]
        verified_on = row["verified_on"]
        saving_percent = row["verified_saving_percent"]
        annual_cents = row["verified_annual_saving_cents"]
        if status == "approved":
            approved_on = on.isoformat()
        elif status == "installed":
            if approved_on and on.isoformat() < str(approved_on):
                raise ValidationError("installation cannot predate approval")
            installed_on = on.isoformat()
        elif status == "verified":
            if installed_on and on.isoformat() < str(installed_on):
                raise ValidationError("verification cannot predate installation")
            saving_percent, annual_cents = _verification(store, row)
            verified_on = on.isoformat()
        store.execute(
            "UPDATE energy_projects SET status = ?, approved_on = ?,"
            " installed_on = ?, verified_on = ?,"
            " verified_saving_percent = ?,"
            " verified_annual_saving_cents = ? WHERE id = ?",
            (
                status,
                approved_on,
                installed_on,
                verified_on,
                saving_percent,
                annual_cents,
                row["id"],
            ),
        )
        store.audit(
            actor,
            "energy.project.status",
            "energy_projects",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _project_view(store, get_project(store, int(row["id"])))


def list_projects(
    store: Store,
    *,
    status: str | None = None,
    station_ref: Ref | None = None,
    utility: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    for value, column, choices in (
        (status, "status", tuple(PROJECT_STATUSES)),
        (utility, "utility", UTILITIES),
    ):
        if value is not None:
            require_choice(value, choices, column)
            clauses.append(f"{column} = ?")
            params.append(value)
    if station_ref is not None:
        clauses.append("station_id = ?")
        params.append(int(get_station(store, station_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM energy_projects{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_project_view(store, row) for row in rows]


def show_project(store: Store, ref: Ref) -> dict[str, Any]:
    return _project_view(store, get_project(store, ref))


def detect_anomalies(
    store: Store,
    *,
    on: date | None = None,
    station_ref: Ref | None = None,
    from_on: date | None = None,
    to_on: date | None = None,
) -> list[dict[str, Any]]:
    """Periods averaging over twice the meter's trailing daily use.

    The trailing average is the weighted daily consumption of all
    earlier consumption periods on that meter; at least two earlier
    periods and a material excess are required so a quiet meter's
    rounding never cries wolf.
    """
    on = on or date.today()
    meters = list_meters(store, station_ref=station_ref)
    anomalies: list[dict[str, Any]] = []
    for meter in meters:
        prior_units = 0
        prior_days = 0
        prior_periods = 0
        for row in _readings(store, int(meter["id"])):
            if row["consumption_units"] is None:
                continue
            units = int(row["consumption_units"])
            days = int(row["days"])
            if prior_periods >= 2 and prior_days > 0:
                trailing = Fraction(prior_units, prior_days)
                daily = Fraction(units, days)
                excess = units - _round_half_away(trailing * days)
                if (
                    trailing > 0
                    and daily * 100 > trailing * SPIKE_RATIO_PERCENT
                    and excess >= SPIKE_MIN_EXCESS_UNITS
                    and (from_on is None or str(row["read_on"]) >= from_on.isoformat())
                    and (to_on is None or str(row["read_on"]) <= to_on.isoformat())
                    and str(row["read_on"]) <= on.isoformat()
                ):
                    anomalies.append(
                        {
                            "meter": meter["code"],
                            "station": meter["station"],
                            "utility": meter["utility"],
                            "unit": meter["unit"],
                            "reading": row["code"],
                            "read_on": row["read_on"],
                            "units": units,
                            "days": days,
                            "daily_units": round(float(daily), 2),
                            "trailing_daily_units": round(float(trailing), 2),
                            "ratio_percent": _round_half_away(daily * 100 / trailing),
                            "estimated": bool(row["estimated"]),
                        }
                    )
            prior_units += units
            prior_days += days
            prior_periods += 1
    return sorted(anomalies, key=lambda a: (str(a["read_on"]), str(a["meter"])))


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    horizon = (on + timedelta(days=DUE_WINDOW_DAYS)).isoformat()
    stale_before = (on - timedelta(days=STALE_READING_DAYS)).isoformat()
    bills = list_bills(store, on=on)
    overdue = [b for b in bills if b["overdue"]]
    due_soon = [
        b
        for b in bills
        if b["status"] in ("issued", "queried")
        and on.isoformat() <= str(b["due_on"]) <= horizon
    ]
    stale_meters = []
    for meter in list_meters(store, status="active"):
        last = meter["last_read_on"] or meter["installed_on"]
        if str(last) < stale_before:
            stale_meters.append(
                {
                    "meter": meter["code"],
                    "station": meter["station"],
                    "utility": meter["utility"],
                    "last_read_on": meter["last_read_on"],
                    "installed_on": meter["installed_on"],
                    "days_since": (on - date.fromisoformat(str(last))).days,
                }
            )
    underperforming = [
        {
            "array": a["code"],
            "station": a["station"],
            "name": a["name"],
            "performance_percent": (
                a["latest"]["performance_percent"] if a["latest"] else None
            ),
            "read_on": a["latest"]["read_on"] if a["latest"] else None,
        }
        for a in list_arrays(store, status="active")
        if a["underperforming"]
    ]
    recent_from = on - timedelta(days=90)
    anomalies = detect_anomalies(store, on=on, from_on=recent_from, to_on=on)
    awaiting_verification = [
        {
            "project": p["code"],
            "station": p["station"],
            "title": p["title"],
            "installed_on": p["installed_on"],
        }
        for p in list_projects(store, status="installed")
        if p["installed_on"]
        and str(p["installed_on"]) <= (on - timedelta(days=90)).isoformat()
    ]
    return {
        "on": on.isoformat(),
        "overdue_bills": overdue,
        "bills_due_soon": due_soon,
        "stale_meters": stale_meters,
        "underperforming_arrays": underperforming,
        "anomalies": anomalies,
        "awaiting_verification": awaiting_verification,
        "count": (
            len(overdue)
            + len(due_soon)
            + len(stale_meters)
            + len(underperforming)
            + len(anomalies)
            + len(awaiting_verification)
        ),
    }


def report(
    store: Store,
    *,
    from_on: date | None = None,
    to_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    on = on or date.today()
    to_on = to_on or on
    from_on = from_on or (to_on - timedelta(days=364))
    if from_on > to_on:
        raise ValidationError("the report period must run forwards")
    consumption = store.all(
        "SELECT s.code AS station, m.utility AS utility, m.unit AS unit,"
        " COALESCE(SUM(r.consumption_units), 0) AS units,"
        " COALESCE(SUM(r.cost_cents), 0) AS cost_cents,"
        " COUNT(*) AS readings FROM energy_readings r"
        " JOIN energy_meters m ON m.id = r.meter_id"
        " JOIN stations s ON s.id = m.station_id"
        " WHERE r.consumption_units IS NOT NULL"
        " AND r.read_on >= ? AND r.read_on <= ?"
        " GROUP BY s.code, m.utility, m.unit"
        " ORDER BY s.code, m.utility",
        (from_on.isoformat(), to_on.isoformat()),
    )
    generation = store.one(
        "SELECT COALESCE(SUM(generated_kwh), 0) AS generated_kwh,"
        " COALESCE(SUM(exported_kwh), 0) AS exported_kwh,"
        " COALESCE(SUM(self_use_kwh), 0) AS self_use_kwh,"
        " COALESCE(SUM(income_cents), 0) AS income_cents"
        " FROM energy_generation WHERE generated_kwh IS NOT NULL"
        " AND read_on >= ? AND read_on <= ?",
        (from_on.isoformat(), to_on.isoformat()),
    )
    projects = list_projects(store)
    by_status: dict[str, int] = {}
    for project in projects:
        by_status[str(project["status"])] = by_status.get(str(project["status"]), 0) + 1
    carbon = carbon_report(store, from_on=from_on, to_on=to_on)
    return {
        "on": on.isoformat(),
        "from_on": from_on.isoformat(),
        "to_on": to_on.isoformat(),
        "meters": len(list_meters(store)),
        "active_meters": len(list_meters(store, status="active")),
        "arrays": len(list_arrays(store)),
        "consumption_by_station_utility": [
            {
                "station": row["station"],
                "utility": row["utility"],
                "unit": row["unit"],
                "units": int(row["units"]),
                "cost_cents": int(row["cost_cents"]),
                "cost": format_money(int(row["cost_cents"])),
                "readings": int(row["readings"]),
            }
            for row in consumption
        ],
        "total_cost_cents": carbon["total_cost_cents"],
        "carbon": carbon,
        "generation": {
            "generated_kwh": int(generation["generated_kwh"]) if generation else 0,
            "exported_kwh": int(generation["exported_kwh"]) if generation else 0,
            "self_use_kwh": int(generation["self_use_kwh"]) if generation else 0,
            "income_cents": int(generation["income_cents"]) if generation else 0,
            "income": format_money(
                int(generation["income_cents"]) if generation else 0
            ),
            "underperforming_arrays": [
                a["code"]
                for a in list_arrays(store, status="active")
                if a["underperforming"]
            ],
        },
        "overdue_bills": list_bills(store, overdue_only=True, on=on),
        "anomalies": detect_anomalies(store, on=on, from_on=from_on, to_on=to_on),
        "projects_by_status": by_status,
        "projects": [
            {
                "code": p["code"],
                "station": p["station"],
                "kind": p["kind"],
                "title": p["title"],
                "status": p["status"],
                "cost_cents": p["cost_cents"],
                "payback_years": p["payback_years"],
                "verified_saving_percent": p["verified_saving_percent"],
                "verified_payback_years": p["verified_payback_years"],
            }
            for p in projects
        ],
    }
