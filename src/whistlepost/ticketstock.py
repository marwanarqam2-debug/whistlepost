"""Edmondson ticket stock: serial-numbered blanks, accounted for.

The booking office sells from books of stiff cardboard tickets,
each printed with a serial number.  A book is money before it is
sold: a thousand adult returns at the face value is a thousand
fares waiting to walk away, so the stock itself is controlled
like cash.  This book records each serial range opened at a
station, and every movement out of it -- issued to the window,
spoiled and retained -- as a contiguous run from the next serial,
so a gap in the numbers is impossible to write down without it
showing.

Periodically the remaining stock is counted.  The count is
compared with what the movements say should remain; a variance
opens a discrepancy that must be resolved with a reason before
the book can close, and the resolution never edits the count
that found it.  Serial ranges for the same station and ticket
kind may never overlap, even across closed books, because a
serial number must identify one ticket for all time.  The report
shows remaining stock and its face value by station, books
running low, and discrepancies still unexplained.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .crew import get_person, require_active_person
from .errors import ConflictError, ValidationError
from .line import get_station
from .lookups import child_rows, person_code
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso
from .values import require_choice, require_int_range, require_text

TICKET_KINDS = ("adult", "child", "family", "rover", "platform", "dog")
MOVEMENT_KINDS = ("issue", "spoil")
BOOK_STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("closed", "exhausted"),
    "exhausted": ("closed",),
    "closed": (),
}
DEFAULT_LOW_STOCK = 100


def get_book(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "ticket_stock_books", ref, "ticket stock book")


def get_count(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "ticket_stock_counts", ref, "ticket stock count")


def _remaining(row: dict[str, Any]) -> int:
    return int(row["serial_to"]) - int(row["next_serial"]) + 1


def _book_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    station = get_station(store, int(row["station_id"]))
    movements = child_rows(
        store, "ticket_stock_movements", "book_id", int(row["id"]), "id"
    )
    counts = child_rows(store, "ticket_stock_counts", "book_id", int(row["id"]), "id")
    remaining = max(_remaining(row), 0)
    return {
        "id": row["id"],
        "code": row["code"],
        "station": station["code"],
        "kind": row["kind"],
        "serial_from": row["serial_from"],
        "serial_to": row["serial_to"],
        "next_serial": row["next_serial"] if remaining else None,
        "remaining": remaining,
        "face_cents": row["face_cents"],
        "remaining_face_cents": remaining * int(row["face_cents"]),
        "status": row["status"],
        "opened_on": row["opened_on"],
        "closed_on": row["closed_on"],
        "issued": sum(int(m["quantity"]) for m in movements if m["kind"] == "issue"),
        "spoiled": sum(int(m["quantity"]) for m in movements if m["kind"] == "spoil"),
        "movements": [
            {
                "kind": m["kind"],
                "serial_from": m["serial_from"],
                "serial_to": m["serial_to"],
                "quantity": m["quantity"],
                "on": m["on_date"],
                "by": person_code(store, m["person_id"]),
                "reason": m["reason"],
            }
            for m in movements
        ],
        "counts": [_count_view(store, c) for c in counts],
        "unresolved_discrepancies": [
            str(c["code"]) for c in counts if c["status"] == "discrepancy"
        ],
    }


def _count_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    book = get_book(store, int(row["book_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "book": book["code"],
        "counted_by": person_code(store, row["counted_by_id"]),
        "on": row["on_date"],
        "expected_remaining": row["expected_remaining"],
        "counted_remaining": row["counted_remaining"],
        "variance": int(row["counted_remaining"]) - int(row["expected_remaining"]),
        "status": row["status"],
        "resolution": row["resolution"],
        "resolved_on": row["resolved_on"],
    }


def open_book(
    store: Store,
    actor: str | None,
    *,
    station_ref: str | int,
    kind: str,
    serial_from: int,
    serial_to: int,
    face_cents: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(kind, TICKET_KINDS, "ticket kind")
    require_int_range(serial_from, what="serial from", low=1, high=99_999_999)
    require_int_range(serial_to, what="serial to", low=1, high=99_999_999)
    require_int_range(face_cents, what="face value cents", low=0, high=1_000_000)
    if serial_to < serial_from:
        raise ValidationError(
            "serial range runs backwards:" f" {serial_from} to {serial_to}"
        )
    with store.write():
        station = get_station(store, station_ref)
        if station["status"] == "closed":
            raise ConflictError(
                f"station {station['code']} is closed;"
                " ticket stock belongs at a booking office"
            )
        overlap = store.one(
            "SELECT code, serial_from, serial_to FROM ticket_stock_books"
            " WHERE station_id = ? AND kind = ?"
            " AND serial_from <= ? AND serial_to >= ?",
            (station["id"], kind, serial_to, serial_from),
        )
        if overlap is not None:
            raise ConflictError(
                f"serials {serial_from}-{serial_to} overlap book"
                f" {overlap['code']} ({overlap['serial_from']}-"
                f"{overlap['serial_to']}); a serial number identifies"
                " one ticket for all time"
            )
        code = next_code(store, "ticket_stock_books", "TSB")
        book_id = store.execute(
            "INSERT INTO ticket_stock_books (code, station_id, kind,"
            " serial_from, serial_to, next_serial, face_cents,"
            " opened_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                station["id"],
                kind,
                serial_from,
                serial_to,
                serial_from,
                face_cents,
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "ticketstock.book_open",
            "ticket_stock_book",
            book_id,
            {"code": code, "station": station["code"], "kind": kind},
        )
        return _book_view(store, get_book(store, book_id))


def _move(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    quantity: int,
    person_ref: str | int,
    reason: str,
    on: date | None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(quantity, what="quantity", low=1, high=100_000)
    if kind == "spoil":
        reason = require_text(reason, what="spoil reason", max_len=300)
    elif reason.strip():
        reason = require_text(reason, what="reason", max_len=300)
    with store.write():
        book = get_book(store, ref)
        if book["status"] != "open":
            raise ConflictError(
                f"book {book['code']} is {book['status']};"
                " only an open book moves stock"
            )
        person = get_person(store, person_ref)
        require_active_person(person, "handling ticket stock")
        remaining = _remaining(book)
        if quantity > remaining:
            raise ConflictError(
                f"book {book['code']} holds {remaining} ticket(s);"
                f" cannot {kind} {quantity}"
            )
        first = int(book["next_serial"])
        last = first + quantity - 1
        store.execute(
            "INSERT INTO ticket_stock_movements (book_id, kind,"
            " serial_from, serial_to, quantity, person_id, reason,"
            " on_date, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                book["id"],
                kind,
                first,
                last,
                quantity,
                person["id"],
                reason,
                on.isoformat(),
                now_iso(),
            ),
        )
        exhausted = quantity == remaining
        store.execute(
            "UPDATE ticket_stock_books SET next_serial = ?, status = ?" " WHERE id = ?",
            (
                last + 1,
                "exhausted" if exhausted else "open",
                book["id"],
            ),
        )
        store.audit(
            actor,
            f"ticketstock.{kind}",
            "ticket_stock_book",
            int(book["id"]),
            {
                "code": book["code"],
                "serial_from": first,
                "serial_to": last,
                "quantity": quantity,
            },
        )
        return _book_view(store, get_book(store, int(book["id"])))


def issue(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    quantity: int,
    person_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    """Issue the next ``quantity`` serials to the booking window."""
    return _move(
        store,
        actor,
        ref,
        kind="issue",
        quantity=quantity,
        person_ref=person_ref,
        reason="",
        on=on,
    )


def spoil(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    quantity: int,
    person_ref: str | int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Spoil the next serials; the blanks are retained, reason stated."""
    return _move(
        store,
        actor,
        ref,
        kind="spoil",
        quantity=quantity,
        person_ref=person_ref,
        reason=reason,
        on=on,
    )


def count_stock(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    counted_remaining: int,
    counted_by_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    """Count what is physically there; a variance opens a discrepancy."""
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(counted_remaining, what="counted remaining", low=0, high=100_000)
    with store.write():
        book = get_book(store, ref)
        if book["status"] == "closed":
            raise ConflictError(f"book {book['code']} is closed; its count is history")
        counter = get_person(store, counted_by_ref)
        require_active_person(counter, "counting ticket stock")
        expected = max(_remaining(book), 0)
        status = "agreed" if counted_remaining == expected else "discrepancy"
        code = next_code(store, "ticket_stock_counts", "TSC")
        count_id = store.execute(
            "INSERT INTO ticket_stock_counts (code, book_id,"
            " counted_by_id, on_date, expected_remaining,"
            " counted_remaining, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                book["id"],
                counter["id"],
                on.isoformat(),
                expected,
                counted_remaining,
                status,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            f"ticketstock.count_{status}",
            "ticket_stock_book",
            int(book["id"]),
            {
                "code": book["code"],
                "count": code,
                "expected": expected,
                "counted": counted_remaining,
            },
        )
        return _count_view(store, get_count(store, count_id))


def resolve_count(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    resolution: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    resolution = require_text(resolution, what="resolution", max_len=500)
    with store.write():
        count = get_count(store, ref)
        if count["status"] != "discrepancy":
            raise ConflictError(
                f"count {count['code']} is {count['status']};"
                " only a discrepancy is resolved"
            )
        store.execute(
            "UPDATE ticket_stock_counts SET status = 'resolved',"
            " resolution = ?, resolved_on = ? WHERE id = ?",
            (resolution, on.isoformat(), count["id"]),
        )
        store.audit(
            actor,
            "ticketstock.count_resolve",
            "ticket_stock_count",
            int(count["id"]),
            {"code": count["code"]},
        )
        return _count_view(store, get_count(store, int(count["id"])))


def close_book(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        book = get_book(store, ref)
        check_transition(
            "ticket stock book", str(book["status"]), "closed", BOOK_STATUSES
        )
        unresolved = [
            c
            for c in child_rows(
                store, "ticket_stock_counts", "book_id", int(book["id"]), "id"
            )
            if c["status"] == "discrepancy"
        ]
        if unresolved:
            raise ConflictError(
                f"book {book['code']} has unresolved discrepancy"
                f" {unresolved[0]['code']}; resolve it before closing"
            )
        remaining = max(_remaining(book), 0)
        if remaining and not reason.strip():
            raise ValidationError(
                f"book {book['code']} still holds {remaining}"
                " ticket(s); closing early needs a reason"
            )
        if reason.strip():
            reason = require_text(reason, what="close reason", max_len=300)
        store.execute(
            "UPDATE ticket_stock_books SET status = 'closed',"
            " closed_on = ?, close_reason = ? WHERE id = ?",
            (on.isoformat(), reason, book["id"]),
        )
        store.audit(
            actor,
            "ticketstock.book_close",
            "ticket_stock_book",
            int(book["id"]),
            {"code": book["code"], "remaining": remaining},
        )
        return _book_view(store, get_book(store, int(book["id"])))


def list_books(
    store: Store,
    *,
    station_ref: str | int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in BOOK_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(BOOK_STATUSES)}")
    sql = "SELECT * FROM ticket_stock_books"
    clauses: list[str] = []
    params: list[Any] = []
    if station_ref is not None:
        station = get_station(store, station_ref)
        clauses.append("station_id = ?")
        params.append(station["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY station_id, kind, serial_from"
    return [_book_view(store, row) for row in store.all(sql, tuple(params))]


def show_book(store: Store, ref: str | int) -> dict[str, Any]:
    return _book_view(store, get_book(store, ref))


def ticketstock_report(
    store: Store, *, low_stock: int = DEFAULT_LOW_STOCK
) -> dict[str, Any]:
    """Remaining stock and face value, low books, open discrepancies."""
    require_int_range(low_stock, what="low stock threshold", low=0, high=100_000)
    books = list_books(store)
    live = [b for b in books if b["status"] in ("open", "exhausted")]
    by_station: dict[str, dict[str, int]] = {}
    for book in live:
        entry = by_station.setdefault(
            str(book["station"]), {"remaining": 0, "face_cents": 0}
        )
        entry["remaining"] += int(book["remaining"])
        entry["face_cents"] += int(book["remaining_face_cents"])
    return {
        "books": len(books),
        "live_books": len(live),
        "remaining_tickets": sum(int(b["remaining"]) for b in live),
        "remaining_face_cents": sum(int(b["remaining_face_cents"]) for b in live),
        "issued": sum(int(b["issued"]) for b in books),
        "spoiled": sum(int(b["spoiled"]) for b in books),
        "by_station": by_station,
        "low_stock": [
            {
                "code": b["code"],
                "station": b["station"],
                "kind": b["kind"],
                "remaining": b["remaining"],
            }
            for b in live
            if int(b["remaining"]) <= low_stock
        ],
        "unresolved_discrepancies": [
            {"book": b["code"], "count": code}
            for b in books
            for code in b["unresolved_discrepancies"]
        ],
    }
