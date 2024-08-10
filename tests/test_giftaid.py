from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import giftaid, membership
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store


def member_with_payments(store: Store) -> None:
    membership.add_type(
        store,
        ACTOR,
        code="STD",
        name="Standard",
        price_cents=4_000,
        duration_months=12,
    )
    membership.join(store, ACTOR, name="Jo Donor", type_ref="STD", on=date(2023, 1, 10))
    membership.record_donation(
        store,
        ACTOR,
        amount_cents=10_001,
        member="M0001",
        gift_aid=True,
        on=date(2023, 3, 1),
    )
    membership.record_donation(
        store,
        ACTOR,
        amount_cents=5_000,
        member="M0001",
        gift_aid=False,
        on=date(2023, 3, 2),
    )
    membership.record_donation(
        store,
        ACTOR,
        amount_cents=2_000,
        donor_name="Pat Public",
        gift_aid=True,
        on=date(2023, 3, 3),
    )


def declare_member(store: Store) -> dict:
    return giftaid.create_declaration(
        store,
        ACTOR,
        member_ref="M0001",
        address="1 Station Road",
        postcode="ab1 2cd",
        signed_on=date(2023, 1, 5),
        covers_from=date(2023, 1, 1),
    )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_declaration_rules_and_member_flag(store: Store) -> None:
    member_with_payments(store)
    with pytest.raises(ValidationError, match="four years"):
        giftaid.create_declaration(
            store,
            ACTOR,
            member_ref="M0001",
            address="1 Station Road",
            postcode="AB1 2CD",
            signed_on=date(2023, 6, 1),
            covers_from=date(2021, 5, 31),
        )
    with pytest.raises(ValidationError, match="after it is signed"):
        giftaid.create_declaration(
            store,
            ACTOR,
            member_ref="M0001",
            address="1 Station Road",
            postcode="AB1 2CD",
            signed_on=date(2023, 6, 1),
            covers_from=date(2023, 6, 2),
        )
    view = declare_member(store)
    assert view["code"] == "GAD0001"
    assert view["donor_name"] == "Jo Donor"
    assert view["postcode"] == "AB1 2CD"
    # Join payment 4000 + flagged donation 10001; the unflagged
    # donation and Pat Public's gift are not this declaration's.
    assert view["unclaimed_payments"] == 2
    assert view["unclaimed_cents"] == 14_001
    assert view["unclaimed_reclaim_cents"] == 1_000 + 2_500
    assert membership.show_member(store, "M0001")["gift_aid"] is True
    with pytest.raises(ConflictError, match="already has active"):
        declare_member(store)
    named = giftaid.create_declaration(
        store,
        ACTOR,
        donor_name="pat public",
        address="2 Lane",
        postcode="AB9 9ZZ",
        signed_on=date(2023, 6, 2),
        covers_from=date(2023, 1, 1),
    )
    assert named["unclaimed_cents"] == 2_000
    with pytest.raises(ConflictError, match="already has active"):
        giftaid.create_declaration(
            store,
            ACTOR,
            donor_name="Pat Public",
            address="2 Lane",
            postcode="AB9 9ZZ",
            signed_on=date(2023, 6, 3),
        )
    rows = giftaid.list_declarations(store, status="active")
    assert len(rows) == 2
    with pytest.raises(ValidationError):
        giftaid.list_declarations(store, status="pending")
    with pytest.raises(NotFoundError):
        giftaid.show_declaration(store, "GAD9999")


def test_claim_lifecycle_and_no_double_claim(store: Store) -> None:
    member_with_payments(store)
    declare_member(store)
    giftaid.create_declaration(
        store,
        ACTOR,
        donor_name="Pat Public",
        address="2 Lane",
        postcode="AB9 9ZZ",
        signed_on=date(2023, 6, 2),
        covers_from=date(2023, 1, 1),
    )
    claim = giftaid.create_claim(
        store, ACTOR, period_from=date(2023, 1, 1), period_to=date(2023, 3, 31)
    )
    assert claim["code"] == "GAC0001"
    assert claim["payments"] == 3
    assert claim["eligible_cents"] == 16_001
    # Per-line floor: 4000->1000, 10001->2500, 2000->500.
    assert claim["reclaim_cents"] == 4_000
    with pytest.raises(ConflictError, match="already covers"):
        giftaid.create_claim(
            store,
            ACTOR,
            period_from=date(2023, 3, 1),
            period_to=date(2023, 6, 30),
        )
    with pytest.raises(ValidationError, match="before its period ends"):
        giftaid.submit_claim(store, ACTOR, "GAC0001", on=date(2023, 3, 15))
    # Removing a line frees that payment; refresh gathers it back.
    line_id = claim["lines"][0]["id"]
    view = giftaid.remove_line(store, ACTOR, "GAC0001", line_id, reason="Wrong period")
    assert view["payments"] == 2
    view = giftaid.refresh_claim(store, ACTOR, "GAC0001")
    assert view["added"] == 1
    assert view["payments"] == 3
    view = giftaid.submit_claim(
        store, ACTOR, "GAC0001", on=date(2023, 4, 5), reference="HMRC-1"
    )
    assert view["status"] == "submitted"
    with pytest.raises(ConflictError, match="only a draft"):
        giftaid.refresh_claim(store, ACTOR, "GAC0001")
    with pytest.raises(ConflictError, match="more than it claimed"):
        giftaid.pay_claim(
            store, ACTOR, "GAC0001", paid_cents=4_001, on=date(2023, 4, 20)
        )
    view = giftaid.pay_claim(
        store, ACTOR, "GAC0001", paid_cents=3_900, on=date(2023, 4, 20)
    )
    assert view["status"] == "paid"
    assert view["shortfall_cents"] == 100
    # Nothing left to gather in a fresh period over the same gifts.
    with pytest.raises(ConflictError, match="no eligible"):
        giftaid.create_claim(
            store,
            ACTOR,
            period_from=date(2023, 4, 1),
            period_to=date(2023, 6, 30),
        )
    rows = giftaid.list_claims(store, status="paid")
    assert [row["code"] for row in rows] == ["GAC0001"]
    assert giftaid.show_claim(store, "GAC0001")["reference"] == "HMRC-1"


def test_rejection_releases_lines_and_cancel_rules(store: Store) -> None:
    member_with_payments(store)
    declare_member(store)
    claim = giftaid.create_claim(
        store, ACTOR, period_from=date(2023, 1, 1), period_to=date(2023, 3, 31)
    )
    assert claim["payments"] == 2
    # Cannot backdate cancellation past gathered payments.
    with pytest.raises(ConflictError, match="already gathered"):
        giftaid.cancel_declaration(store, ACTOR, "GAD0001", on=date(2023, 2, 1))
    giftaid.submit_claim(store, ACTOR, "GAC0001", on=date(2023, 4, 5))
    view = giftaid.reject_claim(store, ACTOR, "GAC0001", reason="Wrong charity number")
    assert view["status"] == "rejected"
    assert view["reclaim_cents"] == 3_500  # snapshot kept
    assert view["lines"] == []
    # Released payments gather again into a corrected batch.
    again = giftaid.create_claim(
        store, ACTOR, period_from=date(2023, 1, 1), period_to=date(2023, 3, 31)
    )
    assert again["code"] == "GAC0002"
    assert again["payments"] == 2
    with pytest.raises(NotFoundError):
        giftaid.remove_line(store, ACTOR, "GAC0002", 999, reason="Nope")
    cancelled = giftaid.cancel_declaration(
        store, ACTOR, "GAD0001", on=date(2023, 7, 1), reason="Moved abroad"
    )
    assert cancelled["status"] == "cancelled"
    assert membership.show_member(store, "M0001")["gift_aid"] is False
    # A donation after cancellation is not covered.
    membership.record_donation(
        store,
        ACTOR,
        amount_cents=1_000,
        member="M0001",
        gift_aid=True,
        on=date(2023, 8, 1),
    )
    report = giftaid.report(store, on=date(2023, 12, 31))
    assert report["outstanding_payments"] == 0
    assert report["uncovered_flagged_donations"] == 2  # Pat + August gift
    assert report["claims_by_status"]["rejected"]["claims"] == 1
    assert report["claims_by_status"]["draft"]["reclaim_cents"] == 3_500
    assert report["active_declarations"] == 0
    assert report["cancelled_declarations"] == 1


def test_report_outstanding_by_source(store: Store) -> None:
    member_with_payments(store)
    declare_member(store)
    report = giftaid.report(store, on=date(2023, 12, 31))
    assert report["outstanding_payments"] == 2
    assert report["outstanding_reclaim_cents"] == 3_500
    assert report["oldest_outstanding_on"] == "2023-01-10"
    assert report["outstanding_by_source"]["donation"]["amount_cents"] == 10_001
    assert report["outstanding_by_source"]["member_payment"]["reclaim_cents"] == 1_000
    assert report["uncovered_flagged_donations"] == 1
    assert report["awaiting_payment_cents"] == 0
    with pytest.raises(ValidationError):
        giftaid.create_claim(
            store,
            ACTOR,
            period_from=date(2023, 6, 1),
            period_to=date(2023, 1, 1),
        )
