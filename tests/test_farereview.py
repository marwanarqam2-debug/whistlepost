"""Fare reviews: baseline, projection, guardrails and applying."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR
from test_tickets import book, setup_train

from whistlepost import farereview, tickets
from whistlepost.errors import ConflictError, TransitionError, ValidationError
from whistlepost.store import Store

FROM = date(2026, 6, 1)
TO = date(2026, 6, 30)


def paid_baseline(store: Store) -> None:
    setup_train(store)
    first = book(store, party=10, customer="Ann")
    tickets.set_booking_status(store, ACTOR, first["reference"], "paid")
    second = book(store, party=5, customer="Bob")
    tickets.set_booking_status(store, ACTOR, second["reference"], "paid")
    tickets.set_booking_status(store, ACTOR, second["reference"], "checked_in")
    # Reserved and cancelled bookings never enter the baseline.
    book(store, party=4, customer="Cat")
    gone = book(store, party=2, customer="Dan")
    tickets.set_booking_status(store, ACTOR, gone["reference"], "cancelled")


def test_baseline_projection_and_sensitivity(line_store: Store) -> None:
    paid_baseline(line_store)
    review = farereview.create_review(
        line_store,
        ACTOR,
        title="2027 fares",
        baseline_from=FROM,
        baseline_to=TO,
        proposals={"AD-RTN": 1980},
        elasticity_x100=-40,
    )
    assert review["code"] == "FRV0001"
    assert review["status"] == "draft"
    line = review["lines"][0]
    assert line["current_cents"] == 1800
    assert line["change_percent"] == 10.0
    assert line["baseline_bookings"] == 2
    assert line["baseline_passengers"] == 15
    assert line["baseline_revenue_cents"] == 15 * 1800
    # +10% fare at -0.40 elasticity: demand -4%, 15 -> 14 (rounded).
    assert line["projected_passengers"] == 14
    assert line["projected_revenue_cents"] == 14 * 1980
    sensitivity = {s["elasticity"]: s for s in review["sensitivity"]}
    assert sensitivity[0.0]["projected_passengers"] == 15
    assert sensitivity[-1.0]["projected_passengers"] == 14  # 15 * 0.9 = 13.5
    assert review["revenue_delta_cents"] == 14 * 1980 - 15 * 1800


def test_proposal_guardrails(line_store: Store) -> None:
    paid_baseline(line_store)
    with pytest.raises(ValidationError, match="more than 50%"):
        farereview.create_review(
            line_store,
            ACTOR,
            title="Too far",
            baseline_from=FROM,
            baseline_to=TO,
            proposals={"AD-RTN": 3000},
        )
    with pytest.raises(ValidationError, match="must change it"):
        farereview.create_review(
            line_store,
            ACTOR,
            title="No change",
            baseline_from=FROM,
            baseline_to=TO,
            proposals={"AD-RTN": 1800},
        )
    with pytest.raises(ValidationError, match="at least one"):
        farereview.create_review(
            line_store,
            ACTOR,
            title="Empty",
            baseline_from=FROM,
            baseline_to=TO,
            proposals={},
        )
    with pytest.raises(ValidationError, match="elasticity"):
        farereview.create_review(
            line_store,
            ACTOR,
            title="Positive",
            baseline_from=FROM,
            baseline_to=TO,
            proposals={"AD-RTN": 1980},
            elasticity_x100=10,
        )
    tickets.set_fare_status(line_store, ACTOR, "GRP-RTN", "retired")
    with pytest.raises(ConflictError, match="retired"):
        farereview.create_review(
            line_store,
            ACTOR,
            title="Retired fare",
            baseline_from=FROM,
            baseline_to=TO,
            proposals={"GRP-RTN": 1300},
        )


def test_apply_requires_approval_and_fresh_snapshot(
    line_store: Store,
) -> None:
    paid_baseline(line_store)
    review = farereview.create_review(
        line_store,
        ACTOR,
        title="2027 fares",
        baseline_from=FROM,
        baseline_to=TO,
        proposals={"AD-RTN": 1980},
    )
    with pytest.raises(TransitionError, match="cannot go"):
        farereview.set_review_status(line_store, ACTOR, review["code"], "applied")
    farereview.set_review_status(line_store, ACTOR, review["code"], "approved")
    # Somebody reprices by hand: the review is stale and refuses.
    tickets.set_fare_price(line_store, ACTOR, "AD-RTN", 1900)
    with pytest.raises(ConflictError, match="remake the review"):
        farereview.set_review_status(line_store, ACTOR, review["code"], "applied")
    tickets.set_fare_price(line_store, ACTOR, "AD-RTN", 1800)
    applied = farereview.set_review_status(
        line_store, ACTOR, review["code"], "applied", on=date(2026, 7, 1)
    )
    assert applied["status"] == "applied"
    assert applied["applied_on"] == "2026-07-01"
    assert tickets.get_fare(line_store, "AD-RTN")["price_cents"] == 1980
    # Sold tickets keep their snapshot price.
    assert tickets.show_booking(line_store, "WP-000001")["total_cents"] == (10 * 1800)
    assert [
        r["code"] for r in farereview.list_reviews(line_store, status="applied")
    ] == ["FRV0001"]


def test_reject_is_terminal(line_store: Store) -> None:
    paid_baseline(line_store)
    review = farereview.create_review(
        line_store,
        ACTOR,
        title="No",
        baseline_from=FROM,
        baseline_to=TO,
        proposals={"AD-RTN": 1700},
    )
    rejected = farereview.set_review_status(
        line_store, ACTOR, review["code"], "rejected"
    )
    assert rejected["status"] == "rejected"
    with pytest.raises(TransitionError, match="cannot go"):
        farereview.set_review_status(line_store, ACTOR, review["code"], "approved")
