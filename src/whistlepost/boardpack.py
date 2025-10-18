"""Board pack: one period, every department, comparable numbers.

A heritage railway board meets monthly and argues from anecdotes
unless somebody puts the same numbers in front of it every time.
This module is that somebody.  It owns no tables of its own: it
reads the books the other domains already keep -- services and
their actuals, bookings, retail sales, membership payments and
donations, charters, invoices and their payments, incidents,
defects and workshop jobs, duty shifts and signups, and the
locomotive fleet -- and folds one calendar period into a single
pack the board can read in five minutes.

Every figure is derived at read time from the source rows, so the
pack can never disagree with the underlying books, and re-running
it for a past period after a late correction shows the corrected
truth rather than a frozen snapshot nobody can reconcile.  Money
stays integer cents with a formatted twin, rates are percentages
rounded to one decimal, and a rate with a zero denominator is
``None`` -- never a fabricated zero that looks like failure.

The pack always carries the previous period of the same length
alongside, with the delta for each headline figure, because a
board number without its predecessor is an opinion.  Sections
whose source tables are empty still appear, with honest zeroes,
so a missing department is visible rather than silently absent.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, cast

from .errors import ValidationError
from .store import Store
from .values import format_money

MAX_PERIOD_DAYS = 366


def _check_period(from_date: date, to_date: date) -> int:
    """Validate the reporting window; return its length in days."""
    if to_date < from_date:
        raise ValidationError(
            f"period ends {to_date.isoformat()} before it starts "
            f"{from_date.isoformat()}"
        )
    days = (to_date - from_date).days + 1
    if days > MAX_PERIOD_DAYS:
        raise ValidationError(
            f"board pack period is {days} days; the longest pack is "
            f"{MAX_PERIOD_DAYS} days -- ask for a year at a time"
        )
    return days


def _rate(numerator: int, denominator: int) -> float | None:
    """Percentage to one decimal, or ``None`` when undefined."""
    if denominator == 0:
        return None
    return round(100.0 * numerator / denominator, 1)


def _money(cents: int) -> dict[str, Any]:
    return {"cents": cents, "formatted": format_money(cents)}


def _scalar(store: Store, sql: str, params: tuple[Any, ...]) -> int:
    row = store.one(sql, params)
    if row is None:
        return 0
    value = next(iter(row.values()))
    return int(value) if value is not None else 0


def _grouped(store: Store, sql: str, params: tuple[Any, ...]) -> dict[str, int]:
    """``SELECT key, COUNT(*)`` folded into a plain dict."""
    return {str(row["k"]): int(row["n"]) for row in store.all(sql, params)}


def _operations(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    """Planned services, what actually ran, and how late it was."""
    window = (from_date.isoformat(), to_date.isoformat())
    planned = _scalar(
        store,
        "SELECT COUNT(*) FROM services WHERE service_date BETWEEN ? AND ?",
        window,
    )
    outcomes = _grouped(
        store,
        "SELECT a.outcome AS k, COUNT(*) AS n FROM service_actuals a"
        " JOIN services s ON s.id = a.service_id"
        " WHERE s.service_date BETWEEN ? AND ? GROUP BY a.outcome",
        window,
    )
    ran = outcomes.get("ran", 0)
    part = outcomes.get("part_cancelled", 0)
    cancelled = outcomes.get("cancelled", 0)
    recorded = ran + part + cancelled
    # Punctuality is judged on arrival: a heritage train that
    # leaves late but arrives on time has kept its promise.
    late = _scalar(
        store,
        "SELECT COUNT(*) FROM service_actuals a"
        " JOIN services s ON s.id = a.service_id"
        " WHERE s.service_date BETWEEN ? AND ? AND a.outcome = 'ran'"
        " AND a.actual_arrive_min IS NOT NULL"
        " AND a.actual_arrive_min > s.arrive_min + 5",
        window,
    )
    delay_minutes = _scalar(
        store,
        "SELECT COALESCE(SUM(d.minutes), 0) FROM delay_events d"
        " JOIN service_actuals a ON a.id = d.actual_id"
        " JOIN services s ON s.id = a.service_id"
        " WHERE s.service_date BETWEEN ? AND ?",
        window,
    )
    delay_by_cause = {
        str(row["k"]): int(row["n"])
        for row in store.all(
            "SELECT d.cause_code AS k, SUM(d.minutes) AS n"
            " FROM delay_events d"
            " JOIN service_actuals a ON a.id = d.actual_id"
            " JOIN services s ON s.id = a.service_id"
            " WHERE s.service_date BETWEEN ? AND ?"
            " GROUP BY d.cause_code ORDER BY n DESC, k",
            window,
        )
    }
    return {
        "services_planned": planned,
        "services_recorded": recorded,
        "services_ran": ran,
        "services_part_cancelled": part,
        "services_cancelled": cancelled,
        "services_unrecorded": planned - recorded,
        "completion_rate_percent": _rate(ran + part, recorded),
        "cancellation_rate_percent": _rate(cancelled, recorded),
        "arrivals_over_5_min_late": late,
        "punctuality_rate_percent": _rate(ran - late, ran),
        "delay_minutes": delay_minutes,
        "delay_minutes_by_cause": delay_by_cause,
    }


def _passengers(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    """Bookings for services in the window, net of refunds."""
    window = (from_date.isoformat(), to_date.isoformat())
    row = store.one(
        "SELECT COUNT(*) AS bookings,"
        " COALESCE(SUM(b.party_size), 0) AS passengers,"
        " COALESCE(SUM(b.total_cents), 0) AS gross,"
        " COALESCE(SUM(b.refund_cents), 0) AS refunds"
        " FROM bookings b JOIN services s ON s.id = b.service_id"
        " WHERE s.service_date BETWEEN ? AND ?"
        " AND b.status != 'cancelled'",
        window,
    )
    row = cast(dict[str, Any], row)
    gross = int(row["gross"])
    refunds = int(row["refunds"])
    passengers = int(row["passengers"])
    return {
        "bookings": int(row["bookings"]),
        "passengers": passengers,
        "gross": _money(gross),
        "refunds": _money(refunds),
        "net": _money(gross - refunds),
        "net_cents": gross - refunds,
        "yield_per_passenger": _money(
            (gross - refunds) // passengers if passengers else 0
        ),
    }


def _retail(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    window = (from_date.isoformat(), to_date.isoformat())
    row = store.one(
        "SELECT COUNT(*) AS sales,"
        " COALESCE(SUM(total_cents), 0) AS total,"
        " COALESCE(SUM(discount_cents), 0) AS discounts"
        " FROM sales WHERE sold_on BETWEEN ? AND ?"
        " AND status != 'refunded'",
        window,
    )
    row = cast(dict[str, Any], row)
    refunded = _scalar(
        store,
        "SELECT COUNT(*) FROM sales WHERE sold_on BETWEEN ? AND ?"
        " AND status = 'refunded'",
        window,
    )
    total = int(row["total"])
    sales = int(row["sales"])
    return {
        "sales": sales,
        "refunded_sales": refunded,
        "total": _money(total),
        "total_cents": total,
        "discounts": _money(int(row["discounts"])),
        "average_sale": _money(total // sales if sales else 0),
    }


def _membership(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    window = (from_date.isoformat(), to_date.isoformat())
    payments = _scalar(
        store,
        "SELECT COALESCE(SUM(amount_cents), 0) FROM member_payments"
        " WHERE on_date BETWEEN ? AND ?",
        window,
    )
    joined = _scalar(
        store,
        "SELECT COUNT(*) FROM members WHERE joined_on BETWEEN ? AND ?",
        window,
    )
    expired = _scalar(
        store,
        "SELECT COUNT(*) FROM members WHERE expires_on BETWEEN ? AND ?"
        " AND status != 'active'",
        window,
    )
    active = _scalar(store, "SELECT COUNT(*) FROM members WHERE status = 'active'", ())
    donation_row = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS total,"
        " COALESCE(SUM(CASE WHEN gift_aid THEN amount_cents ELSE 0 END), 0)"
        " AS gift_aided FROM donations WHERE on_date BETWEEN ? AND ?",
        window,
    )
    donation_row = cast(dict[str, Any], donation_row)
    donations = int(donation_row["total"])
    return {
        "payments": _money(payments),
        "payments_cents": payments,
        "members_joined": joined,
        "members_lapsed": expired,
        "members_active_now": active,
        "net_member_change": joined - expired,
        "donations": int(donation_row["n"]),
        "donation_total": _money(donations),
        "donation_total_cents": donations,
        "gift_aided_donations": _money(int(donation_row["gift_aided"])),
    }


def _charters(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    window = (from_date.isoformat(), to_date.isoformat())
    by_status = _grouped(
        store,
        "SELECT status AS k, COUNT(*) AS n FROM charters"
        " WHERE hire_date BETWEEN ? AND ? GROUP BY status",
        window,
    )
    row = store.one(
        "SELECT COALESCE(SUM(CASE WHEN status != 'cancelled'"
        " THEN price_cents ELSE 0 END), 0) AS price,"
        " COALESCE(SUM(cancellation_fee_cents), 0) AS fees,"
        " COALESCE(SUM(refund_due_cents), 0) AS refunds_due,"
        " COALESCE(SUM(CASE WHEN status != 'cancelled'"
        " THEN party_size ELSE 0 END), 0) AS guests"
        " FROM charters WHERE hire_date BETWEEN ? AND ?",
        window,
    )
    row = cast(dict[str, Any], row)
    price = int(row["price"])
    return {
        "by_status": by_status,
        "guests": int(row["guests"]),
        "hire_value": _money(price),
        "hire_value_cents": price,
        "cancellation_fees": _money(int(row["fees"])),
        "refunds_due": _money(int(row["refunds_due"])),
    }


def _invoicing(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    """Invoices issued in the window and cash actually received."""
    window = (from_date.isoformat(), to_date.isoformat())
    issued = _scalar(
        store,
        "SELECT COUNT(*) FROM invoices WHERE issued_on BETWEEN ? AND ?"
        " AND status != 'void'",
        window,
    )
    received = _scalar(
        store,
        "SELECT COALESCE(SUM(amount_cents), 0) FROM invoice_payments"
        " WHERE on_date BETWEEN ? AND ?",
        window,
    )
    overdue = _scalar(
        store,
        "SELECT COUNT(*) FROM invoices WHERE due_on < ?"
        " AND status NOT IN ('void', 'paid')",
        (to_date.isoformat(),),
    )
    by_status = _grouped(
        store,
        "SELECT status AS k, COUNT(*) AS n FROM invoices"
        " WHERE issued_on BETWEEN ? AND ? GROUP BY status",
        window,
    )
    return {
        "issued": issued,
        "by_status": by_status,
        "cash_received": _money(received),
        "cash_received_cents": received,
        "overdue_at_period_end": overdue,
    }


def _safety(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    window = (from_date.isoformat(), to_date.isoformat())
    by_severity = _grouped(
        store,
        "SELECT severity AS k, COUNT(*) AS n FROM incidents"
        " WHERE occurred_on BETWEEN ? AND ? GROUP BY severity",
        window,
    )
    by_status = _grouped(
        store,
        "SELECT status AS k, COUNT(*) AS n FROM incidents"
        " WHERE occurred_on BETWEEN ? AND ? GROUP BY status",
        window,
    )
    unnotified = _scalar(
        store,
        "SELECT COUNT(*) FROM incidents WHERE notifiable"
        " AND notified_on IS NULL AND occurred_on <= ?",
        (to_date.isoformat(),),
    )
    open_now = _scalar(
        store,
        "SELECT COUNT(*) FROM incidents WHERE status != 'closed'",
        (),
    )
    return {
        "incidents": sum(by_severity.values()),
        "by_severity": by_severity,
        "by_status": by_status,
        "serious": by_severity.get("serious", 0),
        "notifiable_unnotified": unnotified,
        "open_now": open_now,
    }


def _maintenance(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    window = (from_date.isoformat(), to_date.isoformat())
    opened = _scalar(
        store,
        "SELECT COUNT(*) FROM defects WHERE reported_on BETWEEN ? AND ?",
        window,
    )
    closed = _scalar(
        store,
        "SELECT COUNT(*) FROM defects WHERE resolved_on BETWEEN ? AND ?",
        window,
    )
    open_by_severity = _grouped(
        store,
        "SELECT severity AS k, COUNT(*) AS n FROM defects"
        " WHERE status != 'resolved' GROUP BY severity",
        (),
    )
    jobs = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cost"
        " FROM workshop_jobs WHERE completed_on BETWEEN ? AND ?",
        window,
    )
    jobs = cast(dict[str, Any], jobs)
    cost = int(jobs["cost"])
    return {
        "defects_opened": opened,
        "defects_closed": closed,
        "defect_backlog_change": opened - closed,
        "open_defects_by_severity": open_by_severity,
        "open_defects_now": sum(open_by_severity.values()),
        "workshop_jobs_completed": int(jobs["n"]),
        "workshop_cost": _money(cost),
        "workshop_cost_cents": cost,
    }


def _people(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    """Duty shifts in the window and how well volunteers filled them."""
    window = (from_date.isoformat(), to_date.isoformat())
    row = store.one(
        "SELECT COUNT(*) AS shifts,"
        " COALESCE(SUM(needed_count), 0) AS needed"
        " FROM duty_shifts WHERE shift_date BETWEEN ? AND ?"
        " AND status != 'cancelled'",
        window,
    )
    row = cast(dict[str, Any], row)
    filled = _scalar(
        store,
        "SELECT COUNT(*) FROM shift_signups g"
        " JOIN duty_shifts d ON d.id = g.shift_id"
        " WHERE d.shift_date BETWEEN ? AND ?"
        " AND d.status != 'cancelled'"
        " AND g.status NOT IN ('cancelled', 'withdrawn')",
        window,
    )
    needed = int(row["needed"])
    volunteers = _scalar(
        store,
        "SELECT COUNT(DISTINCT g.person_id) FROM shift_signups g"
        " JOIN duty_shifts d ON d.id = g.shift_id"
        " WHERE d.shift_date BETWEEN ? AND ?"
        " AND g.status NOT IN ('cancelled', 'withdrawn')",
        window,
    )
    return {
        "shifts": int(row["shifts"]),
        "places_needed": needed,
        "places_filled": filled,
        "places_unfilled": max(needed - filled, 0),
        "fill_rate_percent": _rate(min(filled, needed), needed),
        "distinct_volunteers": volunteers,
    }


def _fleet(store: Store, to_date: date) -> dict[str, Any]:
    """Fleet state at period end, with certificates about to bite."""
    by_status = _grouped(
        store,
        "SELECT status AS k, COUNT(*) AS n FROM locomotives GROUP BY status",
        (),
    )
    horizon = (to_date + timedelta(days=90)).isoformat()
    boiler_soon = _scalar(
        store,
        "SELECT COUNT(*) FROM locomotives"
        " WHERE boiler_cert_expires IS NOT NULL"
        " AND boiler_cert_expires BETWEEN ? AND ?",
        (to_date.isoformat(), horizon),
    )
    exam_soon = _scalar(
        store,
        "SELECT COUNT(*) FROM locomotives WHERE exam_due IS NOT NULL"
        " AND exam_due BETWEEN ? AND ?",
        (to_date.isoformat(), horizon),
    )
    return {
        "locomotives_by_status": by_status,
        "locomotives_total": sum(by_status.values()),
        "boiler_certificates_expiring_90d": boiler_soon,
        "exams_due_90d": exam_soon,
    }


def _sections(store: Store, from_date: date, to_date: date) -> dict[str, Any]:
    return {
        "operations": _operations(store, from_date, to_date),
        "passengers": _passengers(store, from_date, to_date),
        "retail": _retail(store, from_date, to_date),
        "membership": _membership(store, from_date, to_date),
        "charters": _charters(store, from_date, to_date),
        "invoicing": _invoicing(store, from_date, to_date),
        "safety": _safety(store, from_date, to_date),
        "maintenance": _maintenance(store, from_date, to_date),
        "people": _people(store, from_date, to_date),
        "fleet": _fleet(store, to_date),
    }


def _headline(sections: dict[str, Any]) -> dict[str, int]:
    """The six numbers the board reads first, all in plain units."""
    income = (
        sections["passengers"]["net_cents"]
        + sections["retail"]["total_cents"]
        + sections["membership"]["payments_cents"]
        + sections["membership"]["donation_total_cents"]
        + sections["charters"]["hire_value_cents"]
    )
    return {
        "income_cents": income,
        "passengers": sections["passengers"]["passengers"],
        "services_ran": sections["operations"]["services_ran"],
        "services_cancelled": sections["operations"]["services_cancelled"],
        "incidents": sections["safety"]["incidents"],
        "defect_backlog_change": sections["maintenance"]["defect_backlog_change"],
    }


def board_pack(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    """The pack for one period, with the previous period alongside."""
    days = _check_period(from_date, to_date)
    previous_to = from_date - timedelta(days=1)
    previous_from = previous_to - timedelta(days=days - 1)
    current = _sections(store, from_date, to_date)
    previous = _sections(store, previous_from, previous_to)
    headline = _headline(current)
    previous_headline = _headline(previous)
    deltas = {key: headline[key] - previous_headline[key] for key in headline}
    attention: list[str] = []
    if current["safety"]["notifiable_unnotified"]:
        attention.append(
            f"{current['safety']['notifiable_unnotified']} notifiable"
            " incident(s) still unnotified"
        )
    if current["invoicing"]["overdue_at_period_end"]:
        attention.append(
            f"{current['invoicing']['overdue_at_period_end']} invoice(s)"
            " overdue at period end"
        )
    if current["operations"]["services_unrecorded"]:
        attention.append(
            f"{current['operations']['services_unrecorded']} planned"
            " service(s) have no recorded outcome"
        )
    if current["fleet"]["boiler_certificates_expiring_90d"]:
        attention.append(
            f"{current['fleet']['boiler_certificates_expiring_90d']}"
            " boiler certificate(s) expire within 90 days"
        )
    if current["people"]["places_unfilled"]:
        attention.append(
            f"{current['people']['places_unfilled']} duty place(s)" " went unfilled"
        )
    return {
        "period": {
            "from": from_date.isoformat(),
            "to": to_date.isoformat(),
            "days": days,
        },
        "previous_period": {
            "from": previous_from.isoformat(),
            "to": previous_to.isoformat(),
            "days": days,
        },
        "headline": headline,
        "headline_income": _money(headline["income_cents"]),
        "previous_headline": previous_headline,
        "headline_deltas": deltas,
        "attention": attention,
        "sections": current,
        "previous_sections": previous,
    }
