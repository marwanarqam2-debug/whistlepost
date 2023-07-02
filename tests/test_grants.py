from datetime import date, timedelta

import pytest
from conftest import ACTOR

from whistlepost import grants
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def active_grant(store: Store, awarded: int = 100_000, match: int = 50) -> dict:
    grants.create_grant(
        store,
        ACTOR,
        funder="Heritage Fund",
        title="Boiler appeal match",
        purpose="locomotive",
        awarded_cents=awarded,
        match_percent=match,
        starts_on=date(2026, 1, 1),
        ends_on=date(2026, 12, 31),
    )
    return grants.accept_grant(store, ACTOR, "GRT0001")


def spend(store: Store, amount: int, on: date = ON) -> dict:
    return grants.add_cost(
        store,
        ACTOR,
        "GRT0001",
        spent_on=on,
        category="contractors",
        description="Boiler work",
        amount_cents=amount,
        invoice_ref="INV-1",
    )


def test_create_validation_and_match_arithmetic(line_store: Store) -> None:
    with pytest.raises(ValidationError, match="purpose"):
        grants.create_grant(
            line_store,
            ACTOR,
            funder="F",
            title="T",
            purpose="yachts",
            awarded_cents=100,
            match_percent=50,
            starts_on=ON,
            ends_on=ON + timedelta(days=1),
        )
    with pytest.raises(ValidationError, match="window"):
        grants.create_grant(
            line_store,
            ACTOR,
            funder="F",
            title="T",
            purpose="track",
            awarded_cents=100,
            match_percent=50,
            starts_on=ON,
            ends_on=ON,
        )
    view = active_grant(line_store)
    assert view["code"] == "GRT0001"
    assert view["status"] == "active"
    # At 50% match, drawing $1,000 needs $2,000 of eligible spend.
    assert view["spend_to_draw_all_cents"] == 200_000
    assert view["spend_shortfall_cents"] == 200_000
    assert view["remaining_award_cents"] == 100_000


def test_costs_must_fall_in_window_on_active_grant(
    line_store: Store,
) -> None:
    grants.create_grant(
        line_store,
        ACTOR,
        funder="F",
        title="T",
        purpose="station",
        awarded_cents=10_000,
        match_percent=100,
        starts_on=date(2026, 1, 1),
        ends_on=date(2026, 12, 31),
    )
    with pytest.raises(ConflictError, match="offered"):
        spend(line_store, 500)
    grants.accept_grant(line_store, ACTOR, "GRT0001")
    with pytest.raises(ValidationError, match="outside the grant window"):
        spend(line_store, 500, on=date(2027, 1, 5))
    view = spend(line_store, 500)
    assert view["eligible_spend_cents"] == 500
    assert view["unclaimed_spend_cents"] == 500


def test_claim_cycle_caps_at_remaining_award(line_store: Store) -> None:
    active_grant(line_store, awarded=30_000, match=50)
    spend(line_store, 50_000)
    spend(line_store, 40_000, on=ON + timedelta(days=20))
    view = grants.build_claim(
        line_store,
        ACTOR,
        "GRT0001",
        period_from=date(2026, 6, 1),
        period_to=date(2026, 6, 30),
    )
    claim = view["claims"][0]
    assert claim["eligible_cents"] == 90_000
    # 50% of 90,000 is 45,000 but only 30,000 of award remains.
    assert claim["claimed_cents"] == 30_000
    assert view["unclaimed_spend_cents"] == 0
    with pytest.raises(ConflictError, match="overlaps"):
        grants.build_claim(
            line_store,
            ACTOR,
            "GRT0001",
            period_from=date(2026, 6, 15),
            period_to=date(2026, 7, 15),
        )
    grants.submit_claim(
        line_store, ACTOR, "GRT0001", claim["id"], on=ON, reference="HF-9"
    )
    with pytest.raises(ValidationError, match="more than was claimed"):
        grants.pay_claim(
            line_store,
            ACTOR,
            "GRT0001",
            claim["id"],
            paid_cents=30_001,
            on=ON,
        )
    view = grants.pay_claim(line_store, ACTOR, "GRT0001", claim["id"], on=ON)
    assert view["paid_cents"] == 30_000
    assert view["remaining_award_cents"] == 0
    spend(line_store, 10_000, on=date(2026, 8, 1))
    with pytest.raises(ConflictError, match="fully claimed"):
        grants.build_claim(
            line_store,
            ACTOR,
            "GRT0001",
            period_from=date(2026, 8, 1),
            period_to=date(2026, 8, 31),
        )


def test_rejected_claim_releases_costs(line_store: Store) -> None:
    active_grant(line_store)
    spend(line_store, 20_000)
    view = grants.build_claim(
        line_store,
        ACTOR,
        "GRT0001",
        period_from=date(2026, 6, 1),
        period_to=date(2026, 6, 30),
    )
    claim_id = view["claim_id"]
    grants.submit_claim(line_store, ACTOR, "GRT0001", claim_id, on=ON)
    view = grants.reject_claim(
        line_store, ACTOR, "GRT0001", claim_id, note="Missing invoice"
    )
    assert view["unclaimed_spend_cents"] == 20_000
    assert view["claimed_cents"] == 0
    # The same costs can be claimed again over the same period.
    view = grants.build_claim(
        line_store,
        ACTOR,
        "GRT0001",
        period_from=date(2026, 6, 1),
        period_to=date(2026, 6, 30),
    )
    assert view["claims"][-1]["claimed_cents"] == 10_000


def test_complete_and_withdraw_guards(line_store: Store) -> None:
    active_grant(line_store)
    spend(line_store, 20_000)
    view = grants.build_claim(
        line_store,
        ACTOR,
        "GRT0001",
        period_from=date(2026, 6, 1),
        period_to=date(2026, 6, 30),
    )
    with pytest.raises(ConflictError, match="in flight"):
        grants.complete_grant(line_store, ACTOR, "GRT0001")
    grants.submit_claim(line_store, ACTOR, "GRT0001", view["claim_id"], on=ON)
    grants.pay_claim(line_store, ACTOR, "GRT0001", view["claim_id"], on=ON)
    with pytest.raises(ConflictError, match="already been paid"):
        grants.withdraw_grant(line_store, ACTOR, "GRT0001", note="no")
    view = grants.complete_grant(line_store, ACTOR, "GRT0001")
    assert view["status"] == "completed"
    assert view["forfeited_cents"] == 90_000


def test_due_and_report(line_store: Store) -> None:
    active_grant(line_store)
    spend(line_store, 20_000)
    view = grants.build_claim(
        line_store,
        ACTOR,
        "GRT0001",
        period_from=date(2026, 6, 1),
        period_to=date(2026, 6, 30),
    )
    grants.submit_claim(line_store, ACTOR, "GRT0001", view["claim_id"], on=ON)
    due = grants.due(line_store, on=date(2026, 11, 1))
    assert due["closing_count"] == 1
    assert due["at_risk_cents"] == 90_000
    assert due["unpaid_claims"][0]["days_waiting"] == 148
    report = grants.grants_report(line_store, on=ON)
    assert report["grants"] == 1
    assert report["by_purpose"]["locomotive"]["awarded_cents"] == 100_000
    assert report["claimed_cents"] == 10_000
    assert report["funders"] == ["Heritage Fund"]
    with pytest.raises(NotFoundError):
        grants.show(line_store, "GRT9999")
    with pytest.raises(ValidationError, match="status"):
        grants.list_grants(line_store, status="pending")
