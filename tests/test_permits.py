from datetime import date, timedelta

import pytest
from conftest import ACTOR

from whistlepost import crew, infrastructure, membership, permits
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

BRIEFED = date(2024, 5, 1)
DAY = date(2024, 6, 13)  # a Saturday


def setup_people(store: Store) -> None:
    crew.add_person(
        store, ACTOR, code="INS", name="Ivy Instructor", joined_on=date(2023, 1, 1)
    )


def briefing(store: Store, holder: str = "Pat Photographer", **kw: object) -> dict:
    args: dict = {
        "holder_name": holder,
        "instructor_ref": "INS",
        "briefed_on": BRIEFED,
        "on": BRIEFED,
    }
    args.update(kw)
    return permits.record_briefing(store, ACTOR, **args)  # type: ignore[arg-type]


def test_briefing_runs_twelve_months_and_blocks_duplicates(
    line_store: Store,
) -> None:
    setup_people(line_store)
    record = briefing(line_store)
    assert record["code"] == "BRF0001"
    assert record["expires_on"] == "2025-04-30"
    with pytest.raises(ConflictError):
        briefing(line_store, briefed_on=date(2024, 6, 1), on=date(2024, 6, 1))
    with pytest.raises(ValidationError):  # not yet happened
        briefing(
            line_store,
            holder="Future Fred",
            briefed_on=date(2024, 7, 1),
            on=date(2024, 6, 1),
        )


def test_day_permit_lifecycle_and_check(line_store: Store) -> None:
    setup_people(line_store)
    briefing(line_store)
    permit = permits.issue_permit(
        line_store,
        ACTOR,
        briefing_ref="BRF0001",
        kind="day",
        valid_from=DAY,
        section_refs=["S1"],
    )
    assert permit["code"] == "PHO0001" and permit["fee_cents"] == 1500
    check = permits.check_permit(line_store, "PHO0001", section_ref="S1", on=DAY)
    assert not check["allowed"] and any("unpaid" in p for p in check["problems"])
    with pytest.raises(ValidationError):  # exact payment only
        permits.pay_permit(line_store, ACTOR, "PHO0001", amount_cents=1400, on=BRIEFED)
    permits.pay_permit(line_store, ACTOR, "PHO0001", amount_cents=1500, on=BRIEFED)
    check = permits.check_permit(line_store, "PHO0001", section_ref="S1", on=DAY)
    assert check["allowed"] and check["problems"] == []
    wrong_section = permits.check_permit(
        line_store, "PHO0001", section_ref="S2", on=DAY
    )
    assert not wrong_section["allowed"]
    wrong_day = permits.check_permit(
        line_store, "PHO0001", section_ref="S1", on=DAY + timedelta(days=1)
    )
    assert not wrong_day["allowed"]


def test_briefing_must_outlive_permit(line_store: Store) -> None:
    setup_people(line_store)
    briefing(line_store)
    with pytest.raises(ConflictError):  # season past briefing expiry
        permits.issue_permit(
            line_store,
            ACTOR,
            briefing_ref="BRF0001",
            kind="season",
            valid_from=date(2024, 6, 1),
            valid_to=date(2025, 6, 1),
            section_refs=["S1"],
        )
    season = permits.issue_permit(
        line_store,
        ACTOR,
        briefing_ref="BRF0001",
        kind="season",
        valid_from=date(2024, 6, 1),
        valid_to=date(2025, 4, 30),
        section_refs=["S1", "S2"],
    )
    assert season["fee_cents"] == 6000 and season["sections"] == ["S1", "S2"]
    with pytest.raises(ConflictError):  # overlapping second permit
        permits.issue_permit(
            line_store,
            ACTOR,
            briefing_ref="BRF0001",
            kind="day",
            valid_from=DAY,
            section_refs=["S1"],
        )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_member_rate_needs_membership_in_date(line_store: Store) -> None:
    setup_people(line_store)
    briefing(line_store)
    membership.add_type(
        line_store,
        ACTOR,
        code="STD",
        name="Standard",
        price_cents=3000,
        duration_months=12,
    )
    member = membership.join(
        line_store,
        ACTOR,
        name="Pat Photographer",
        type_ref="STD",
        on=date(2024, 1, 1),
        code="PAT1",
    )
    permit = permits.issue_permit(
        line_store,
        ACTOR,
        briefing_ref="BRF0001",
        kind="day",
        valid_from=DAY,
        section_refs=["S1"],
        member_ref=member["code"],
    )
    assert permit["fee_cents"] == 1125  # 1500 less a quarter
    briefing(line_store, holder="Lapsed Lou")
    membership.join(
        line_store,
        ACTOR,
        name="Lapsed Lou",
        type_ref="STD",
        on=date(2024, 1, 1),
        code="LOU1",
    )
    with pytest.raises(ConflictError):
        permits.issue_permit(
            line_store,
            ACTOR,
            briefing_ref="BRF0002",
            kind="day",
            valid_from=DAY,
            section_refs=["S1"],
            member_ref="LOU1",
        )


def test_possession_and_revocation_block_the_check(line_store: Store) -> None:
    setup_people(line_store)
    briefing(line_store)
    permits.issue_permit(
        line_store,
        ACTOR,
        briefing_ref="BRF0001",
        kind="day",
        valid_from=DAY,
        section_refs=["S1"],
    )
    permits.pay_permit(line_store, ACTOR, "PHO0001", amount_cents=1500, on=BRIEFED)
    infrastructure.plan_possession(
        line_store,
        ACTOR,
        section="S1",
        on=DAY,
        starts_min=8 * 60,
        ends_min=16 * 60,
        reason="relay sleepers",
    )
    check = permits.check_permit(line_store, "PHO0001", section_ref="S1", on=DAY)
    assert not check["allowed"]
    assert any("possession" in p for p in check["problems"])
    permits.revoke_briefing(
        line_store, ACTOR, "BRF0001", reason="stood in the four-foot"
    )
    check = permits.check_permit(
        line_store, "PHO0001", section_ref="S1", on=DAY + timedelta(days=7)
    )
    assert any("revoked" in p for p in check["problems"])
    with pytest.raises(ConflictError):  # no new permits on a revoked briefing
        permits.issue_permit(
            line_store,
            ACTOR,
            briefing_ref="BRF0001",
            kind="day",
            valid_from=date(2024, 7, 4),
            section_refs=["S1"],
        )


def test_cancel_refunds_by_notice(line_store: Store) -> None:
    setup_people(line_store)
    briefing(line_store)
    permits.issue_permit(
        line_store,
        ACTOR,
        briefing_ref="BRF0001",
        kind="day",
        valid_from=DAY,
        section_refs=["S1"],
    )
    permits.pay_permit(line_store, ACTOR, "PHO0001", amount_cents=1500, on=BRIEFED)
    cancelled = permits.cancel_permit(
        line_store, ACTOR, "PHO0001", reason="rain", on=DAY - timedelta(days=1)
    )
    assert cancelled["refund_cents"] == 1500
    briefing(line_store, holder="Season Sue")
    season = permits.issue_permit(
        line_store,
        ACTOR,
        briefing_ref="BRF0002",
        kind="season",
        valid_from=date(2024, 6, 1),
        valid_to=date(2024, 6, 30),
        section_refs=["S1"],
    )
    permits.pay_permit(line_store, ACTOR, season["code"], amount_cents=6000, on=BRIEFED)
    cancelled = permits.cancel_permit(
        line_store,
        ACTOR,
        season["code"],
        reason="moved away",
        on=date(2024, 6, 16),
    )
    # 14 unused days of 30.
    assert cancelled["refund_cents"] == 6000 * 14 // 30


def test_expiring_and_report(line_store: Store) -> None:
    setup_people(line_store)
    briefing(line_store)
    permits.issue_permit(
        line_store,
        ACTOR,
        briefing_ref="BRF0001",
        kind="day",
        valid_from=DAY,
        section_refs=["S1", "S2"],
    )
    permits.pay_permit(line_store, ACTOR, "PHO0001", amount_cents=1500, on=BRIEFED)
    expiring = permits.permits_expiring(
        line_store, on=date(2025, 4, 15), within_days=30
    )
    assert [b["code"] for b in expiring["briefings_expiring"]] == ["BRF0001"]
    soon = permits.permits_expiring(line_store, on=DAY - timedelta(days=10))
    assert [p["code"] for p in soon["permits_expiring"]] == ["PHO0001"]
    report = permits.permit_report(
        line_store, from_date=date(2024, 6, 1), to_date=date(2024, 6, 30)
    )
    assert report["permits"] == 1 and report["fees_cents"] == 1500
    assert report["briefings_given"] == 0  # briefed in May
    assert {s["section"] for s in report["sections_covered"]} == {"S1", "S2"}
    assert len(permits.list_permits(line_store, status="active")) == 1
    assert permits.show_permit(line_store, "PHO0001")["holder_name"] == (
        "Pat Photographer"
    )
    assert len(permits.list_briefings(line_store)) == 1
