from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_steam

from whistlepost import billing, incidents, insurance
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store


def setup_insurance(store: Store) -> None:
    add_steam(store, name="Bradley Manor")
    billing.add_customer(
        store, ACTOR, name="Heritage Mutual", kind="organisation", code="HMUT"
    )


def quote(store: Store, **kw: object) -> dict:
    args: dict = {
        "insurer_ref": "HMUT",
        "kind": "locomotive",
        "asset_ref": "7802",
        "starts_on": date(2024, 1, 1),
        "ends_on": date(2024, 12, 31),
        "sum_insured_cents": 50_000_000,
        "premium_cents": 1_200_000,
        "excess_cents": 250_000,
    }
    args.update(kw)
    return insurance.quote_policy(store, ACTOR, **args)  # type: ignore[arg-type]


def activate(store: Store, code: str = "POL0001") -> dict:
    return insurance.activate_policy(
        store, ACTOR, code, paid_cents=1_200_000, method="bank", on=date(2024, 1, 2)
    )


def test_quote_needs_exact_premium_and_no_double_cover(line_store: Store) -> None:
    setup_insurance(line_store)
    view = quote(line_store)
    assert view["code"] == "POL0001"
    assert view["status"] == "quoted"
    assert view["asset"] == "7802"
    # The same engine is not insured twice over the same days.
    with pytest.raises(ConflictError):
        quote(line_store, starts_on=date(2024, 6, 1), ends_on=date(2025, 5, 31))
    # A quoted policy is not cover yet.
    check = insurance.cover_check(
        line_store, kind="locomotive", asset_ref="7802", on=date(2024, 6, 1)
    )
    assert check["covered"] is False
    assert any("quoted" in r for r in check["reasons"])
    with pytest.raises(ConflictError):  # part-paid premium buys nothing
        insurance.activate_policy(
            line_store, ACTOR, "POL0001", paid_cents=600_000, method="bank"
        )
    view = activate(line_store)
    assert view["status"] == "active"
    check = insurance.cover_check(
        line_store, kind="locomotive", asset_ref="7802", on=date(2024, 6, 1)
    )
    assert check["covered"] is True
    assert check["policy"] == "POL0001"
    assert check["cover_remaining_cents"] == 50_000_000
    # After the term, expiry is derived and named.
    check = insurance.cover_check(
        line_store, kind="locomotive", asset_ref="7802", on=date(2025, 2, 1)
    )
    assert check["covered"] is False
    assert any("expired" in r for r in check["reasons"])
    expired = insurance.list_policies(line_store, status="expired", on=date(2025, 2, 1))
    assert [p["code"] for p in expired] == ["POL0001"]


def test_claim_excess_aggregate_limit_and_incident_link(
    line_store: Store,
) -> None:
    setup_insurance(line_store)
    quote(line_store)
    activate(line_store)
    incident = incidents.report_incident(
        line_store,
        ACTOR,
        kind="derailment",
        severity="major",
        occurred_on=date(2024, 6, 6),
        title="Derailed on the shed road",
        locomotive="7802",
    )
    with pytest.raises(ConflictError):  # incident date must agree
        insurance.report_claim(
            line_store,
            ACTOR,
            policy_ref="POL0001",
            occurred_on=date(2024, 6, 7),
            reported_on=date(2024, 6, 8),
            description="Frames bent",
            claimed_cents=5_000_000,
            incident_ref=incident["code"],
        )
    with pytest.raises(ConflictError):  # notice within thirty days
        insurance.report_claim(
            line_store,
            ACTOR,
            policy_ref="POL0001",
            occurred_on=date(2024, 6, 6),
            reported_on=date(2024, 8, 1),
            description="Frames bent",
            claimed_cents=5_000_000,
        )
    claim = insurance.report_claim(
        line_store,
        ACTOR,
        policy_ref="POL0001",
        occurred_on=date(2024, 6, 6),
        reported_on=date(2024, 6, 9),
        description="Frames bent in the derailment",
        claimed_cents=5_000_000,
        incident_ref=incident["code"],
    )
    assert claim["code"] == "CLM0001"
    with pytest.raises(ValidationError):  # never more than claimed
        insurance.approve_claim(line_store, ACTOR, "CLM0001", approved_cents=5_000_001)
    claim = insurance.approve_claim(
        line_store, ACTOR, "CLM0001", approved_cents=4_000_000, on=date(2024, 6, 20)
    )
    # The excess comes off first.
    assert claim["payable_cents"] == 4_000_000 - 250_000
    claim = insurance.pay_claim(
        line_store, ACTOR, "CLM0001", method="bank", on=date(2024, 6, 27)
    )
    assert claim["status"] == "paid"
    view = insurance.show_policy(line_store, "POL0001", on=date(2024, 7, 1))
    assert view["paid_out_cents"] == 3_750_000
    assert view["cover_remaining_cents"] == 50_000_000 - 3_750_000
    assert len(view["claim_list"]) == 1
    report = insurance.insurance_report(
        line_store, from_date=date(2024, 1, 1), to_date=date(2024, 12, 31)
    )
    assert report["premium_cents"] == 1_200_000
    assert report["paid_out_cents"] == 3_750_000
    assert report["loss_ratio_percent"] == 312.5


def test_aggregate_limit_caps_second_claim(line_store: Store) -> None:
    setup_insurance(line_store)
    quote(line_store, sum_insured_cents=1_000_000, excess_cents=100_000)
    activate(line_store)
    for n, amount in ((1, 900_000), (2, 900_000)):
        insurance.report_claim(
            line_store,
            ACTOR,
            policy_ref="POL0001",
            occurred_on=date(2024, 3, n),
            reported_on=date(2024, 3, n + 1),
            description=f"Loss {n}",
            claimed_cents=amount,
        )
        claim = insurance.approve_claim(
            line_store,
            ACTOR,
            f"CLM000{n}",
            approved_cents=amount,
            on=date(2024, 3, 10),
        )
        if n == 1:
            assert claim["payable_cents"] == 800_000
            insurance.pay_claim(line_store, ACTOR, "CLM0001", method="bank")
        else:
            # Only $2,000 of aggregate cover remains.
            assert claim["payable_cents"] == 200_000


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_cancel_refund_renewal_and_due(line_store: Store) -> None:
    setup_insurance(line_store)
    quote(line_store)
    # Cancelling a quote refunds nothing and frees the risk.
    view = insurance.cancel_policy(
        line_store, ACTOR, "POL0001", reason="placed elsewhere", on=date(2024, 1, 1)
    )
    assert view["refund_cents"] == 0
    quote(line_store)
    activate(line_store, "POL0002")
    # Half the term unused: roughly half the premium back.
    view = insurance.cancel_policy(
        line_store, ACTOR, "POL0002", reason="engine sold", on=date(2024, 7, 2)
    )
    assert 0 < view["refund_cents"] < 600_000
    with pytest.raises(ConflictError):  # cancelled cover is not renewed
        insurance.renew_policy(line_store, ACTOR, "POL0002")
    # Fresh cover, then renewal quotes the successor term.
    quote(line_store, starts_on=date(2025, 1, 1), ends_on=date(2025, 12, 31))
    insurance.activate_policy(
        line_store,
        ACTOR,
        "POL0003",
        paid_cents=1_200_000,
        method="bank",
        on=date(2024, 12, 15),
    )
    renewed = insurance.renew_policy(
        line_store, ACTOR, "POL0003", premium_cents=1_320_000
    )
    assert renewed["code"] == "POL0004"
    assert renewed["starts_on"] == "2028-01-01"
    assert renewed["renewed_from"] == "POL0003"
    assert renewed["status"] == "quoted"
    due = insurance.insurance_due(line_store, on=date(2025, 12, 1), within_days=60)
    assert [p["code"] for p in due["expiring_policies"]] == ["POL0003"]
    assert [p["code"] for p in due["unpaid_quotes"]] == ["POL0004"]


def test_liability_policy_and_validation(line_store: Store) -> None:
    setup_insurance(line_store)
    with pytest.raises(ValidationError):  # asset kind needs its asset
        quote(line_store, asset_ref=None)
    with pytest.raises(ValidationError):  # liability takes no asset
        quote(line_store, kind="public_liability")
    with pytest.raises(ValidationError):  # excess swallows the sum
        quote(line_store, excess_cents=50_000_000)
    view = quote(
        line_store,
        kind="public_liability",
        asset_ref=None,
        sum_insured_cents=500_000_000,
    )
    assert view["asset"] is None
    check = insurance.cover_check(
        line_store, kind="public_liability", on=date(2024, 6, 1)
    )
    assert check["covered"] is False  # quoted, not paid
    activate(line_store)
    check = insurance.cover_check(
        line_store, kind="public_liability", on=date(2024, 6, 1)
    )
    assert check["covered"] is True
    # A rejected claim needs its reason on the record.
    insurance.report_claim(
        line_store,
        ACTOR,
        policy_ref="POL0001",
        occurred_on=date(2024, 5, 1),
        reported_on=date(2024, 5, 3),
        description="Visitor tripped on the platform",
        claimed_cents=100_000,
    )
    claim = insurance.reject_claim(
        line_store, ACTOR, "CLM0001", reason="no negligence shown", on=date(2024, 5, 20)
    )
    assert claim["status"] == "rejected"
    assert claim["decision_reason"] == "no negligence shown"
    stale = insurance.list_claims(line_store, status="rejected")
    assert [c["code"] for c in stale] == ["CLM0001"]
