"""Ticket stock: serial contiguity, counts and discrepancies."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, ticketstock
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 1)


def world(store: Store) -> None:
    crew.add_person(
        store, ACTOR, code="BOOK", name="Beth Booking", joined_on=date(2020, 1, 1)
    )
    crew.add_person(
        store, ACTOR, code="MGR", name="Mary Manager", joined_on=date(2019, 1, 1)
    )


def book(store: Store, **overrides: object) -> dict:
    args: dict = {
        "station_ref": "ALP",
        "kind": "adult",
        "serial_from": 1001,
        "serial_to": 2000,
        "face_cents": 1250,
        "on": ON,
    }
    args.update(overrides)
    return ticketstock.open_book(store, ACTOR, **args)


def test_movements_are_contiguous_from_the_next_serial(
    line_store: Store,
) -> None:
    world(line_store)
    view = book(line_store)
    assert view["code"] == "TSB0001"
    assert view["remaining"] == 1000
    assert view["remaining_face_cents"] == 1_250_000
    view = ticketstock.issue(
        line_store, ACTOR, "TSB0001", quantity=250, person_ref="BOOK", on=ON
    )
    assert view["next_serial"] == 1251
    view = ticketstock.spoil(
        line_store,
        ACTOR,
        "TSB0001",
        quantity=3,
        person_ref="BOOK",
        reason="date stamp smudged",
        on=ON,
    )
    assert view["next_serial"] == 1254
    assert view["issued"] == 250
    assert view["spoiled"] == 3
    moves = view["movements"]
    assert (moves[0]["serial_from"], moves[0]["serial_to"]) == (1001, 1250)
    assert (moves[1]["serial_from"], moves[1]["serial_to"]) == (1251, 1253)


def test_serial_ranges_never_overlap_for_a_station_and_kind(
    line_store: Store,
) -> None:
    world(line_store)
    book(line_store)
    with pytest.raises(ConflictError, match="one ticket for all time"):
        book(line_store, serial_from=2000, serial_to=3000)
    # A different kind, or a different station, may reuse numbers.
    assert book(line_store, kind="child")["code"] == "TSB0002"
    assert book(line_store, station_ref="BEX")["code"] == "TSB0003"
    # Even a closed book's serials stay taken.
    ticketstock.close_book(
        line_store, ACTOR, "TSB0001", reason="replaced by new stock", on=ON
    )
    with pytest.raises(ConflictError, match="overlap"):
        book(line_store, serial_from=1500, serial_to=1600)


def test_cannot_move_more_than_the_book_holds(line_store: Store) -> None:
    world(line_store)
    book(line_store, serial_to=1010)
    with pytest.raises(ConflictError, match="holds 10"):
        ticketstock.issue(
            line_store, ACTOR, "TSB0001", quantity=11, person_ref="BOOK", on=ON
        )
    view = ticketstock.issue(
        line_store, ACTOR, "TSB0001", quantity=10, person_ref="BOOK", on=ON
    )
    assert view["status"] == "exhausted"
    assert view["remaining"] == 0
    assert view["next_serial"] is None
    with pytest.raises(ConflictError, match="only an open book"):
        ticketstock.issue(
            line_store, ACTOR, "TSB0001", quantity=1, person_ref="BOOK", on=ON
        )


def test_spoil_needs_a_reason(line_store: Store) -> None:
    world(line_store)
    book(line_store)
    with pytest.raises(ValidationError, match="spoil reason"):
        ticketstock.spoil(
            line_store,
            ACTOR,
            "TSB0001",
            quantity=1,
            person_ref="BOOK",
            reason="  ",
            on=ON,
        )


def test_count_variance_opens_a_discrepancy_that_blocks_closing(
    line_store: Store,
) -> None:
    world(line_store)
    book(line_store)
    ticketstock.issue(
        line_store, ACTOR, "TSB0001", quantity=100, person_ref="BOOK", on=ON
    )
    agreed = ticketstock.count_stock(
        line_store,
        ACTOR,
        "TSB0001",
        counted_remaining=900,
        counted_by_ref="MGR",
        on=ON,
    )
    assert agreed["status"] == "agreed"
    assert agreed["variance"] == 0
    short = ticketstock.count_stock(
        line_store,
        ACTOR,
        "TSB0001",
        counted_remaining=895,
        counted_by_ref="MGR",
        on=ON,
    )
    assert short["status"] == "discrepancy"
    assert short["variance"] == -5
    with pytest.raises(ConflictError, match="unresolved discrepancy"):
        ticketstock.close_book(line_store, ACTOR, "TSB0001", reason="season end", on=ON)
    resolved = ticketstock.resolve_count(
        line_store,
        ACTOR,
        short["code"],
        resolution="five blanks found in the date-stamp drawer",
        on=ON,
    )
    assert resolved["status"] == "resolved"
    # The count that found the variance is never edited.
    assert resolved["counted_remaining"] == 895
    closed = ticketstock.close_book(
        line_store, ACTOR, "TSB0001", reason="season end", on=ON
    )
    assert closed["status"] == "closed"


def test_closing_with_stock_needs_a_reason(line_store: Store) -> None:
    world(line_store)
    book(line_store)
    with pytest.raises(ValidationError, match="closing early needs a reason"):
        ticketstock.close_book(line_store, ACTOR, "TSB0001", on=ON)


def test_report_remaining_face_value_and_low_stock(
    line_store: Store,
) -> None:
    world(line_store)
    book(line_store)
    book(line_store, station_ref="BEX", serial_from=1, serial_to=50, face_cents=600)
    ticketstock.issue(
        line_store, ACTOR, "TSB0001", quantity=950, person_ref="BOOK", on=ON
    )
    report = ticketstock.ticketstock_report(line_store, low_stock=100)
    assert report["remaining_tickets"] == 100
    assert report["remaining_face_cents"] == 50 * 1250 + 50 * 600
    assert report["issued"] == 950
    assert report["by_station"]["ALP"] == {"remaining": 50, "face_cents": 62_500}
    assert {b["code"] for b in report["low_stock"]} == {"TSB0001", "TSB0002"}
    assert report["unresolved_discrepancies"] == []
