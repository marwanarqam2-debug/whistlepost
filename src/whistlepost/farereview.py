"""Fare reviews: reprice from evidence, not from a hunch.

Once a season the board asks whether fares should move.  A review
freezes a baseline window from the booking book -- passengers,
bookings and gross per fare, paid and checked-in only, cancelled
and merely reserved excluded -- then prices a proposal against it:
each line snapshots the fare's current price, names a proposed
price, and projects demand with a stated elasticity assumption
(demand change percent = elasticity x price change percent), so
the board sees projected passengers and revenue, and a sensitivity
table at other elasticities, before anybody touches a real fare.

The lifecycle guards the decision.  A draft may be approved or
rejected; only an approved review applies, and applying refuses if
any fare has been repriced or retired since the snapshot -- a
stale review must be remade, not forced through.  Applying writes
through the ordinary fare-price path, so existing bookings keep
their snapshot prices exactly as the ticket book promises.
Guardrails keep proposals sane: no line may move a fare by more
than half in one review, and a free fare cannot be repriced by
percentage games -- it needs a real proposed price.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .errors import ConflictError, ValidationError
from .lookups import child_rows, rows_by_id
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso
from .tickets import get_fare, set_fare_price
from .values import format_money, require_int_range, require_text

STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "rejected"),
    "approved": ("applied", "rejected"),
    "applied": (),
    "rejected": (),
}
# Elasticity is stored in hundredths: -40 means -0.40 (a 10% fare
# rise costs 4% of demand).  Zero is allowed -- the board may want
# the naive projection -- positive is not demand economics.
MIN_ELASTICITY_X100 = -300
MAX_CHANGE_PERCENT = 50
SENSITIVITY_X100 = (0, -20, -50, -100)


def get_review(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "fare_reviews", ref, "fare review")


def _project(
    passengers: int,
    current_cents: int,
    proposed_cents: int,
    elasticity_x100: int,
) -> tuple[int, int]:
    """Projected (passengers, revenue cents) under one elasticity."""
    if current_cents == 0 or passengers == 0:
        projected = passengers
    else:
        change_percent = (proposed_cents - current_cents) * 100.0 / current_cents
        demand_percent = elasticity_x100 / 100.0 * change_percent
        projected = max(0, round(passengers * (1.0 + demand_percent / 100.0)))
    return projected, projected * proposed_cents


def _line_view(
    line: dict[str, Any], fare: dict[str, Any], elasticity_x100: int
) -> dict[str, Any]:
    current = int(line["current_cents"])
    proposed = int(line["proposed_cents"])
    passengers = int(line["baseline_passengers"])
    projected_passengers, projected_revenue = _project(
        passengers, current, proposed, elasticity_x100
    )
    return {
        "fare": fare["code"],
        "fare_name": fare["name"],
        "category": fare["category"],
        "journey": fare["journey"],
        "current_cents": current,
        "proposed_cents": proposed,
        "change_percent": (
            round((proposed - current) * 100.0 / current, 1) if current else None
        ),
        "baseline_bookings": line["baseline_bookings"],
        "baseline_passengers": passengers,
        "baseline_revenue_cents": line["baseline_revenue_cents"],
        "projected_passengers": projected_passengers,
        "projected_revenue_cents": projected_revenue,
        "revenue_delta_cents": projected_revenue - int(line["baseline_revenue_cents"]),
    }


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    lines = child_rows(store, "fare_review_lines", "review_id", int(row["id"]), "id")
    fares = rows_by_id(store, "fares", [int(line["fare_id"]) for line in lines])
    elasticity = int(row["elasticity_x100"])
    line_views = [
        _line_view(line, fares[int(line["fare_id"])], elasticity) for line in lines
    ]
    baseline_revenue = sum(int(v["baseline_revenue_cents"]) for v in line_views)
    projected_revenue = sum(int(v["projected_revenue_cents"]) for v in line_views)
    sensitivity = []
    for scenario in SENSITIVITY_X100:
        revenue = 0
        passengers = 0
        for line in lines:
            projected_pax, projected_rev = _project(
                int(line["baseline_passengers"]),
                int(line["current_cents"]),
                int(line["proposed_cents"]),
                scenario,
            )
            passengers += projected_pax
            revenue += projected_rev
        sensitivity.append(
            {
                "elasticity": scenario / 100.0,
                "projected_passengers": passengers,
                "projected_revenue_cents": revenue,
                "revenue_delta_cents": revenue - baseline_revenue,
            }
        )
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "status": row["status"],
        "baseline_from": row["baseline_from"],
        "baseline_to": row["baseline_to"],
        "elasticity": elasticity / 100.0,
        "notes": row["notes"],
        "applied_on": row["applied_on"],
        "lines": line_views,
        "baseline_passengers": sum(int(v["baseline_passengers"]) for v in line_views),
        "projected_passengers": sum(int(v["projected_passengers"]) for v in line_views),
        "baseline_revenue_cents": baseline_revenue,
        "baseline_revenue": format_money(baseline_revenue),
        "projected_revenue_cents": projected_revenue,
        "projected_revenue": format_money(projected_revenue),
        "revenue_delta_cents": projected_revenue - baseline_revenue,
        "sensitivity": sensitivity,
    }


def _baseline(
    store: Store, from_date: date, to_date: date
) -> dict[int, dict[str, int]]:
    rows = store.all(
        "SELECT b.fare_id AS fare_id, COUNT(*) AS bookings,"
        " SUM(b.party_size) AS passengers, SUM(b.total_cents) AS revenue"
        " FROM bookings b JOIN services s ON s.id = b.service_id"
        " WHERE b.status IN ('paid', 'checked_in')"
        " AND s.service_date BETWEEN ? AND ? GROUP BY b.fare_id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    return {
        int(row["fare_id"]): {
            "bookings": int(row["bookings"]),
            "passengers": int(row["passengers"] or 0),
            "revenue_cents": int(row["revenue"] or 0),
        }
        for row in rows
    }


def create_review(
    store: Store,
    actor: str | None,
    *,
    title: str,
    baseline_from: date,
    baseline_to: date,
    proposals: dict[str, int],
    elasticity_x100: int = -40,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a review: baseline frozen, proposals priced against it.

    ``proposals`` maps fare code to proposed price in cents.  A fare
    with no baseline sales may still be proposed -- its projection
    is honestly zero -- but it must be active and actually change.
    """
    actor = require_actor(actor)
    title = require_text(title, what="review title", max_len=160)
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    if baseline_to < baseline_from:
        raise ValidationError("baseline end is before its start")
    require_int_range(
        elasticity_x100,
        what="elasticity",
        low=MIN_ELASTICITY_X100,
        high=0,
    )
    if not proposals:
        raise ValidationError("a fare review must propose at least one price")
    with store.write():
        baseline = _baseline(store, baseline_from, baseline_to)
        prepared: list[tuple[dict[str, Any], int]] = []
        seen: set[int] = set()
        for code in sorted(proposals):
            fare = get_fare(store, code)
            if int(fare["id"]) in seen:
                raise ValidationError(f"fare {fare['code']} proposed twice")
            seen.add(int(fare["id"]))
            proposed = require_int_range(
                proposals[code],
                what=f"proposed price for {fare['code']}",
                low=0,
                high=10_000_000,
            )
            if fare["status"] != "active":
                raise ConflictError(
                    f"fare {fare['code']} is {fare['status']};"
                    " reviews reprice active fares"
                )
            current = int(fare["price_cents"])
            if proposed == current:
                raise ValidationError(
                    f"fare {fare['code']} is already"
                    f" {format_money(current)}; a proposal must change it"
                )
            if current > 0 and abs(proposed - current) * 100 > (
                current * MAX_CHANGE_PERCENT
            ):
                raise ValidationError(
                    f"fare {fare['code']} would move from"
                    f" {format_money(current)} to {format_money(proposed)},"
                    f" more than {MAX_CHANGE_PERCENT}% in one review"
                )
            prepared.append((fare, proposed))
        code = next_code(store, "fare_reviews", "FRV")
        review_id = store.execute(
            "INSERT INTO fare_reviews (code, title, baseline_from,"
            " baseline_to, elasticity_x100, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                title,
                baseline_from.isoformat(),
                baseline_to.isoformat(),
                elasticity_x100,
                notes,
                now_iso(),
            ),
        )
        for fare, proposed in prepared:
            stats = baseline.get(
                int(fare["id"]),
                {"bookings": 0, "passengers": 0, "revenue_cents": 0},
            )
            store.execute(
                "INSERT INTO fare_review_lines (review_id, fare_id,"
                " current_cents, proposed_cents, baseline_bookings,"
                " baseline_passengers, baseline_revenue_cents)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    review_id,
                    fare["id"],
                    fare["price_cents"],
                    proposed,
                    stats["bookings"],
                    stats["passengers"],
                    stats["revenue_cents"],
                ),
            )
        store.audit(
            actor,
            "farereview.create",
            "fare_review",
            review_id,
            {"code": code, "lines": len(prepared)},
        )
        return _view(store, get_review(store, review_id))


def set_review_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Approve, reject, or apply an approved review to the fare book."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_review(store, ref)
        check_transition("fare review", str(row["status"]), status, STATUSES)
        if status == "applied":
            lines = child_rows(
                store, "fare_review_lines", "review_id", int(row["id"]), "id"
            )
            fares = rows_by_id(store, "fares", [int(line["fare_id"]) for line in lines])
            for line in lines:
                fare = fares[int(line["fare_id"])]
                if fare["status"] != "active":
                    raise ConflictError(
                        f"fare {fare['code']} has been retired since"
                        f" review {row['code']} was drafted; remake it"
                    )
                if int(fare["price_cents"]) != int(line["current_cents"]):
                    raise ConflictError(
                        f"fare {fare['code']} now costs"
                        f" {format_money(int(fare['price_cents']))}, not"
                        f" the {format_money(int(line['current_cents']))}"
                        f" review {row['code']} was priced against;"
                        " remake the review"
                    )
            for line in lines:
                set_fare_price(
                    store,
                    actor,
                    int(line["fare_id"]),
                    int(line["proposed_cents"]),
                )
            store.execute(
                "UPDATE fare_reviews SET status = 'applied',"
                " applied_on = ? WHERE id = ?",
                (on.isoformat(), row["id"]),
            )
        else:
            store.execute(
                "UPDATE fare_reviews SET status = ? WHERE id = ?",
                (status, row["id"]),
            )
        store.audit(
            actor,
            f"farereview.{status}",
            "fare_review",
            int(row["id"]),
            {"code": row["code"], "from": row["status"]},
        )
        return _view(store, get_review(store, int(row["id"])))


def list_reviews(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    sql = "SELECT * FROM fare_reviews"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY baseline_from, id"
    return [_view(store, row) for row in store.all(sql, params)]


def show_review(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_review(store, ref))
