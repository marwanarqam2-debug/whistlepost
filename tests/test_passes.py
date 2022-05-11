from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import plan_train
from test_trains import ON, ready_passenger

from whistlepost import billing, line, membership, passes, trains
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store

START = ON  # 2026-06-06


def make_types(store: Store) -> None:
    passes.add_pass_type(
        store,
        ACTOR,
        code="AD-90",
        name="Adult 90-day whole line",
        category="adult",
        duration_days=90,
        price_cents=18000,
        member_discount_percent=10,
        replacement_fee_cents=1000,
        admin_fee_cents=500,
    )
    passes.add_pass_type(
        store,
        ACTOR,
        code="AD-ZONE",
        name="Adult Alport-Bexhill 30-day",
        category="adult",
        duration_days=30,
        price_cents=9000,
        replacement_fee_cents=1000,
        admin_fee_cents=500,
        zone_from_ref="BEX",  # given in reverse; stored in line order
        zone_to_ref="ALP",
    )
    passes.add_pass_type(
        store,
        ACTOR,
        code="MEM-365",
        name="Member annual",
        category="member",
        duration_days=365,
        price_cents=12000,
    )


def make_member(store: Store, name: str = "Mabel Member") -> dict:
    membership.add_type(store, ACTOR, code="STD", name="Standard", price_cents=3000)
    return membership.join(store, ACTOR, name=name, type_ref="STD", on=date(2026, 1, 1))


def issue(store: Store, **kw: object) -> dict:
    args: dict = {
        "type_ref": "AD-90",
        "holder_name": "Sam Season",
        "valid_from": START,
        "issued_on": START,
    }
    args.update(kw)
    return passes.issue_pass(store, ACTOR, **args)  # type: ignore[arg-type]


def test_type_rules_and_zone_order(line_store: Store) -> None:
    make_types(line_store)
    zone = passes.list_pass_types(line_store)[0]
    assert (zone["zone_from"], zone["zone_to"]) == ("ALP", "BEX")
    assert zone["whole_line"] is False
    assert passes.list_pass_types(line_store, status="active")[1]["whole_line"]
    with pytest.raises(ConflictError):
        make_types(line_store)
    with pytest.raises(ValidationError):  # member type, second discount
        passes.add_pass_type(
            line_store,
            ACTOR,
            code="MEM-X",
            name="x",
            category="member",
            duration_days=30,
            price_cents=100,
            member_discount_percent=10,
        )
    with pytest.raises(ValidationError):  # half a zone
        passes.add_pass_type(
            line_store,
            ACTOR,
            code="HALF",
            name="x",
            category="adult",
            duration_days=30,
            price_cents=100,
            zone_from_ref="ALP",
        )
    with pytest.raises(ValidationError):  # zone of one station
        passes.add_pass_type(
            line_store,
            ACTOR,
            code="ONE",
            name="x",
            category="adult",
            duration_days=30,
            price_cents=100,
            zone_from_ref="ALP",
            zone_to_ref="ALP",
        )
    with pytest.raises(ValidationError):
        passes.list_pass_types(line_store, status="gone")
    passes.set_pass_type_status(line_store, ACTOR, "AD-ZONE", "retired")
    with pytest.raises(ConflictError):  # retired type cannot be issued
        issue(line_store, type_ref="AD-ZONE")
    passes.set_pass_type_status(line_store, ACTOR, "AD-ZONE", "active")


def test_issue_snapshot_discount_and_overlap(line_store: Store) -> None:
    make_types(line_store)
    member = make_member(line_store)
    view = issue(line_store, member_ref=member["code"])
    assert view["code"] == "PAS0001"
    assert view["valid_to"] == (START + timedelta(days=89)).isoformat()
    assert view["list_price_cents"] == 18000
    assert view["discount_cents"] == 1800  # 10% member discount
    assert view["price_paid_cents"] == 16200
    assert view["in_date"] is True
    # Repricing the type does not rewrite the issued pass.
    passes.set_pass_type_price(line_store, ACTOR, "AD-90", 20000)
    assert passes.show_pass(line_store, "PAS0001")["price_paid_cents"] == 16200
    # Same member, overlapping validity, same type: a double sale.
    with pytest.raises(ConflictError, match="already has"):
        issue(line_store, member_ref=member["code"], holder_name="Other Name")
    # A later, non-overlapping pass for the same member is fine.
    later = issue(
        line_store,
        member_ref=member["code"],
        valid_from=START + timedelta(days=90),
        issued_on=START,
    )
    assert later["price_paid_cents"] == 18000  # 20000 less 10%
    # Category mismatch and member-pass rules.
    with pytest.raises(FitnessError, match="cannot be issued"):
        issue(line_store, holder_category="child", holder_name="Kid")
    with pytest.raises(ValidationError, match="needs the member"):
        issue(line_store, type_ref="MEM-365", holder_name="No Member")
    mem_pass = issue(
        line_store,
        type_ref="MEM-365",
        holder_name="Mabel Member",
        member_ref=member["code"],
    )
    assert mem_pass["discount_cents"] == 0
    # Lapsed member: no member pass, no discount.
    membership.add_type(
        line_store,
        ACTOR,
        code="OLD",
        name="Old",
        price_cents=100,
        duration_months=1,
    )
    lapsed = membership.join(
        line_store,
        ACTOR,
        name="Larry Lapsed",
        type_ref="OLD",
        on=date(2025, 1, 1),
    )
    with pytest.raises(FitnessError, match="not in date"):
        issue(line_store, holder_name="Larry Lapsed", member_ref=lapsed["code"])
    # Customer link, and a pass cannot start before it is issued.
    customer = billing.add_customer(line_store, ACTOR, name="Sam Season")
    linked = issue(line_store, type_ref="AD-ZONE", customer_ref=customer["code"])
    assert linked["customer"] == customer["code"]
    with pytest.raises(ValidationError, match="before the day it is issued"):
        issue(
            line_store,
            holder_name="Early",
            valid_from=START - timedelta(days=1),
        )
    assert len(passes.list_passes(line_store, member_ref=member["code"])) == 3
    assert len(passes.list_passes(line_store, status="active")) == 4


def test_use_checks_date_zone_and_kind(line_store: Store) -> None:
    make_types(line_store)
    ready_passenger(line_store)
    plan_train(line_store)  # 2A01 ALP->CIN on START
    plan_train(
        line_store, code="2A03", depart=780, arrive=840, on=START + timedelta(days=40)
    )
    zone_pass = issue(line_store, type_ref="AD-ZONE")
    # Whole service runs beyond the zone: refused without board/alight.
    with pytest.raises(FitnessError, match="outside the zone"):
        passes.record_use(line_store, ACTOR, zone_pass["code"], "2A01", on=START)
    # Travelling only inside the zone on that train is fine.
    view = passes.record_use(
        line_store,
        ACTOR,
        zone_pass["code"],
        "2A01",
        on=START,
        board_ref="ALP",
        alight_ref="BEX",
    )
    assert view["uses"] == 1
    assert view["use"]["alight"] == "BEX"
    with pytest.raises(ConflictError, match="already has a use"):
        passes.record_use(
            line_store,
            ACTOR,
            zone_pass["code"],
            "2A01",
            on=START,
            board_ref="ALP",
            alight_ref="BEX",
        )
    with pytest.raises(ValidationError, match="differ"):
        passes.record_use(
            line_store,
            ACTOR,
            zone_pass["code"],
            "2A01",
            on=START,
            board_ref="BEX",
            alight_ref="BEX",
        )
    line.add_station(line_store, ACTOR, code="DUN", name="Dunmore", milepost_m=20000)
    with pytest.raises(FitnessError, match="not on"):
        passes.record_use(
            line_store,
            ACTOR,
            zone_pass["code"],
            "2A01",
            on=START,
            board_ref="DUN",
            alight_ref="BEX",
        )
    # 30-day pass used on day 40: out of date.
    with pytest.raises(FitnessError, match="runs"):
        passes.record_use(
            line_store,
            ACTOR,
            zone_pass["code"],
            "2A03",
            on=START + timedelta(days=40),
            board_ref="ALP",
            alight_ref="BEX",
        )
    whole = issue(line_store, holder_name="Wanda Whole")
    view = passes.record_use(line_store, ACTOR, whole["code"], "2A01", on=START)
    assert view["use"]["board"] == "ALP" and view["use"]["alight"] == "CIN"
    assert [u["service"] for u in passes.list_uses(line_store, whole["code"])] == [
        "2A01"
    ]
    # Empty stock and cancelled trains take no pass journeys.
    plan_train(line_store, code="5E01", depart=900, arrive=960, kind="empty")
    with pytest.raises(FitnessError, match="not valid on a empty"):
        passes.record_use(line_store, ACTOR, whole["code"], "5E01", on=START)
    trains.set_service_status(
        line_store, ACTOR, "2A03", "cancelled", on=START + timedelta(days=40)
    )
    with pytest.raises(ConflictError, match="cancelled"):
        passes.record_use(
            line_store,
            ACTOR,
            whole["code"],
            "2A03",
            on=START + timedelta(days=40),
        )


def test_block_replace_reinstate(line_store: Store) -> None:
    make_types(line_store)
    view = issue(line_store)
    with pytest.raises(ConflictError, match="only a blocked"):
        passes.replace_pass(line_store, ACTOR, view["code"], on=START)
    blocked = passes.block_pass(
        line_store, ACTOR, view["code"], reason="stolen", on=START
    )
    assert blocked["status"] == "blocked" and blocked["block_reason"] == "stolen"
    with pytest.raises(ValidationError):
        passes.block_pass(line_store, ACTOR, view["code"], reason="mislaid")
    # Found again: reinstate, then block and replace for the fee.
    assert (
        passes.reinstate_pass(line_store, ACTOR, view["code"], on=START)["status"]
        == "active"
    )
    with pytest.raises(ConflictError, match="not blocked"):
        passes.reinstate_pass(line_store, ACTOR, view["code"], on=START)
    passes.block_pass(line_store, ACTOR, view["code"], reason="lost", on=START)
    replacement = passes.replace_pass(line_store, ACTOR, view["code"], on=START)
    assert replacement["code"] == "PAS0002"
    assert replacement["replaces"] == "PAS0001"
    assert replacement["valid_to"] == view["valid_to"]
    assert replacement["replacement_fee_charged_cents"] == 1000
    assert passes.show_pass(line_store, "PAS0001")["status"] == "replaced"
    # The replacement is the live pass; the old one cannot be used/blocked.
    with pytest.raises(ConflictError):
        passes.block_pass(line_store, ACTOR, "PAS0001", reason="lost", on=START)
    # Waived fee, and an expired blocked pass cannot be replaced.
    passes.block_pass(line_store, ACTOR, "PAS0002", reason="damaged", on=START)
    third = passes.replace_pass(line_store, ACTOR, "PAS0002", on=START, fee_cents=0)
    assert third["replacement_fee_charged_cents"] == 0
    passes.block_pass(line_store, ACTOR, third["code"], reason="lost", on=START)
    after = START + timedelta(days=91)
    with pytest.raises(ConflictError, match="nothing left to replace"):
        passes.replace_pass(line_store, ACTOR, third["code"], on=after)
    with pytest.raises(ConflictError, match="cannot be reinstated"):
        passes.reinstate_pass(line_store, ACTOR, third["code"], on=after)


def test_surrender_pro_rata_and_sweep(line_store: Store) -> None:
    make_types(line_store)
    view = issue(line_store)  # 90 days, 18000 paid, 500 admin fee
    # Surrender on day 31 of 90 (START+30): 59 whole unused days remain.
    on = START + timedelta(days=30)
    surrendered = passes.surrender_pass(line_store, ACTOR, view["code"], on=on)
    assert surrendered["unused_days"] == 59
    assert surrendered["gross_refund_cents"] == 18000 * 59 // 90
    assert surrendered["refund_cents"] == 18000 * 59 // 90 - 500
    assert surrendered["status"] == "surrendered"
    with pytest.raises(ConflictError):
        passes.surrender_pass(line_store, ACTOR, view["code"], on=on)
    # Surrender before the start refunds everything less the admin fee.
    future = issue(
        line_store,
        holder_name="Future Fiona",
        valid_from=START + timedelta(days=10),
        issued_on=START,
    )
    early = passes.surrender_pass(line_store, ACTOR, future["code"], on=START)
    assert early["unused_days"] == 90
    assert early["refund_cents"] == 18000 - 500
    # On the last day nothing is unused; the admin fee cannot go negative.
    last = issue(line_store, holder_name="Last Day Lou")
    done = passes.surrender_pass(
        line_store, ACTOR, last["code"], on=START + timedelta(days=89)
    )
    assert done["refund_cents"] == 0
    # After expiry: sweep, not surrender.
    stale = issue(line_store, type_ref="AD-ZONE", holder_name="Stale Sue")
    after = START + timedelta(days=31)
    with pytest.raises(ConflictError, match="expiry sweep"):
        passes.surrender_pass(line_store, ACTOR, stale["code"], on=after)
    sweep = passes.expiry_sweep(line_store, ACTOR, on=after)
    assert sweep["expired"] == [stale["code"]]
    assert passes.expiry_sweep(line_store, ACTOR, on=after)["expired_count"] == 0


def test_expiring_and_report(line_store: Store) -> None:
    make_types(line_store)
    ready_passenger(line_store)
    plan_train(line_store)
    zone_pass = issue(line_store, type_ref="AD-ZONE")
    whole = issue(line_store, holder_name="Wanda Whole")
    passes.record_use(line_store, ACTOR, whole["code"], "2A01", on=START)
    passes.block_pass(line_store, ACTOR, zone_pass["code"], reason="lost", on=START)
    passes.replace_pass(line_store, ACTOR, zone_pass["code"], on=START)
    soon = passes.expiring(line_store, on=START, within_days=30)
    assert soon["expiring_count"] == 1  # the 30-day replacement
    report = passes.pass_report(
        line_store, from_date=START, to_date=START + timedelta(days=30)
    )
    assert report["issued"] == 2  # replacement is not a new issue
    assert report["issue_receipts_cents"] == 9000 + 18000
    assert report["replacement_fees_cents"] == 1000
    assert report["revenue_cents"] == 9000 + 18000 + 1000
    assert report["uses"] == 1 and report["passes_used"] == 1
    assert report["active_now"] == 2 and report["blocked_now"] == 0
    assert report["by_type"][0] == {
        "type": "AD-90",
        "issued": 1,
        "value_cents": 18000,
    }
    with pytest.raises(ValidationError):
        passes.pass_report(line_store, from_date=START, to_date=START - timedelta(1))
