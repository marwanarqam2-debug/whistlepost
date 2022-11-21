from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import appeals
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

OPENS = date(2026, 1, 1)
CLOSES = date(2026, 6, 30)


def create(store: Store, **kw: object) -> dict:
    args: dict = {
        "code": "BOILER",
        "title": "No. 3 boiler overhaul",
        "purpose": "locomotive",
        "target_cents": 100_000,
        "opens_on": OPENS,
        "closes_on": CLOSES,
    }
    args.update(kw)
    return appeals.create_appeal(store, ACTOR, **args)  # type: ignore[arg-type]


def test_create_and_open_rules(store: Store) -> None:
    view = create(store)
    assert view["status"] == "draft"
    with pytest.raises(ConflictError):  # pledges need an open appeal
        appeals.pledge(
            store,
            ACTOR,
            appeal_ref="BOILER",
            donor_name="A. Donor",
            amount_cents=1000,
            pledged_on=OPENS,
        )
    with pytest.raises(ValidationError):  # match needs a cap
        create(store, code="ROOF", match_percent=50)
    with pytest.raises(ValidationError):  # closes after opens
        create(store, code="ROOF", closes_on=OPENS)
    opened = appeals.open_appeal(store, ACTOR, appeal_ref="BOILER", on=OPENS)
    assert opened["status"] == "open"
    with pytest.raises(ConflictError):  # only a draft opens
        appeals.open_appeal(store, ACTOR, appeal_ref="BOILER", on=OPENS)


def test_pledge_pay_gift_aid_and_matching(store: Store) -> None:
    create(store, match_percent=50, match_cap_cents=10_000)
    appeals.open_appeal(store, ACTOR, appeal_ref="BOILER", on=OPENS)
    with pytest.raises(ValidationError):  # anonymous Gift Aid
        appeals.pledge(
            store,
            ACTOR,
            appeal_ref="BOILER",
            donor_name="anonymous",
            amount_cents=1000,
            gift_aid=True,
            pledged_on=OPENS,
        )
    with pytest.raises(ConflictError):  # outside the window
        appeals.pledge(
            store,
            ACTOR,
            appeal_ref="BOILER",
            donor_name="Late",
            amount_cents=1000,
            pledged_on=date(2026, 7, 1),
        )
    first = appeals.pledge(
        store,
        ACTOR,
        appeal_ref="BOILER",
        donor_name="A. Donor",
        amount_cents=40_000,
        gift_aid=True,
        pledged_on=OPENS,
    )
    assert first["code"] == "PLG0001"
    with pytest.raises(ValidationError):  # exact payment only
        appeals.pay_pledge(
            store,
            ACTOR,
            pledge_ref="PLG0001",
            amount_cents=39_999,
            method="card",
            paid_on=OPENS,
        )
    paid = appeals.pay_pledge(
        store,
        ACTOR,
        pledge_ref="PLG0001",
        amount_cents=40_000,
        method="card",
        paid_on=date(2026, 1, 5),
    )
    # 50% match would be 20_000 but the cap is 10_000.
    assert paid["matched_cents"] == 10_000
    assert paid["gift_aid_reclaim_cents"] == 10_000
    second = appeals.pledge(
        store,
        ACTOR,
        appeal_ref="BOILER",
        donor_name="B. Donor",
        amount_cents=40_000,
        pledged_on=OPENS,
    )
    paid2 = appeals.pay_pledge(
        store,
        ACTOR,
        pledge_ref=second["code"],
        amount_cents=40_000,
        method="transfer",
        paid_on=date(2026, 1, 6),
    )
    assert paid2["matched_cents"] == 0  # cap exhausted
    view = appeals.show_appeal(store, "BOILER")
    # 80_000 paid + 10_000 reclaim + 10_000 matched = target.
    assert view["raised_cents"] == 100_000
    assert view["percent_of_target"] == 100.0
    closed = appeals.close_appeal(
        store, ACTOR, appeal_ref="BOILER", on=date(2026, 2, 1)
    )
    assert closed["status"] == "succeeded"  # early close on success
    with pytest.raises(ConflictError):  # no refunds from success
        appeals.refund_pledge(store, ACTOR, pledge_ref="PLG0001")


def test_failed_appeal_refunds_and_chase(store: Store) -> None:
    create(
        store,
        code="ROOF",
        title="Station roof",
        purpose="station",
        target_cents=500_000,
    )
    appeals.open_appeal(store, ACTOR, appeal_ref="ROOF", on=OPENS)
    paid = appeals.pledge(
        store,
        ACTOR,
        appeal_ref="ROOF",
        donor_name="A. Donor",
        amount_cents=20_000,
        pledged_on=OPENS,
    )
    appeals.pay_pledge(
        store,
        ACTOR,
        pledge_ref=paid["code"],
        amount_cents=20_000,
        method="cheque",
        paid_on=OPENS,
    )
    stale = appeals.pledge(
        store,
        ACTOR,
        appeal_ref="ROOF",
        donor_name="Slow Payer",
        amount_cents=5_000,
        pledged_on=OPENS,
    )
    chase = appeals.chase_list(store, on=date(2026, 2, 1))
    assert [p["code"] for p in chase["unpaid_pledges"]] == [stale["code"]]
    with pytest.raises(ConflictError):  # banked money cannot vanish
        appeals.cancel_appeal(store, ACTOR, appeal_ref="ROOF", reason="changed mind")
    with pytest.raises(ConflictError):  # early close short of target
        appeals.close_appeal(store, ACTOR, appeal_ref="ROOF", on=date(2026, 2, 1))
    extended = appeals.extend_appeal(
        store,
        ACTOR,
        appeal_ref="ROOF",
        closes_on=date(2026, 9, 30),
        reason="grant decision delayed",
    )
    assert extended["closes_on"] == "2026-09-30"
    failed = appeals.close_appeal(store, ACTOR, appeal_ref="ROOF", on=date(2026, 10, 1))
    assert failed["status"] == "failed"
    chase = appeals.chase_list(store, on=date(2026, 10, 2))
    assert chase["refunds_owed_cents"] == 20_000
    with pytest.raises(ConflictError):  # unpaid pledges lapse
        appeals.pay_pledge(
            store,
            ACTOR,
            pledge_ref=stale["code"],
            amount_cents=5_000,
            method="cash",
            paid_on=date(2026, 10, 2),
        )
    refunded = appeals.refund_pledge(
        store,
        ACTOR,
        pledge_ref=paid["code"],
        refunded_on=date(2026, 10, 3),
    )
    assert refunded["status"] == "refunded"
    report = appeals.appeals_report(store, from_date=OPENS, to_date=date(2026, 12, 31))
    assert report["failed"] == 1
    assert report["refunded_cents"] == 20_000
    assert report["by_purpose"][0]["purpose"] == "station"


def test_cancel_empty_appeal_and_pledge(store: Store) -> None:
    create(store)
    appeals.open_appeal(store, ACTOR, appeal_ref="BOILER", on=OPENS)
    pledge = appeals.pledge(
        store,
        ACTOR,
        appeal_ref="BOILER",
        donor_name="A. Donor",
        amount_cents=1000,
        pledged_on=OPENS,
    )
    cancelled = appeals.cancel_pledge(
        store, ACTOR, pledge_ref=pledge["code"], reason="donor withdrew"
    )
    assert cancelled["status"] == "cancelled"
    view = appeals.cancel_appeal(
        store,
        ACTOR,
        appeal_ref="BOILER",
        reason="grant covered it",
        on=date(2026, 2, 1),
    )
    assert view["status"] == "cancelled"
    assert len(appeals.list_appeals(store, status="cancelled")) == 1
