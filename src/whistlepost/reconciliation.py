"""Day-end financial close: every till reconciled to the book.

Money reaches a heritage railway through many doors -- the shop till,
invoice payments, donations in the collecting tin, membership and
pass payments, catering pre-orders, the car park barrier, gift
vouchers redeemed against a booking.  Each door keeps its own book,
and at the end of the day somebody must prove the doors agree with
the cash in the safe and the card terminal's batch total.

A day close does that proof for one date.  ``build`` derives the
expected lines from the live records, grouped by source and payment
method, refunds as negative lines on the day the money went back.
The closer then counts what is actually there, line by line, and
the close can only be signed when every line is counted and every
variance beyond the stated tolerance is explained in writing.
Rebuilding after a late sale keeps the counts already entered.
Exceptions that no count can fix -- a station that took cash but
never cashed up, a car still in the park, catering served unpaid --
are named on the close rather than buried.  A closed day can be
reopened with a reason; the reopening is audited, never silent.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, require_int_range, require_text

STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("counting",),
    "counting": ("closed",),
    "closed": ("counting",),
}
SOURCES = (
    "retail",
    "retail_refunds",
    "invoices",
    "donations",
    "memberships",
    "passes",
    "catering",
    "catering_refunds",
    "parking",
    "vouchers",
)
METHODS = ("cash", "card", "bank", "cheque", "voucher", "other")
MAX_TOLERANCE_CENTS = 100_00


def get_close(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "day_closes",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such day close: {ref!r}")
    return row


def _exceptions(store: Store, on: date) -> list[str]:
    found: list[str] = []
    missing = store.all(
        "SELECT DISTINCT st.code FROM sales s"
        " JOIN stations st ON st.id = s.station_id"
        " WHERE s.sold_on = ? AND s.payment_method = 'cash'"
        " AND s.status = 'completed'"
        " AND NOT EXISTS (SELECT 1 FROM cash_ups c"
        "                 WHERE c.station_id = s.station_id"
        "                   AND c.on_date = s.sold_on)"
        " ORDER BY st.code",
        (on.isoformat(),),
    )
    for row in missing:
        found.append(
            f"station {row['code']} took cash but has no cash-up" " for this day"
        )
    for row in store.all(
        "SELECT c.variance_cents, st.code FROM cash_ups c"
        " JOIN stations st ON st.id = c.station_id"
        " WHERE c.on_date = ? AND c.variance_cents <> 0 ORDER BY st.code",
        (on.isoformat(),),
    ):
        found.append(
            f"cash-up at {row['code']} varied by"
            f" {format_money(int(row['variance_cents']))}"
        )
    parked = store.one(
        "SELECT COUNT(*) AS n FROM parking_stays"
        " WHERE stay_date = ? AND status = 'parked'",
        (on.isoformat(),),
    )
    if parked and int(parked["n"]):
        found.append(
            f"{int(parked['n'])} car(s) still parked at close of day;"
            " their fees are not final"
        )
    unpaid = store.one(
        "SELECT COUNT(*) AS n FROM catering_orders"
        " WHERE placed_on = ? AND status IN ('placed', 'preparing', 'served')"
        " AND paid_cents < total_cents",
        (on.isoformat(),),
    )
    if unpaid and int(unpaid["n"]):
        found.append(
            f"{int(unpaid['n'])} catering order(s) placed today are" " not paid in full"
        )
    return found


def _line_view(row: dict[str, Any]) -> dict[str, Any]:
    counted = row["counted_cents"]
    return {
        "id": row["id"],
        "source": row["source"],
        "method": row["method"],
        "expected_cents": row["expected_cents"],
        "expected": format_money(int(row["expected_cents"])),
        "counted_cents": counted,
        "counted": format_money(int(counted)) if counted is not None else None,
        "variance_cents": (
            int(counted) - int(row["expected_cents"]) if counted is not None else None
        ),
        "note": row["note"],
    }


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    lines = [
        _line_view(r)
        for r in store.all(
            "SELECT * FROM close_lines WHERE day_close_id = ?"
            " ORDER BY source, method",
            (row["id"],),
        )
    ]
    expected = sum(int(line["expected_cents"]) for line in lines)
    counted_lines = [line for line in lines if line["counted_cents"] is not None]
    counted = sum(int(line["counted_cents"]) for line in counted_lines)
    by_method: dict[str, dict[str, int]] = {}
    for line in lines:
        bucket = by_method.setdefault(
            line["method"], {"expected_cents": 0, "counted_cents": 0}
        )
        bucket["expected_cents"] += int(line["expected_cents"])
        if line["counted_cents"] is not None:
            bucket["counted_cents"] += int(line["counted_cents"])
    return {
        "id": row["id"],
        "code": row["code"],
        "close_date": row["close_date"],
        "status": row["status"],
        "tolerance_cents": row["tolerance_cents"],
        "lines": lines,
        "expected_cents": expected,
        "expected": format_money(expected),
        "counted_cents": counted if counted_lines else None,
        "variance_cents": counted - expected if counted_lines else None,
        "uncounted_lines": len(lines) - len(counted_lines),
        "by_method": by_method,
        "exceptions": _exceptions(store, date.fromisoformat(row["close_date"])),
        "opened_by": row["opened_by"],
        "closed_by": row["closed_by"],
        "closed_at": row["closed_at"],
        "note": row["note"],
    }


def open_close(
    store: Store, actor: str, *, on: date, tolerance_cents: int = 500
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(
        tolerance_cents, what="tolerance", low=0, high=MAX_TOLERANCE_CENTS
    )
    with store.write():
        existing = store.one(
            "SELECT code FROM day_closes WHERE close_date = ?",
            (on.isoformat(),),
        )
        if existing is not None:
            raise ConflictError(
                f"{on.isoformat()} already has day close {existing['code']}"
            )
        code = next_code(store, "day_closes", "CLS")
        close_id = store.execute(
            "INSERT INTO day_closes (code, close_date, status,"
            " tolerance_cents, opened_by, created_at)"
            " VALUES (?, ?, 'open', ?, ?, ?)",
            (code, on.isoformat(), tolerance_cents, actor, now_iso()),
        )
        store.audit(
            actor,
            "day_close.open",
            "day_close",
            close_id,
            {"code": code, "close_date": on.isoformat()},
        )
        return _view(store, get_close(store, close_id))


def _expected_lines(store: Store, on: date) -> list[tuple[str, str, int]]:
    """(source, method, expected cents) derived from the live books."""
    day = on.isoformat()
    queries: list[tuple[str, str]] = [
        (
            "retail",
            "SELECT payment_method AS method, SUM(total_cents) AS total"
            " FROM sales WHERE sold_on = ? AND status = 'completed'"
            " GROUP BY payment_method",
        ),
        (
            "retail_refunds",
            "SELECT payment_method AS method, -SUM(total_cents) AS total"
            " FROM sales WHERE refunded_on = ? AND status = 'refunded'"
            " GROUP BY payment_method",
        ),
        (
            "invoices",
            "SELECT method, SUM(amount_cents) AS total"
            " FROM invoice_payments WHERE on_date = ? GROUP BY method",
        ),
        (
            "donations",
            "SELECT 'other' AS method, SUM(amount_cents) AS total"
            " FROM donations WHERE on_date = ?",
        ),
        (
            "memberships",
            "SELECT 'other' AS method, SUM(amount_cents) AS total"
            " FROM member_payments WHERE on_date = ?",
        ),
        (
            "passes",
            "SELECT 'other' AS method, SUM(amount_cents) AS total"
            " FROM pass_payments WHERE on_date = ?",
        ),
        (
            "catering",
            "SELECT payment_method AS method, SUM(paid_cents) AS total"
            " FROM catering_orders WHERE paid_on = ? AND paid_cents > 0"
            " GROUP BY payment_method",
        ),
        (
            "catering_refunds",
            "SELECT payment_method AS method, -SUM(refund_cents) AS total"
            " FROM catering_orders WHERE cancelled_on = ?"
            " AND refund_cents > 0 GROUP BY payment_method",
        ),
        (
            "parking",
            "SELECT 'other' AS method, SUM(fee_cents) AS total"
            " FROM parking_stays WHERE stay_date = ? AND status = 'left'",
        ),
        (
            "vouchers",
            "SELECT 'voucher' AS method, SUM(amount_cents) AS total"
            " FROM voucher_redemptions WHERE redeemed_on = ?",
        ),
    ]
    lines: list[tuple[str, str, int]] = []
    for source, sql in queries:
        for row in store.all(sql, (day,)):
            if row["total"] is None or int(row["total"]) == 0:
                continue
            method = row["method"] if row["method"] in METHODS else "other"
            lines.append((source, method, int(row["total"])))
    return lines


def build(store: Store, actor: str, ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        close = get_close(store, ref)
        if close["status"] == "closed":
            raise ConflictError(
                f"day close {close['code']} is closed; reopen it" " before rebuilding"
            )
        on = date.fromisoformat(close["close_date"])
        expected = _expected_lines(store, on)
        wanted = {(source, method) for source, method, _ in expected}
        for row in store.all(
            "SELECT * FROM close_lines WHERE day_close_id = ?",
            (close["id"],),
        ):
            if (row["source"], row["method"]) not in wanted:
                store.execute("DELETE FROM close_lines WHERE id = ?", (row["id"],))
        for source, method, total in expected:
            store.execute(
                "INSERT INTO close_lines (day_close_id, source, method,"
                " expected_cents, created_at) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(day_close_id, source, method)"
                " DO UPDATE SET expected_cents = excluded.expected_cents",
                (close["id"], source, method, total, now_iso()),
            )
        if close["status"] == "open":
            store.execute(
                "UPDATE day_closes SET status = 'counting' WHERE id = ?",
                (close["id"],),
            )
        store.audit(
            actor,
            "day_close.build",
            "day_close",
            close["id"],
            {"code": close["code"], "lines": len(expected)},
        )
        return _view(store, get_close(store, close["id"]))


def count_line(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    source: str,
    method: str,
    counted_cents: int,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if source not in SOURCES:
        raise ValidationError(f"source must be one of {', '.join(SOURCES)}")
    if method not in METHODS:
        raise ValidationError(f"method must be one of {', '.join(METHODS)}")
    require_int_range(
        counted_cents,
        what="counted amount",
        low=-10_000_000_00,
        high=10_000_000_00,
    )
    with store.write():
        close = get_close(store, ref)
        if close["status"] != "counting":
            raise ConflictError(
                f"day close {close['code']} is {close['status']};"
                " build it before counting"
            )
        line = store.one(
            "SELECT * FROM close_lines WHERE day_close_id = ?"
            " AND source = ? AND method = ?",
            (close["id"], source, method),
        )
        if line is None:
            raise NotFoundError(
                f"no {source}/{method} line on day close {close['code']}"
            )
        store.execute(
            "UPDATE close_lines SET counted_cents = ?, note = ?" " WHERE id = ?",
            (counted_cents, note.strip()[:300], line["id"]),
        )
        store.audit(
            actor,
            "day_close.count",
            "day_close",
            close["id"],
            {"source": source, "method": method, "counted_cents": counted_cents},
        )
        return _view(store, get_close(store, close["id"]))


def close_day(
    store: Store, actor: str, ref: str | int, *, note: str = ""
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        close = get_close(store, ref)
        check_transition("day close", close["status"], "closed", STATUSES)
        view = _view(store, close)
        if not view["lines"]:
            raise ConflictError(
                "nothing was derived for this day; build the close"
                " and check the date"
            )
        if view["uncounted_lines"]:
            raise ConflictError(f"{view['uncounted_lines']} line(s) still uncounted")
        tolerance = int(close["tolerance_cents"])
        unexplained = [
            line
            for line in view["lines"]
            if abs(int(line["variance_cents"])) > tolerance and not line["note"]
        ]
        if unexplained:
            names = ", ".join(
                f"{line['source']}/{line['method']}" for line in unexplained
            )
            raise ConflictError(
                f"variance beyond tolerance on {names};" " explain each line or recount"
            )
        store.execute(
            "UPDATE day_closes SET status = 'closed', closed_by = ?,"
            " closed_at = ?, note = ? WHERE id = ?",
            (actor, now_iso(), note.strip()[:300], close["id"]),
        )
        store.audit(
            actor,
            "day_close.close",
            "day_close",
            close["id"],
            {"code": close["code"], "variance_cents": view["variance_cents"]},
        )
        return _view(store, get_close(store, close["id"]))


def reopen(store: Store, actor: str, ref: str | int, *, note: str) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="reopen reason", max_len=300)
    with store.write():
        close = get_close(store, ref)
        if close["status"] != "closed":
            raise ConflictError(
                f"day close {close['code']} is {close['status']}," " not closed"
            )
        store.execute(
            "UPDATE day_closes SET status = 'counting', closed_by = NULL,"
            " closed_at = NULL, note = ? WHERE id = ?",
            (note, close["id"]),
        )
        store.audit(
            actor,
            "day_close.reopen",
            "day_close",
            close["id"],
            {"code": close["code"], "note": note},
        )
        return _view(store, get_close(store, close["id"]))


def show(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_close(store, ref))


def list_closes(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(sorted(STATUSES))}")
    sql = "SELECT * FROM day_closes"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY close_date DESC, id DESC"
    return [_view(store, row) for row in store.all(sql, params)]


def close_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    closes = store.all(
        "SELECT * FROM day_closes WHERE close_date BETWEEN ? AND ?"
        " ORDER BY close_date",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_source: dict[str, dict[str, int]] = {}
    by_method: dict[str, dict[str, int]] = {}
    total_expected = 0
    total_counted = 0
    closed = 0
    for close in closes:
        if close["status"] == "closed":
            closed += 1
        for line in store.all(
            "SELECT * FROM close_lines WHERE day_close_id = ?",
            (close["id"],),
        ):
            for bucket_map, key in (
                (by_source, line["source"]),
                (by_method, line["method"]),
            ):
                bucket = bucket_map.setdefault(
                    key, {"expected_cents": 0, "counted_cents": 0}
                )
                bucket["expected_cents"] += int(line["expected_cents"])
                if line["counted_cents"] is not None:
                    bucket["counted_cents"] += int(line["counted_cents"])
            total_expected += int(line["expected_cents"])
            if line["counted_cents"] is not None:
                total_counted += int(line["counted_cents"])
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "closes": len(closes),
        "closed": closed,
        "expected_cents": total_expected,
        "expected": format_money(total_expected),
        "counted_cents": total_counted,
        "counted": format_money(total_counted),
        "variance_cents": total_counted - total_expected,
        "by_source": by_source,
        "by_method": by_method,
    }
