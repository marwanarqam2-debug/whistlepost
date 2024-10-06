from datetime import date, timedelta

import pytest
from conftest import ACTOR

from whistlepost import auctions, billing
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2026, 6, 1)
SALE_ON = date(2026, 7, 4)
OTHER = "B. Treasurer"
THIRD = "C. Auctioneer"


def make_sale(store: Store, **kw) -> dict:
    defaults = dict(
        title="Summer Railwayana Sale",
        venue="Alport Goods Shed",
        sale_on=SALE_ON,
        buyer_premium_percent=15,
        seller_commission_percent=10,
        lot_fee_cents=200,
        on=ON,
    )
    defaults.update(kw)
    return auctions.create_sale(store, ACTOR, **defaults)


def add_lot(store: Store, sale: str, **kw) -> dict:
    defaults = dict(
        title="GWR cabside numberplate 7802",
        seller_name="Estate of J. Hart",
        category="nameplate",
        estimate_low_cents=40_000,
        estimate_high_cents=60_000,
        reserve_cents=30_000,
        on=ON,
    )
    defaults.update(kw)
    return auctions.consign_lot(store, ACTOR, sale, **defaults)


def add_bidder(store: Store, sale: str, name: str, **kw) -> dict:
    defaults = dict(on=ON)
    defaults.update(kw)
    return auctions.register_bidder(store, ACTOR, sale, name=name, **defaults)


def open_sale(store: Store, sale: str) -> dict:
    auctions.catalogue_sale(store, ACTOR, sale, on=ON)
    return auctions.open_sale(store, ACTOR, sale, on=SALE_ON)


def bid(store: Store, lot: str, bidder: str, **kw) -> dict:
    defaults = dict(on=SALE_ON)
    defaults.update(kw)
    return auctions.place_bid(store, ACTOR, lot, bidder_ref=bidder, **defaults)


def test_increment_opening_and_split_rules():
    assert auctions.minimum_increment_cents(0) == 100
    assert auctions.minimum_increment_cents(999) == 100
    assert auctions.minimum_increment_cents(1_000) == 250
    assert auctions.minimum_increment_cents(4_999) == 250
    assert auctions.minimum_increment_cents(5_000) == 500
    assert auctions.minimum_increment_cents(10_000) == 1_000
    assert auctions.minimum_increment_cents(25_000) == 2_500
    assert auctions.minimum_increment_cents(50_000) == 5_000
    assert auctions.minimum_increment_cents(100_000) == 10_000
    assert auctions.minimum_increment_cents(250_000) == 25_000
    assert auctions.opening_price_cents(40_000) == 20_000
    assert auctions.opening_price_cents(101) == 100
    assert auctions.opening_price_cents(40_001) == 20_001
    # Percent rounding is half-up to the cent, never banker's.
    assert auctions.percent_of_cents(33_333, 15) == 5_000
    assert auctions.percent_of_cents(10_050, 5) == 503
    split = auctions.split_hammer(
        33_333,
        buyer_premium_percent=15,
        seller_commission_percent=10,
        lot_fee_cents=200,
    )
    assert split == {
        "hammer_cents": 33_333,
        "premium_cents": 5_000,
        "commission_cents": 3_333,
        "fee_cents": 200,
        "buyer_total_cents": 38_333,
        "seller_proceeds_cents": 29_800,
    }
    # The lot fee is capped so proceeds never go below zero.
    cheap = auctions.split_hammer(
        150,
        buyer_premium_percent=15,
        seller_commission_percent=10,
        lot_fee_cents=200,
    )
    assert cheap["fee_cents"] == 135
    assert cheap["seller_proceeds_cents"] == 0
    bands = auctions.increment_table()["bands"]
    assert bands[0]["increment_cents"] == 100
    assert bands[-1]["to_cents"] is None


def test_sale_terms_freeze_at_cataloguing(store: Store):
    with pytest.raises(ValidationError):
        make_sale(store, sale_on=date(2026, 5, 1))
    with pytest.raises(ValidationError):
        make_sale(store, buyer_premium_percent=51)
    with pytest.raises(ValidationError):
        auctions.create_sale(store, None, title="X", venue="Y", sale_on=SALE_ON, on=ON)
    sale = make_sale(store)
    assert sale["code"] == "AUC0001"
    assert sale["status"] == "draft"
    with pytest.raises(ConflictError):
        auctions.catalogue_sale(store, ACTOR, sale["code"], on=ON)
    amended = auctions.update_sale_terms(
        store, ACTOR, sale["code"], buyer_premium_percent=20, on=ON
    )
    assert amended["buyer_premium_percent"] == 20
    lot = add_lot(store, sale["code"])
    catalogued = auctions.catalogue_sale(store, ACTOR, sale["code"], on=ON)
    assert catalogued["status"] == "catalogued"
    assert catalogued["catalogued_by"] == ACTOR
    assert auctions.show_lot(store, lot["code"], on=ON)["status"] == ("catalogued")
    with pytest.raises(ConflictError):
        auctions.update_sale_terms(
            store, ACTOR, sale["code"], buyer_premium_percent=5, on=ON
        )
    with pytest.raises(ConflictError):
        add_lot(store, sale["code"], title="Late consignment")
    with pytest.raises(TransitionError):
        auctions.catalogue_sale(store, ACTOR, sale["code"], on=ON)
    with pytest.raises(NotFoundError):
        auctions.show_sale(store, "AUC9999", on=ON)


def test_lot_and_bidder_validation(store: Store):
    sale = make_sale(store)
    with pytest.raises(ValidationError):
        add_lot(store, sale["code"], estimate_high_cents=39_999)
    with pytest.raises(ValidationError):
        add_lot(store, sale["code"], reserve_cents=60_001)
    with pytest.raises(ValidationError):
        add_lot(store, sale["code"], category="locomotive")
    with pytest.raises(ValidationError):
        add_lot(store, sale["code"], condition="shiny")
    first = add_lot(store, sale["code"], lot_number=7)
    assert first["lot_number"] == 7
    with pytest.raises(ConflictError):
        add_lot(store, sale["code"], title="Duplicate", lot_number=7)
    second = add_lot(store, sale["code"], title="Auto numbered")
    assert second["lot_number"] == 8
    billing.add_customer(
        store, ACTOR, name="Blocked Seller", kind="individual", code="BLK"
    )
    billing.set_customer_status(store, ACTOR, "BLK", "blocked")
    with pytest.raises(ConflictError):
        add_lot(store, sale["code"], seller_customer_ref="BLK")
    billing.add_customer(
        store, ACTOR, name="Keen Collector", kind="individual", code="KEEN"
    )
    bidder = add_bidder(store, sale["code"], "Keen Collector", customer_ref="KEEN")
    assert bidder["paddle_number"] == 1
    assert bidder["customer"] == "KEEN"
    with pytest.raises(ConflictError):
        add_bidder(store, sale["code"], "Keen Again", customer_ref="KEEN")
    with pytest.raises(ConflictError):
        add_bidder(store, sale["code"], "Paddle Thief", paddle_number=1)
    with pytest.raises(ValidationError):
        add_bidder(store, sale["code"], "Bad Email", email="not-an-email")


def test_reserve_moves_need_a_second_person_once_catalogued(store: Store):
    sale = make_sale(store)
    lot = add_lot(store, sale["code"])
    moved = auctions.change_reserve(
        store,
        ACTOR,
        lot["code"],
        reserve_cents=28_000,
        reason="seller agreed",
        on=ON,
    )
    assert moved["reserve_cents"] == 28_000
    auctions.catalogue_sale(store, ACTOR, sale["code"], on=ON)
    with pytest.raises(ConflictError):
        auctions.change_reserve(
            store,
            ACTOR,
            lot["code"],
            reserve_cents=25_000,
            reason="quiet word",
            on=ON,
        )
    moved = auctions.change_reserve(
        store,
        OTHER,
        lot["code"],
        reserve_cents=25_000,
        reason="seller instructed in writing",
        on=ON,
    )
    assert moved["reserve_cents"] == 25_000
    with pytest.raises(ConflictError):
        auctions.change_reserve(
            store,
            OTHER,
            lot["code"],
            reserve_cents=25_000,
            reason="same again",
            on=ON,
        )
    with pytest.raises(ValidationError):
        auctions.change_reserve(
            store,
            OTHER,
            lot["code"],
            reserve_cents=99_000,
            reason="above estimate",
            on=ON,
        )
    auctions.open_sale(store, ACTOR, sale["code"], on=SALE_ON)
    with pytest.raises(ConflictError):
        auctions.change_reserve(
            store,
            OTHER,
            lot["code"],
            reserve_cents=20_000,
            reason="too late",
            on=SALE_ON,
        )


def test_withdrawal_keeps_the_lot_number(store: Store):
    sale = make_sale(store)
    first = add_lot(store, sale["code"])
    second = add_lot(store, sale["code"], title="Station sign")
    withdrawn = auctions.withdraw_lot(
        store, ACTOR, first["code"], reason="seller changed mind", on=ON
    )
    assert withdrawn["status"] == "withdrawn"
    assert withdrawn["lot_number"] == 1
    third = add_lot(store, sale["code"], title="Poster")
    assert third["lot_number"] == 3
    returned = auctions.return_lot(store, ACTOR, first["code"], on=ON)
    assert returned["returned_to"] == "Estate of J. Hart"
    with pytest.raises(ConflictError):
        auctions.return_lot(store, ACTOR, first["code"], on=ON)
    open_sale(store, sale["code"])
    with pytest.raises(ConflictError):
        auctions.withdraw_lot(
            store, ACTOR, second["code"], reason="too late", on=SALE_ON
        )


def test_cancel_sale_withdraws_its_lots(store: Store):
    sale = make_sale(store)
    lot = add_lot(store, sale["code"])
    auctions.catalogue_sale(store, ACTOR, sale["code"], on=ON)
    cancelled = auctions.cancel_sale(
        store, ACTOR, sale["code"], reason="venue flooded", on=ON
    )
    assert cancelled["status"] == "cancelled"
    view = auctions.show_lot(store, lot["code"], on=ON)
    assert view["status"] == "withdrawn"
    assert "venue flooded" in view["withdrawn_reason"]
    with pytest.raises(TransitionError):
        auctions.open_sale(store, ACTOR, sale["code"], on=SALE_ON)


def test_bidding_gates(store: Store):
    sale = make_sale(store)
    billing.add_customer(
        store,
        ACTOR,
        name="Estate of J. Hart",
        kind="individual",
        code="HART",
    )
    lot = add_lot(store, sale["code"], seller_customer_ref="HART")
    seller_bidder = add_bidder(
        store, sale["code"], "Hart Executor", customer_ref="HART"
    )
    name_bidder = add_bidder(store, sale["code"], "estate of j. hart")
    keen = add_bidder(store, sale["code"], "Keen Collector")
    other_sale = make_sale(store, title="Autumn Sale")
    stranger = add_bidder(store, other_sale["code"], "Wrong Room")
    auctions.catalogue_sale(store, ACTOR, sale["code"], on=ON)
    with pytest.raises(ConflictError):
        bid(store, lot["code"], keen["code"], amount_cents=20_000)
    auctions.open_sale(store, ACTOR, sale["code"], on=SALE_ON)
    with pytest.raises(ConflictError):
        bid(store, lot["code"], seller_bidder["code"], amount_cents=20_000)
    with pytest.raises(ConflictError):
        bid(store, lot["code"], name_bidder["code"], amount_cents=20_000)
    with pytest.raises(ConflictError):
        bid(store, lot["code"], stranger["code"], amount_cents=20_000)
    # Opening price is half the estimate low: $200.00.
    with pytest.raises(ConflictError):
        bid(store, lot["code"], keen["code"], amount_cents=19_999)
    with pytest.raises(ValidationError):
        bid(store, lot["code"], keen["code"])
    with pytest.raises(ValidationError):
        bid(store, lot["code"], keen["code"], amount_cents=30_000, max_cents=25_000)
    placed = bid(store, lot["code"], keen["code"], amount_cents=20_000)
    assert placed["leading"] is True
    assert placed["standing_cents"] == 20_000
    assert placed["next_minimum_cents"] == 21_000
    assert placed["reserve_met"] is False
    rival = add_bidder(store, sale["code"], "Rival", on=SALE_ON)
    with pytest.raises(ConflictError):
        bid(store, lot["code"], rival["code"], amount_cents=20_500)


def test_proxy_bidding_raises_against_ceilings(store: Store):
    sale = make_sale(store)
    lot = add_lot(store, sale["code"])
    absentee = add_bidder(store, sale["code"], "Absentee Annie")
    floor = add_bidder(store, sale["code"], "Floor Fred")
    bigger = add_bidder(store, sale["code"], "Bigger Max")
    open_sale(store, sale["code"])
    # An absentee maximum enters at the opening price, not the max.
    placed = bid(store, lot["code"], absentee["code"], max_cents=50_000)
    assert placed["standing_cents"] == 20_000
    assert placed["leading_bidder"] == absentee["code"]
    # A floor bid under the ceiling is auto-raised over, by one
    # increment in the $300 band ($25).
    placed = bid(store, lot["code"], floor["code"], amount_cents=30_000)
    assert placed["leading"] is False
    assert placed["leading_bidder"] == absentee["code"]
    assert placed["standing_cents"] == 32_500
    assert placed["proxy_raised"] is True
    # A higher ceiling exercises the old maximum in full, then
    # leads one increment ($50 in the $500 band) over it.
    placed = bid(store, lot["code"], bigger["code"], max_cents=60_000)
    assert placed["leading"] is True
    assert placed["standing_cents"] == 55_000
    kinds = [row["kind"] for row in auctions.list_bids(store, lot_ref=lot["code"])]
    assert kinds == ["absentee", "floor", "proxy", "proxy", "absentee"]
    # Ceilings are never exposed in bid views.
    assert all(
        "max_cents" not in row for row in auctions.list_bids(store, lot_ref=lot["code"])
    )
    view = auctions.show_lot(store, lot["code"], on=SALE_ON)
    assert view["standing_cents"] == 55_000
    assert view["reserve_met"] is True


def test_proxy_tie_cap_and_ceiling_raise(store: Store):
    sale = make_sale(store)
    lot = add_lot(
        store,
        sale["code"],
        estimate_low_cents=20_000,
        estimate_high_cents=40_000,
        reserve_cents=0,
    )
    first = add_bidder(store, sale["code"], "First Max")
    second = add_bidder(store, sale["code"], "Floor Bidder")
    third = add_bidder(store, sale["code"], "Tying Max")
    open_sale(store, sale["code"])
    bid(store, lot["code"], first["code"], max_cents=30_000)
    placed = bid(store, lot["code"], second["code"], amount_cents=25_000)
    assert placed["standing_cents"] == 27_500
    # An equal ceiling ties, and the earlier ceiling keeps the lot.
    placed = bid(store, lot["code"], third["code"], max_cents=30_000)
    assert placed["leading"] is False
    assert placed["leading_bidder"] == first["code"]
    assert placed["standing_cents"] == 30_000
    # The leader cannot bid against themselves, but may raise the
    # ceiling; the standing price does not move.
    with pytest.raises(ConflictError):
        bid(store, lot["code"], first["code"], amount_cents=35_000)
    with pytest.raises(ConflictError):
        bid(store, lot["code"], first["code"], max_cents=30_000)
    placed = bid(store, lot["code"], first["code"], max_cents=45_000)
    assert placed["leading"] is True
    assert placed["standing_cents"] == 30_000
    # Now a challenger under the new ceiling is capped by it.
    placed = bid(store, lot["code"], third["code"], max_cents=44_000)
    assert placed["leading_bidder"] == first["code"]
    assert placed["standing_cents"] == 45_000


def test_hammer_sold_freezes_the_split(store: Store):
    sale = make_sale(store)
    lot = add_lot(store, sale["code"], reserve_cents=30_000)
    bidder = add_bidder(store, sale["code"], "Keen Collector")
    open_sale(store, sale["code"])
    bid(store, lot["code"], bidder["code"], amount_cents=33_333)
    hammered = auctions.hammer_lot(store, ACTOR, lot["code"], on=SALE_ON)
    assert hammered["status"] == "sold"
    assert hammered["hammer_cents"] == 33_333
    assert hammered["premium_cents"] == 5_000
    assert hammered["commission_cents"] == 3_333
    assert hammered["fee_cents"] == 200
    assert hammered["buyer_total_cents"] == 38_333
    assert hammered["seller_proceeds_cents"] == 29_800
    assert hammered["buyer_paddle"] == 1
    assert hammered["payment_status"] == "unpaid"
    with pytest.raises(ConflictError):
        auctions.hammer_lot(store, ACTOR, lot["code"], on=SALE_ON)
    with pytest.raises(ConflictError):
        bid(store, lot["code"], bidder["code"], amount_cents=40_000)


def test_hammer_unsold_below_reserve_and_no_bids(store: Store):
    sale = make_sale(store)
    shy = add_lot(store, sale["code"], title="Below reserve")
    quiet = add_lot(store, sale["code"], title="No interest", category="book")
    bidder = add_bidder(store, sale["code"], "Keen Collector")
    open_sale(store, sale["code"])
    bid(store, shy["code"], bidder["code"], amount_cents=29_999)
    hammered = auctions.hammer_lot(store, ACTOR, shy["code"], on=SALE_ON)
    assert hammered["status"] == "unsold"
    assert hammered["hammer_cents"] is None
    assert hammered["standing_cents"] == 29_999
    hammered = auctions.hammer_lot(store, ACTOR, quiet["code"], on=SALE_ON)
    assert hammered["status"] == "unsold"
    with pytest.raises(ConflictError):
        auctions.record_payment(store, ACTOR, shy["code"], amount_cents=100, on=SALE_ON)
    with pytest.raises(ConflictError):
        auctions.collect_lot(store, ACTOR, shy["code"], on=SALE_ON)
    returned = auctions.return_lot(store, ACTOR, shy["code"], on=SALE_ON)
    assert returned["returned_on"] == SALE_ON.isoformat()


def test_close_payment_payout_collection_and_settle(store: Store):
    sale = make_sale(store)
    lot = add_lot(store, sale["code"])
    other_lot = add_lot(store, sale["code"], title="Second lot")
    bidder = add_bidder(store, sale["code"], "Keen Collector")
    open_sale(store, sale["code"])
    bid(store, lot["code"], bidder["code"], amount_cents=40_000)
    auctions.hammer_lot(store, ACTOR, lot["code"], on=SALE_ON)
    # The sale cannot close with an unhammered catalogued lot.
    with pytest.raises(ConflictError):
        auctions.close_sale(store, ACTOR, sale["code"], on=SALE_ON)
    auctions.hammer_lot(store, ACTOR, other_lot["code"], on=SALE_ON)
    closed = auctions.close_sale(store, ACTOR, sale["code"], on=SALE_ON)
    assert closed["payment_due_on"] == (SALE_ON + timedelta(days=7)).isoformat()
    # Hammer $400 + 15% premium = $460 owed; proceeds $400 - $40
    # commission - $2 fee = $358.
    with pytest.raises(ConflictError):
        auctions.record_payout(store, OTHER, lot["code"], on=SALE_ON)
    with pytest.raises(ConflictError):
        auctions.record_payment(
            store, ACTOR, lot["code"], amount_cents=46_001, on=SALE_ON
        )
    part = auctions.record_payment(
        store, ACTOR, lot["code"], amount_cents=20_000, on=SALE_ON
    )
    assert part["payment_status"] == "part_paid"
    assert part["balance_cents"] == 26_000
    with pytest.raises(ConflictError):
        auctions.collect_lot(store, ACTOR, lot["code"], on=SALE_ON)
    with pytest.raises(ConflictError):
        auctions.settle_sale(store, ACTOR, sale["code"], on=SALE_ON)
    paid = auctions.record_payment(
        store, ACTOR, lot["code"], amount_cents=26_000, on=SALE_ON
    )
    assert paid["payment_status"] == "paid"
    # Money out needs a second person, not whoever closed the sale.
    with pytest.raises(ConflictError):
        auctions.record_payout(store, ACTOR, lot["code"], on=SALE_ON)
    with pytest.raises(ConflictError):
        auctions.settle_sale(store, ACTOR, sale["code"], on=SALE_ON)
    payout = auctions.record_payout(store, OTHER, lot["code"], on=SALE_ON)
    assert payout["payout_cents"] == 35_800
    assert payout["paid_out"] is True
    with pytest.raises(ConflictError):
        auctions.record_payout(store, THIRD, lot["code"], on=SALE_ON)
    collected = auctions.collect_lot(store, ACTOR, lot["code"], on=SALE_ON)
    assert collected["collected_by"] == "Keen Collector"
    with pytest.raises(ConflictError):
        auctions.collect_lot(store, ACTOR, lot["code"], on=SALE_ON)
    settled = auctions.settle_sale(store, ACTOR, sale["code"], on=SALE_ON)
    assert settled["status"] == "settled"
    assert settled["outstanding_cents"] == 0
    assert settled["payout_outstanding_cents"] == 0


def test_payment_date_and_method_gates(store: Store):
    sale = make_sale(store)
    lot = add_lot(store, sale["code"], reserve_cents=0)
    bidder = add_bidder(store, sale["code"], "Keen Collector")
    open_sale(store, sale["code"])
    bid(store, lot["code"], bidder["code"], amount_cents=20_000)
    auctions.hammer_lot(store, ACTOR, lot["code"], on=SALE_ON)
    with pytest.raises(ValidationError):
        auctions.record_payment(
            store,
            ACTOR,
            lot["code"],
            amount_cents=100,
            paid_on=SALE_ON + timedelta(days=1),
            on=SALE_ON,
        )
    with pytest.raises(ValidationError):
        auctions.record_payment(
            store,
            ACTOR,
            lot["code"],
            amount_cents=100,
            paid_on=SALE_ON - timedelta(days=1),
            on=SALE_ON,
        )
    with pytest.raises(ValidationError):
        auctions.record_payment(store, ACTOR, lot["code"], amount_cents=0, on=SALE_ON)
    with pytest.raises(ValidationError):
        auctions.record_payment(
            store,
            ACTOR,
            lot["code"],
            amount_cents=100,
            method="barter",
            on=SALE_ON,
        )


def test_bidder_suspension_gates(store: Store):
    sale = make_sale(store)
    lot = add_lot(store, sale["code"])
    leader = add_bidder(store, sale["code"], "Leader")
    rival = add_bidder(store, sale["code"], "Rival")
    open_sale(store, sale["code"])
    bid(store, lot["code"], leader["code"], amount_cents=20_000)
    with pytest.raises(ConflictError):
        auctions.set_bidder_status(
            store,
            ACTOR,
            leader["code"],
            "suspended",
            reason="unpaid elsewhere",
            on=SALE_ON,
        )
    suspended = auctions.set_bidder_status(
        store,
        ACTOR,
        rival["code"],
        "suspended",
        reason="unpaid elsewhere",
        on=SALE_ON,
    )
    assert suspended["status"] == "suspended"
    with pytest.raises(ConflictError):
        bid(store, lot["code"], rival["code"], amount_cents=25_000)
    auctions.set_bidder_status(
        store,
        ACTOR,
        rival["code"],
        "registered",
        reason="settled up",
        on=SALE_ON,
    )
    placed = bid(store, lot["code"], rival["code"], amount_cents=25_000)
    assert placed["leading"] is True


def test_report_and_due_list(store: Store):
    sale = make_sale(store)
    plate = add_lot(store, sale["code"])
    poster = add_lot(
        store,
        sale["code"],
        title="Excursion poster",
        category="poster",
        seller_name="Mrs Bell",
        estimate_low_cents=10_000,
        estimate_high_cents=15_000,
        reserve_cents=8_000,
    )
    book = add_lot(
        store,
        sale["code"],
        title="Bradshaw 1922",
        category="book",
        seller_name="Mrs Bell",
        estimate_low_cents=5_000,
        estimate_high_cents=8_000,
        reserve_cents=7_000,
    )
    keen = add_bidder(store, sale["code"], "Keen Collector")
    slow = add_bidder(store, sale["code"], "Slow Payer")
    open_sale(store, sale["code"])
    bid(store, plate["code"], keen["code"], amount_cents=40_000)
    bid(store, poster["code"], slow["code"], amount_cents=10_000)
    bid(store, book["code"], keen["code"], amount_cents=5_000)
    for lot in (plate, poster, book):
        auctions.hammer_lot(store, ACTOR, lot["code"], on=SALE_ON)
    auctions.close_sale(store, ACTOR, sale["code"], on=SALE_ON)
    # Plate buyer pays in full but does not collect; poster buyer
    # pays nothing; the book is unsold and unreturned.
    auctions.record_payment(
        store, ACTOR, plate["code"], amount_cents=46_000, on=SALE_ON
    )
    later = SALE_ON + timedelta(days=30)
    report = auctions.report(store, sale_ref=sale["code"], on=later)
    assert report["sell_through_percent"] == 66.7
    assert report["hammer_cents"] == 50_000
    assert report["premium_cents"] == 7_500
    assert report["commission_cents"] == 5_000
    assert report["fee_cents"] == 400
    assert report["railway_income_cents"] == 12_900
    assert report["outstanding_cents"] == 11_500
    assert report["top_lots"][0]["lot"] == plate["code"]
    assert report["unpaid_buyers"][0]["buyer_name"] == "Slow Payer"
    assert report["unpaid_buyers"][0]["overdue"] is True
    assert [row["lot"] for row in report["awaiting_collection"]] == [plate["code"]]
    assert [row["lot"] for row in report["awaiting_return"]] == [book["code"]]
    assert report["by_category"]["nameplate"]["hammer_cents"] == 40_000
    sellers = {row["seller_name"]: row for row in report["by_seller"]}
    assert sellers["Mrs Bell"]["proceeds_cents"] == 8_800
    due = auctions.due_list(store, on=later)
    assert [row["lot"] for row in due["unpaid_overdue"]] == [poster["code"]]
    assert due["unpaid_overdue"][0]["days_overdue"] == 23
    assert [row["lot"] for row in due["collections_overdue"]] == [plate["code"]]
    assert [row["lot"] for row in due["returns_overdue"]] == [book["code"]]
    assert [row["lot"] for row in due["payouts_ready"]] == [plate["code"]]
    assert due["payouts_ready"][0]["closed_by"] == ACTOR
    # A catalogued sale inside the horizon is due to open.
    upcoming = make_sale(
        store,
        title="August Sale",
        sale_on=later + timedelta(days=10),
        on=later,
    )
    add_lot(store, upcoming["code"], on=later)
    auctions.catalogue_sale(store, ACTOR, upcoming["code"], on=later)
    due = auctions.due_list(store, on=later, within_days=30)
    assert [row["sale"] for row in due["sales_due_to_open"]] == [upcoming["code"]]
    whole = auctions.report(store, on=later)
    assert whole["sales"] == 2
    assert whole["hammer_cents"] == 50_000
    assert whole["sales_by_status"] == {"closed": 1, "catalogued": 1}


def test_lists_and_show_filters(store: Store):
    sale = make_sale(store)
    plate = add_lot(store, sale["code"])
    add_lot(store, sale["code"], title="Poster", category="poster")
    bidder = add_bidder(store, sale["code"], "Keen Collector")
    open_sale(store, sale["code"])
    bid(store, plate["code"], bidder["code"], amount_cents=40_000)
    auctions.hammer_lot(store, ACTOR, plate["code"], on=SALE_ON)
    assert len(auctions.list_sales(store, status="open", on=SALE_ON)) == 1
    assert auctions.list_sales(store, status="draft", on=SALE_ON) == []
    sold = auctions.list_lots(store, sale_ref=sale["code"], status="sold", on=SALE_ON)
    assert [row["code"] for row in sold] == [plate["code"]]
    posters = auctions.list_lots(store, category="poster", on=SALE_ON)
    assert len(posters) == 1
    with pytest.raises(ValidationError):
        auctions.list_lots(store, status="missing", on=SALE_ON)
    shown = auctions.show_sale(store, sale["code"], on=SALE_ON)
    assert len(shown["lot_list"]) == 2
    assert len(shown["bidder_list"]) == 1
    bidder_view = auctions.show_bidder(store, bidder["code"], on=SALE_ON)
    assert bidder_view["lots_won"] == 1
    assert bidder_view["outstanding_cents"] == 46_000
    assert len(bidder_view["won_lots"]) == 1
    payments = auctions.list_payments(store, sale_ref=sale["code"])
    assert payments == []
    auctions.record_payment(
        store, ACTOR, plate["code"], amount_cents=46_000, on=SALE_ON
    )
    payments = auctions.list_payments(store, lot_ref=plate["code"])
    assert payments[0]["amount_cents"] == 46_000
    assert auctions.list_payouts(store, sale_ref=sale["code"]) == []
