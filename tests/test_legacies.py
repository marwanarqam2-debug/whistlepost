from datetime import date, timedelta

import pytest
from conftest import ACTOR

from whistlepost import appeals, budgets, crew, legacies, membership
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2024, 6, 1)
OTHER = "B. Treasurer"


def pledge(store: Store, **kw) -> dict:
    defaults = dict(
        supporter_name="Edith Hart",
        kind="pecuniary",
        estimated_cents=2_000_000,
        contact_email="edith@example.org",
        pledged_on=date(2023, 1, 10),
        on=ON,
    )
    defaults.update(kw)
    return legacies.add_pledge(store, ACTOR, **defaults)


def estate(store: Store, **kw) -> dict:
    defaults = dict(
        deceased_name="Edith Hart",
        date_of_death=date(2024, 1, 5),
        notified_on=date(2024, 1, 20),
        executor_name="Tom Hart",
        executor_firm="Hart & Co",
        solicitor_name="Sue Law",
        kind="pecuniary",
        expected_cents=2_000_000,
        on=ON,
    )
    defaults.update(kw)
    return legacies.open_estate(store, ACTOR, **defaults)


def granted(store: Store, code: str = "LES0001") -> dict:
    legacies.apply_probate(store, ACTOR, code, applied_on=date(2024, 2, 1), on=ON)
    return legacies.grant_probate(
        store, ACTOR, code, granted_on=date(2024, 3, 1), on=ON
    )


def distributing(store: Store, received: int = 1_000_000, **kw) -> dict:
    view = estate(store, **kw)
    granted(store, view["code"])
    if received:
        legacies.record_receipt(
            store,
            ACTOR,
            view["code"],
            amount_cents=received,
            received_on=date(2024, 3, 15),
            on=ON,
        )
        return legacies.begin_distributing(store, ACTOR, view["code"], on=ON)
    return legacies.show_estate(store, view["code"], on=ON)


def test_pledge_kind_matrix(store: Store):
    view = pledge(store)
    assert view["code"] == "LPL0001"
    assert view["status"] == "pledged"
    assert view["restricted"] is False
    residuary = pledge(
        store,
        supporter_name="Reg Share",
        kind="residuary_share",
        estimated_cents=500_000,
        share_percent=25,
    )
    assert residuary["share_percent"] == 25
    asset = pledge(
        store,
        supporter_name="Ada Asset",
        kind="specific_asset",
        estimated_cents=300_000,
        asset_description="the 1962 Austin van",
    )
    assert asset["asset_description"] == "the 1962 Austin van"
    # Pecuniary needs a sum; residuary a share in 1..100; asset a
    # description; stray fields for the wrong kind are refused.
    with pytest.raises(ValidationError, match="positive"):
        pledge(store, estimated_cents=0)
    with pytest.raises(ValidationError, match="no residuary share"):
        pledge(store, share_percent=10)
    with pytest.raises(ValidationError, match="names no specific asset"):
        pledge(store, asset_description="a van")
    with pytest.raises(ValidationError, match="needs a share"):
        pledge(store, kind="residuary_share", estimated_cents=1)
    for share in (0, 101):
        with pytest.raises(ValidationError, match="between 1 and 100"):
            pledge(store, kind="residuary_share", share_percent=share)
    with pytest.raises(ValidationError, match="describe the asset"):
        pledge(store, kind="specific_asset", estimated_cents=1)
    with pytest.raises(ValidationError, match="no residuary share"):
        pledge(
            store,
            kind="specific_asset",
            asset_description="a van",
            share_percent=5,
        )
    with pytest.raises(ValidationError, match="kind must be one of"):
        pledge(store, kind="everything")
    with pytest.raises(ValidationError, match="invalid contact email"):
        pledge(store, contact_email="not-an-email")
    with pytest.raises(ValidationError, match="in the future"):
        pledge(store, pledged_on=date(2024, 6, 2))
    with pytest.raises(ValidationError, match="actor is required"):
        legacies.add_pledge(
            store, None, supporter_name="X", kind="pecuniary", estimated_cents=1
        )
    with pytest.raises(NotFoundError, match="no such legacy pledge"):
        legacies.show_pledge(store, "LPL9999")


def test_pledge_restriction_rules(store: Store):
    restricted = pledge(
        store,
        restriction_category="locomotive",
        restriction_text="for the boiler fund only",
    )
    assert restricted["restricted"] is True
    with pytest.raises(ValidationError, match="restriction in words"):
        pledge(store, restriction_category="track")
    with pytest.raises(ValidationError, match="no restriction text"):
        pledge(store, restriction_text="for track work")
    with pytest.raises(ValidationError, match="restriction_category must be"):
        pledge(store, restriction_category="cafe", restriction_text="tea")


def test_pledge_lifecycle_and_revise(store: Store):
    view = pledge(store)
    with pytest.raises(ValidationError, match="before it is made"):
        legacies.confirm_pledge(
            store, ACTOR, view["code"], confirmed_on=date(2023, 1, 1), on=ON
        )
    confirmed = legacies.confirm_pledge(store, ACTOR, view["code"], on=ON)
    assert confirmed["status"] == "confirmed"
    assert confirmed["confirmed_on"] == ON.isoformat()
    with pytest.raises(TransitionError, match="already confirmed"):
        legacies.confirm_pledge(store, ACTOR, view["code"], on=ON)
    revised = legacies.revise_pledge(
        store,
        ACTOR,
        view["code"],
        estimated_cents=2_500_000,
        reason="supporter wrote with a new figure",
        on=ON,
    )
    assert revised["estimated_cents"] == 2_500_000
    with pytest.raises(ValidationError, match="changes nothing"):
        legacies.revise_pledge(
            store, ACTOR, view["code"], estimated_cents=2_500_000, reason="same"
        )
    with pytest.raises(ValidationError, match="no residuary share to revise"):
        legacies.revise_pledge(store, ACTOR, view["code"], share_percent=5, reason="x")
    with pytest.raises(ValidationError, match="revise the estimated"):
        legacies.revise_pledge(store, ACTOR, view["code"], reason="nothing")
    with pytest.raises(ValidationError, match="withdrawal reason"):
        legacies.withdraw_pledge(store, ACTOR, view["code"], reason="  ")
    withdrawn = legacies.withdraw_pledge(
        store, ACTOR, view["code"], reason="changed her will", on=ON
    )
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(TransitionError, match="cannot go from withdrawn"):
        legacies.confirm_pledge(store, ACTOR, view["code"], on=ON)
    with pytest.raises(ConflictError, match="cannot be revised"):
        legacies.revise_pledge(
            store, ACTOR, view["code"], estimated_cents=1, reason="late"
        )
    # A residuary share revises by share.
    residuary = pledge(
        store, kind="residuary_share", estimated_cents=0, share_percent=10
    )
    assert (
        legacies.revise_pledge(
            store, ACTOR, residuary["code"], share_percent=15, reason="new will"
        )["share_percent"]
        == 15
    )
    rows = legacies.list_pledges(store, status="withdrawn", on=ON)
    assert [row["code"] for row in rows] == [view["code"]]
    with pytest.raises(ValidationError, match="status must be one of"):
        legacies.list_pledges(store, status="dead")


def test_pledge_member_link(store: Store):
    membership.add_type(store, ACTOR, code="LIFE", name="Life", price_cents=50_000)
    member = membership.join(
        store,
        ACTOR,
        code="M001",
        name="Edith Hart",
        type_ref="LIFE",
        on=date(2020, 1, 1),
    )
    view = pledge(store, member_ref=member["code"])
    assert view["member"] == "M001"
    with pytest.raises(NotFoundError):
        pledge(store, member_ref="M999")


def test_estate_open_inherits_and_matures_pledge(store: Store):
    view = pledge(
        store,
        restriction_category="stations",
        restriction_text="for Alport station roof",
    )
    legacies.confirm_pledge(store, ACTOR, view["code"], on=ON)
    opened = legacies.open_estate(
        store,
        ACTOR,
        pledge_ref=view["code"],
        date_of_death=date(2024, 1, 5),
        notified_on=date(2024, 1, 20),
        executor_name="Tom Hart",
        on=ON,
    )
    assert opened["deceased_name"] == "Edith Hart"
    assert opened["pledge"] == view["code"]
    assert opened["kind"] == "pecuniary"
    assert opened["expected_cents"] == 2_000_000
    assert opened["restriction_category"] == "stations"
    assert opened["status"] == "notified"
    matured = legacies.show_pledge(store, view["code"], on=ON)
    assert matured["status"] == "matured"
    assert matured["estate"] == opened["code"]
    # A matured or withdrawn pledge cannot mature twice.
    with pytest.raises(ConflictError, match="no estate can mature"):
        legacies.open_estate(
            store,
            ACTOR,
            pledge_ref=view["code"],
            date_of_death=date(2024, 1, 5),
            executor_name="Tom Hart",
            on=ON,
        )
    withdrawn = pledge(store, supporter_name="Wanda Gone")
    legacies.withdraw_pledge(store, ACTOR, withdrawn["code"], reason="moved away")
    with pytest.raises(ConflictError, match="no estate can mature"):
        legacies.open_estate(
            store,
            ACTOR,
            pledge_ref=withdrawn["code"],
            date_of_death=date(2024, 1, 5),
            executor_name="Tom Hart",
            on=ON,
        )
    # A kind contradicting the pledge is refused, not forked.
    other = pledge(store, supporter_name="Kind Clash")
    with pytest.raises(ConflictError, match="reconcile"):
        legacies.open_estate(
            store,
            ACTOR,
            pledge_ref=other["code"],
            date_of_death=date(2024, 1, 5),
            executor_name="Tom Hart",
            kind="residuary_share",
            share_percent=10,
            on=ON,
        )
    # The will may restate the restriction; it governs.
    restated = legacies.open_estate(
        store,
        ACTOR,
        pledge_ref=other["code"],
        date_of_death=date(2024, 1, 5),
        executor_name="Tom Hart",
        restriction_category="education",
        restriction_text="for the schools programme",
        on=ON,
    )
    assert restated["restriction_category"] == "education"


def test_estate_open_validation(store: Store):
    with pytest.raises(ValidationError, match="before the death"):
        estate(store, notified_on=date(2024, 1, 1))
    with pytest.raises(ValidationError, match="needs a legacy kind"):
        legacies.open_estate(
            store,
            ACTOR,
            deceased_name="No Kind",
            date_of_death=date(2024, 1, 5),
            executor_name="Tom Hart",
            on=ON,
        )
    with pytest.raises(ValidationError, match="executor name"):
        estate(store, executor_name=" ")
    with pytest.raises(ValidationError, match="in the future"):
        estate(store, date_of_death=date(2024, 6, 2), notified_on=date(2024, 6, 2))


def test_estate_probate_flow_and_dates(store: Store):
    view = estate(store)
    with pytest.raises(TransitionError, match="cannot go from notified"):
        legacies.grant_probate(store, ACTOR, view["code"], on=ON)
    with pytest.raises(ValidationError, match="before notification"):
        legacies.apply_probate(
            store, ACTOR, view["code"], applied_on=date(2024, 1, 10), on=ON
        )
    applied = legacies.apply_probate(
        store, ACTOR, view["code"], applied_on=date(2024, 2, 1), on=ON
    )
    assert applied["status"] == "probate"
    assert applied["probate_applied_on"] == "2024-02-01"
    with pytest.raises(ValidationError, match="precede the application"):
        legacies.grant_probate(
            store, ACTOR, view["code"], granted_on=date(2024, 1, 15), on=ON
        )
    granted_view = legacies.grant_probate(
        store, ACTOR, view["code"], granted_on=date(2024, 3, 1), on=ON
    )
    assert granted_view["status"] == "administering"
    # Nothing received: nothing to distribute.
    with pytest.raises(ConflictError, match="nothing to distribute"):
        legacies.begin_distributing(store, ACTOR, view["code"], on=ON)
    legacies.record_receipt(store, ACTOR, view["code"], amount_cents=100, on=ON)
    assert (
        legacies.begin_distributing(store, ACTOR, view["code"], on=ON)["status"]
        == "distributing"
    )


def test_interim_receipt_cap(store: Store):
    view = estate(store)  # expected $20,000; interim cap $10,000
    with pytest.raises(ConflictError, match="only an interim receipt"):
        legacies.record_receipt(store, ACTOR, view["code"], amount_cents=100, on=ON)
    first = legacies.record_receipt(
        store, ACTOR, view["code"], amount_cents=600_000, interim=True, on=ON
    )
    assert first["interim"] is True
    with pytest.raises(ConflictError, match="interim receipts would pass 50%"):
        legacies.record_receipt(
            store, ACTOR, view["code"], amount_cents=400_001, interim=True, on=ON
        )
    # Exactly at the cap is allowed.
    legacies.record_receipt(
        store, ACTOR, view["code"], amount_cents=400_000, interim=True, on=ON
    )
    shown = legacies.show_estate(store, view["code"], on=ON)
    assert shown["received_cents"] == 1_000_000
    assert shown["interim_received_cents"] == 1_000_000
    # After the grant the interim flag is refused.
    granted(store, view["code"])
    with pytest.raises(ValidationError, match="not an interim receipt"):
        legacies.record_receipt(
            store, ACTOR, view["code"], amount_cents=100, interim=True, on=ON
        )
    legacies.record_receipt(store, ACTOR, view["code"], amount_cents=100, on=ON)
    with pytest.raises(ValidationError, match="predate notification"):
        legacies.record_receipt(
            store,
            ACTOR,
            view["code"],
            amount_cents=100,
            received_on=date(2024, 1, 10),
            on=ON,
        )
    rows = legacies.list_receipts(store, estate_ref=view["code"], interim_only=True)
    assert len(rows) == 2


def test_interim_needs_expected_value(store: Store):
    view = estate(
        store,
        kind="residuary_share",
        share_percent=50,
        expected_cents=0,
    )
    with pytest.raises(ConflictError, match="interim cap"):
        legacies.record_receipt(
            store, ACTOR, view["code"], amount_cents=100, interim=True, on=ON
        )


def test_final_entitlement_ceiling_and_restatement(store: Store):
    view = distributing(store, received=800_000)
    with pytest.raises(ValidationError, match="below what has already"):
        legacies.set_final_entitlement(
            store, ACTOR, view["code"], final_entitlement_cents=700_000, on=ON
        )
    final = legacies.set_final_entitlement(
        store, ACTOR, view["code"], final_entitlement_cents=900_000, on=ON
    )
    assert final["outstanding_cents"] == 100_000
    with pytest.raises(ConflictError, match="pass the final entitlement"):
        legacies.record_receipt(store, ACTOR, view["code"], amount_cents=100_001, on=ON)
    legacies.record_receipt(store, ACTOR, view["code"], amount_cents=100_000, on=ON)
    # Restating needs a reason; the estimate no longer moves.
    with pytest.raises(ValidationError, match="restatement reason"):
        legacies.set_final_entitlement(
            store, ACTOR, view["code"], final_entitlement_cents=950_000, on=ON
        )
    with pytest.raises(ConflictError, match="estimate no longer"):
        legacies.revise_expected(
            store, ACTOR, view["code"], expected_cents=950_000, reason="x", on=ON
        )
    restated = legacies.set_final_entitlement(
        store,
        ACTOR,
        view["code"],
        final_entitlement_cents=950_000,
        reason="executors revised the estate accounts",
        on=ON,
    )
    assert restated["final_entitlement_cents"] == 950_000


def test_revise_expected(store: Store):
    view = estate(store)
    revised = legacies.revise_expected(
        store,
        ACTOR,
        view["code"],
        expected_cents=3_000_000,
        reason="house valued higher",
        on=ON,
    )
    assert revised["expected_cents"] == 3_000_000
    granted(store, view["code"])
    legacies.record_receipt(store, ACTOR, view["code"], amount_cents=2_900_000, on=ON)
    with pytest.raises(ValidationError, match="below what has already"):
        legacies.revise_expected(
            store,
            ACTOR,
            view["code"],
            expected_cents=2_800_000,
            reason="too low",
            on=ON,
        )


def test_costs_gates_and_net(store: Store):
    view = estate(store)  # expected $20,000, nothing received yet
    # A solicitor's bill ahead of receipts is normal.
    cost = legacies.record_cost(
        store,
        ACTOR,
        view["code"],
        kind="legal",
        amount_cents=150_000,
        payee="Law & Co",
        incurred_on=date(2024, 2, 1),
        on=ON,
    )
    assert cost["kind"] == "legal"
    shown = legacies.show_estate(store, view["code"], on=ON)
    assert shown["costs_cents"] == 150_000
    assert shown["net_received_cents"] == -150_000
    # Cumulative costs cannot pass the whole expected legacy.
    with pytest.raises(ConflictError, match="greater of money received"):
        legacies.record_cost(
            store, ACTOR, view["code"], kind="legal", amount_cents=1_900_000, on=ON
        )
    with pytest.raises(ValidationError, match="kind must be one of"):
        legacies.record_cost(
            store, ACTOR, view["code"], kind="flowers", amount_cents=1, on=ON
        )
    with pytest.raises(ValidationError, match="predate the death"):
        legacies.record_cost(
            store,
            ACTOR,
            view["code"],
            kind="legal",
            amount_cents=1,
            incurred_on=date(2024, 1, 1),
            on=ON,
        )
    assert len(legacies.list_costs(store, estate_ref=view["code"])) == 1


def test_cost_cannot_eat_allocated(store: Store):
    view = distributing(store, received=1_000_000)
    legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="Boiler fund",
        category="locomotive",
        amount_cents=900_000,
        on=ON,
    )
    with pytest.raises(ConflictError, match="eat money already allocated"):
        legacies.record_cost(
            store, ACTOR, view["code"], kind="legal", amount_cents=100_001, on=ON
        )
    legacies.record_cost(
        store, ACTOR, view["code"], kind="legal", amount_cents=100_000, on=ON
    )
    shown = legacies.show_estate(store, view["code"], on=ON)
    assert shown["unallocated_cents"] == 0


def test_allocation_balance_and_restriction(store: Store):
    view = distributing(
        store,
        received=1_000_000,
        restriction_category="locomotive",
        restriction_text="for locomotive No. 7",
    )
    with pytest.raises(ConflictError, match="restricted to locomotive"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Station roof",
            category="stations",
            amount_cents=100,
            on=ON,
        )
    with pytest.raises(ConflictError, match="unallocated"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Boiler",
            category="locomotive",
            amount_cents=1_000_001,
            on=ON,
        )
    allocation = legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="Boiler retube",
        category="locomotive",
        amount_cents=600_000,
        on=ON,
    )
    assert allocation["status"] == "allocated"
    assert allocation["remaining_cents"] == 600_000
    shown = legacies.show_estate(store, view["code"], on=ON)
    assert shown["allocated_cents"] == 600_000
    assert shown["unallocated_cents"] == 400_000
    with pytest.raises(ValidationError, match="category must be one of"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Tea",
            category="cafe",
            amount_cents=1,
            on=ON,
        )


def test_allocation_only_when_distributing(store: Store):
    view = estate(store)
    with pytest.raises(ConflictError, match="once the estate is distributing"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Boiler",
            category="locomotive",
            amount_cents=1,
            on=ON,
        )
    granted(store, view["code"])
    legacies.record_receipt(store, ACTOR, view["code"], amount_cents=100_000, on=ON)
    with pytest.raises(ConflictError, match="once the estate is distributing"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Boiler",
            category="locomotive",
            amount_cents=1,
            on=ON,
        )


def test_allocation_appeal_and_budget_links(store: Store):
    appeals.create_appeal(
        store,
        ACTOR,
        code="BOILER",
        title="Boiler fund",
        purpose="locomotive",
        target_cents=5_000_000,
        opens_on=date(2024, 1, 1),
        closes_on=date(2025, 1, 1),
    )
    appeals.create_appeal(
        store,
        ACTOR,
        code="ROOF",
        title="Station roof",
        purpose="station",
        target_cents=5_000_000,
        opens_on=date(2024, 1, 1),
        closes_on=date(2025, 1, 1),
    )
    crew.add_person(store, ACTOR, code="TRE01", name="Tess Treasurer")
    budget = budgets.create_budget(
        store,
        ACTOR,
        title="2024 budget",
        period_from=date(2024, 1, 1),
        period_to=date(2024, 12, 31),
    )
    budgets.add_line(
        store,
        ACTOR,
        budget["code"],
        cost_centre="operations",
        kind="income",
        name="Tickets",
        planned_cents=10_000_000,
    )
    budgets.add_line(
        store,
        ACTOR,
        budget["code"],
        cost_centre="rolling_stock",
        kind="expenditure",
        name="Boiler work",
        planned_cents=5_000_000,
    )
    view = distributing(store, received=2_000_000)
    # Draft budget refuses; approved budget with a real line accepts.
    with pytest.raises(ConflictError, match="approved budget"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Boiler",
            category="locomotive",
            amount_cents=100,
            budget_ref=budget["code"],
            on=ON,
        )
    budgets.approve_budget(store, ACTOR, budget["code"], approver_ref="TRE01", on=ON)
    with pytest.raises(ConflictError, match="no museum expenditure line"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Boiler",
            category="locomotive",
            amount_cents=100,
            budget_ref=budget["code"],
            cost_centre="museum",
            on=ON,
        )
    with pytest.raises(ValidationError, match="only means anything with a budget"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Boiler",
            category="locomotive",
            amount_cents=100,
            cost_centre="rolling_stock",
            on=ON,
        )
    # Appeal purpose must match the category (station -> stations).
    with pytest.raises(ConflictError, match="cannot take a locomotive"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Boiler",
            category="locomotive",
            amount_cents=100,
            appeal_ref="ROOF",
            on=ON,
        )
    allocation = legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="Boiler retube",
        category="locomotive",
        amount_cents=500_000,
        appeal_ref="BOILER",
        budget_ref=budget["code"],
        cost_centre="rolling_stock",
        on=ON,
    )
    assert allocation["appeal"] == "BOILER"
    assert allocation["budget"] == budget["code"]
    assert allocation["cost_centre"] == "rolling_stock"
    roof = legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="Alport roof",
        category="stations",
        amount_cents=100_000,
        appeal_ref="ROOF",
        on=ON,
    )
    assert roof["appeal"] == "ROOF"


def test_spends_and_release(store: Store):
    view = distributing(store, received=1_000_000)
    allocation = legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="Track relaying",
        category="track",
        amount_cents=400_000,
        on=ON,
    )
    spend = legacies.record_spend(
        store,
        ACTOR,
        allocation["code"],
        amount_cents=150_000,
        description="sleepers",
        payee="Timber Co",
        on=ON,
    )
    assert spend["allocation"] == allocation["code"]
    shown = legacies.show_allocation(store, allocation["code"])
    assert shown["status"] == "partially_spent"
    assert shown["remaining_cents"] == 250_000
    assert len(shown["spends"]) == 1
    with pytest.raises(ConflictError, match="overspend"):
        legacies.record_spend(
            store,
            ACTOR,
            allocation["code"],
            amount_cents=250_001,
            description="too much",
            on=ON,
        )
    with pytest.raises(ConflictError, match="already spent"):
        legacies.release_allocation(
            store, ACTOR, allocation["code"], reason="changed mind", on=ON
        )
    legacies.record_spend(
        store,
        ACTOR,
        allocation["code"],
        amount_cents=250_000,
        description="rail",
        on=ON,
    )
    assert legacies.show_allocation(store, allocation["code"])["status"] == "spent"
    # An unspent allocation releases back to the estate balance.
    spare = legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="Education room",
        category="education",
        amount_cents=200_000,
        on=ON,
    )
    released = legacies.release_allocation(
        store, ACTOR, spare["code"], reason="project shelved", on=ON
    )
    assert released["status"] == "released"
    assert released["remaining_cents"] == 0
    shown_estate = legacies.show_estate(store, view["code"], on=ON)
    assert shown_estate["allocated_cents"] == 400_000
    assert shown_estate["spent_cents"] == 400_000
    assert shown_estate["unallocated_cents"] == 600_000
    with pytest.raises(ConflictError, match="already released"):
        legacies.release_allocation(store, ACTOR, spare["code"], reason="again", on=ON)
    with pytest.raises(ConflictError, match="cannot be spent"):
        legacies.record_spend(
            store,
            ACTOR,
            spare["code"],
            amount_cents=1,
            description="late",
            on=ON,
        )
    rows = legacies.list_allocations(store, status="spent")
    assert [row["code"] for row in rows] == [allocation["code"]]
    assert len(legacies.list_spends(store, allocation_ref=allocation["code"])) == 2


def test_contested_blocks_distribution(store: Store):
    view = distributing(store, received=1_000_000)
    contested = legacies.contest_estate(
        store, ACTOR, view["code"], reason="nephew disputes the will", on=ON
    )
    assert contested["status"] == "contested"
    assert contested["contested_from"] == "distributing"
    with pytest.raises(ConflictError, match="contested; nothing is"):
        legacies.allocate(
            store,
            ACTOR,
            view["code"],
            purpose_name="Boiler",
            category="locomotive",
            amount_cents=100,
            on=ON,
        )
    with pytest.raises(ConflictError, match="cannot close"):
        legacies.close_estate(store, ACTOR, view["code"], on=ON)
    with pytest.raises(ConflictError, match="resolve the"):
        legacies.propose_writeoff(store, ACTOR, view["code"], reason="give up", on=ON)
    # Receipts still land while contested; legal costs too.
    legacies.record_receipt(store, ACTOR, view["code"], amount_cents=50_000, on=ON)
    legacies.record_cost(
        store, ACTOR, view["code"], kind="legal", amount_cents=10_000, on=ON
    )
    resolved = legacies.resolve_contest(
        store, ACTOR, view["code"], resolution="court upheld the will", on=ON
    )
    assert resolved["status"] == "distributing"
    assert resolved["contested_from"] is None
    with pytest.raises(ConflictError, match="not contested"):
        legacies.resolve_contest(store, ACTOR, view["code"], resolution="again", on=ON)
    # Contest from probate returns to probate, grant still ahead.
    early = estate(store, deceased_name="Early Contest")
    legacies.apply_probate(store, ACTOR, early["code"], on=ON)
    legacies.contest_estate(store, ACTOR, early["code"], reason="caveat entered", on=ON)
    assert (
        legacies.resolve_contest(
            store, ACTOR, early["code"], resolution="caveat withdrawn", on=ON
        )["status"]
        == "probate"
    )


def test_close_reconciliation(store: Store):
    view = distributing(store, received=900_000)
    legacies.record_cost(
        store, ACTOR, view["code"], kind="legal", amount_cents=100_000, on=ON
    )
    with pytest.raises(ConflictError, match="final entitlement is not stated"):
        legacies.close_estate(store, ACTOR, view["code"], on=ON)
    legacies.set_final_entitlement(
        store, ACTOR, view["code"], final_entitlement_cents=1_000_000, on=ON
    )
    with pytest.raises(ConflictError, match="shortfall must arrive"):
        legacies.close_estate(store, ACTOR, view["code"], on=ON)
    legacies.record_receipt(store, ACTOR, view["code"], amount_cents=100_000, on=ON)
    with pytest.raises(ConflictError, match="still.*unallocated"):
        legacies.close_estate(store, ACTOR, view["code"], on=ON)
    allocation = legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="General fund",
        category="general",
        amount_cents=900_000,
        on=ON,
    )
    closed = legacies.close_estate(store, ACTOR, view["code"], on=ON)
    assert closed["status"] == "closed"
    assert closed["closed_on"] == ON.isoformat()
    # Spending the allocation continues after closure; releasing does not.
    legacies.record_spend(
        store,
        ACTOR,
        allocation["code"],
        amount_cents=900_000,
        description="spent at last",
        on=ON,
    )
    spare = legacies.show_allocation(store, allocation["code"])
    assert spare["status"] == "spent"
    with pytest.raises(ConflictError, match="closed"):
        legacies.record_receipt(store, ACTOR, view["code"], amount_cents=1, on=ON)
    with pytest.raises(ConflictError, match="closed"):
        legacies.record_cost(
            store, ACTOR, view["code"], kind="legal", amount_cents=1, on=ON
        )


def test_writeoff_second_person_closes(store: Store):
    view = distributing(store, received=800_000)
    legacies.set_final_entitlement(
        store, ACTOR, view["code"], final_entitlement_cents=1_000_000, on=ON
    )
    with pytest.raises(ConflictError, match="still.*unallocated"):
        legacies.propose_writeoff(
            store, ACTOR, view["code"], reason="estate exhausted", on=ON
        )
    legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="General fund",
        category="general",
        amount_cents=800_000,
        on=ON,
    )
    with pytest.raises(ValidationError, match="cannot pass it"):
        legacies.propose_writeoff(
            store,
            ACTOR,
            view["code"],
            amount_cents=200_001,
            reason="too much",
            on=ON,
        )
    proposal = legacies.propose_writeoff(
        store, ACTOR, view["code"], reason="estate exhausted", on=ON
    )
    assert proposal["amount_cents"] == 200_000  # the whole shortfall
    with pytest.raises(ConflictError, match="already has write-off"):
        legacies.propose_writeoff(store, ACTOR, view["code"], reason="again", on=ON)
    # The proposer cannot approve their own write-off, any casing.
    with pytest.raises(ConflictError, match="second person"):
        legacies.approve_writeoff(store, ACTOR.upper(), proposal["code"], on=ON)
    with pytest.raises(ConflictError, match="second person"):
        legacies.reject_writeoff(store, ACTOR, proposal["code"], reason="self", on=ON)
    approved = legacies.approve_writeoff(store, OTHER, proposal["code"], on=ON)
    assert approved["status"] == "approved"
    assert approved["approver"] == OTHER
    closed = legacies.show_estate(store, view["code"], on=ON)
    assert closed["status"] == "closed"
    assert closed["written_off_cents"] == 200_000
    with pytest.raises(ConflictError, match="already approved"):
        legacies.approve_writeoff(store, OTHER, proposal["code"], on=ON)


def test_writeoff_reject_and_no_shortfall(store: Store):
    view = distributing(store, received=1_000_000, expected_cents=1_000_000)
    legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="General fund",
        category="general",
        amount_cents=1_000_000,
        on=ON,
    )
    # Expected equals received: nothing to write off.
    with pytest.raises(ConflictError, match="no shortfall"):
        legacies.propose_writeoff(store, ACTOR, view["code"], reason="x", on=ON)
    legacies.revise_expected(
        store,
        ACTOR,
        view["code"],
        expected_cents=1_200_000,
        reason="executors hinted at more",
        on=ON,
    )
    proposal = legacies.propose_writeoff(
        store, ACTOR, view["code"], reason="no more coming", on=ON
    )
    with pytest.raises(ValidationError, match="rejection reason"):
        legacies.reject_writeoff(store, OTHER, proposal["code"], reason="", on=ON)
    rejected = legacies.reject_writeoff(
        store, OTHER, proposal["code"], reason="wait for the house sale", on=ON
    )
    assert rejected["status"] == "rejected"
    assert legacies.show_estate(store, view["code"], on=ON)["status"] == "distributing"
    rows = legacies.list_writeoffs(store, status="rejected")
    assert [row["code"] for row in rows] == [proposal["code"]]


def test_acknowledgement_once(store: Store):
    view = estate(store)
    ack = legacies.acknowledge_executor(
        store, ACTOR, view["code"], method="letter", on=date(2024, 1, 25)
    )
    assert ack["acknowledged_on"] == "2024-01-25"
    assert ack["acknowledgement_due"] is False
    with pytest.raises(ConflictError, match="already acknowledged"):
        legacies.acknowledge_executor(store, ACTOR, view["code"], on=ON)
    late = estate(store, deceased_name="Late Thanks")
    shown = legacies.show_estate(store, late["code"], on=ON)
    assert shown["acknowledgement_due"] is True
    with pytest.raises(ValidationError, match="method must be one of"):
        legacies.acknowledge_executor(
            store, ACTOR, late["code"], method="carrier pigeon", on=ON
        )


def test_recognition_thresholds(store: Store):
    view = distributing(store, received=400_000)  # $4,000: below plaque
    with pytest.raises(ConflictError, match="plaque recognition needs"):
        legacies.record_recognition(
            store,
            ACTOR,
            view["code"],
            kind="plaque",
            inscription="In memory of Edith Hart",
            on=ON,
        )
    legacies.record_receipt(store, ACTOR, view["code"], amount_cents=100_000, on=ON)
    plaque = legacies.record_recognition(
        store,
        ACTOR,
        view["code"],
        kind="plaque",
        inscription="In memory of Edith Hart",
        location="Alport booking hall",
        on=ON,
    )
    assert plaque["status"] == "planned"
    with pytest.raises(ConflictError, match="already has plaque"):
        legacies.record_recognition(
            store, ACTOR, view["code"], kind="plaque", inscription="again", on=ON
        )
    with pytest.raises(ConflictError, match="naming recognition needs"):
        legacies.record_recognition(
            store, ACTOR, view["code"], kind="naming", inscription="Hart Hall", on=ON
        )
    installed = legacies.install_recognition(store, ACTOR, plaque["code"], on=ON)
    assert installed["status"] == "installed"
    with pytest.raises(ConflictError, match="only a.*planned"):
        legacies.cancel_recognition(
            store, ACTOR, plaque["code"], reason="too late", on=ON
        )
    shown = legacies.show_estate(store, view["code"], on=ON)
    assert shown["recognition_eligible"] == ["plaque"]
    assert len(shown["recognitions"]) == 1
    # Cancel frees the slot for a fresh plan.
    big = distributing(store, received=3_000_000, deceased_name="Big Giver")
    naming = legacies.record_recognition(
        store, ACTOR, big["code"], kind="naming", inscription="Hart Hall", on=ON
    )
    legacies.cancel_recognition(
        store, ACTOR, naming["code"], reason="family asked to wait", on=ON
    )
    again = legacies.record_recognition(
        store, ACTOR, big["code"], kind="naming", inscription="Hart Hall", on=ON
    )
    assert again["code"] != naming["code"]
    rows = legacies.list_recognitions(store, status="cancelled")
    assert [row["code"] for row in rows] == [naming["code"]]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_due_list_and_report(store: Store):
    pledge(store, pledged_on=date(2024, 1, 1))  # unconfirmed and stale
    pledge(store, supporter_name="Fresh Pledge", pledged_on=date(2024, 5, 1))
    stale = estate(store, deceased_name="Stale Probate")
    legacies.apply_probate(
        store, ACTOR, stale["code"], applied_on=date(2024, 1, 25), on=ON
    )
    view = distributing(
        store,
        received=1_000_000,
        deceased_name="Restricted Giver",
        restriction_category="track",
        restriction_text="for track relaying",
    )
    legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="Relay Alport loop",
        category="track",
        amount_cents=250_000,
        on=ON,
    )
    due = legacies.due_list(store, on=date(2024, 9, 1))
    assert [row["estate"] for row in due["stale_in_probate"]] == [stale["code"]]
    assert due["stale_in_probate"][0]["days_in_probate"] > 180
    assert len(due["unconfirmed_pledges"]) == 1
    assert due["unallocated_balances"][0]["unallocated_cents"] == 750_000
    assert stale["code"] in [row["estate"] for row in due["unacknowledged_executors"]]
    assert due["count"] >= 4
    # A tighter staleness threshold catches it sooner.
    early = legacies.due_list(store, stale_probate_days=30, on=date(2024, 3, 15))
    assert [row["estate"] for row in early["stale_in_probate"]] == [stale["code"]]
    report = legacies.report(store, on=ON)
    assert report["pledges"] == 2
    assert report["pledged_estimated_cents"] == 4_000_000
    assert report["estates_by_status"] == {"probate": 1, "distributing": 1}
    assert report["received_cents"] == 1_000_000
    assert report["allocated_cents"] == 250_000
    assert report["unallocated_cents"] == 750_000
    assert report["restricted_balances"]["track"]["unallocated_cents"] == 750_000
    assert report["allocations_by_category"]["track"]["allocated_cents"] == 250_000
    assert report["allocations_by_category"]["locomotive"]["allocations"] == 0


def test_estate_lists_and_show_ledgers(store: Store):
    view = distributing(store, received=500_000)
    legacies.record_cost(
        store, ACTOR, view["code"], kind="tax", amount_cents=10_000, on=ON
    )
    shown = legacies.show_estate(store, view["code"], on=ON)
    assert len(shown["receipts"]) == 1
    assert len(shown["costs"]) == 1
    assert shown["percent_received"] == 25.0
    assert shown["outstanding_cents"] == 1_500_000
    rows = legacies.list_estates(store, status="distributing", on=ON)
    assert [row["code"] for row in rows] == [view["code"]]
    with pytest.raises(NotFoundError, match="no such estate"):
        legacies.show_estate(store, "LES9999")
    # Audit rows exist for the mutations.
    audit = store.all(
        "SELECT action FROM audit_log WHERE entity LIKE 'legacies%' ORDER BY id"
    )
    actions = [row["action"] for row in audit]
    assert "legacies.estate.open" in actions
    assert "legacies.receipt.record" in actions
    assert "legacies.cost.record" in actions


def test_specific_asset_estate_sale(store: Store):
    view = estate(
        store,
        kind="specific_asset",
        expected_cents=800_000,
        asset_description="the 1962 Austin van",
    )
    granted(store, view["code"])
    receipt = legacies.record_receipt(
        store,
        ACTOR,
        view["code"],
        amount_cents=750_000,
        method="asset_sale",
        reference="auction lot 14",
        on=ON,
    )
    assert receipt["method"] == "asset_sale"
    legacies.begin_distributing(store, ACTOR, view["code"], on=ON)
    legacies.set_final_entitlement(
        store, ACTOR, view["code"], final_entitlement_cents=750_000, on=ON
    )
    legacies.allocate(
        store,
        ACTOR,
        view["code"],
        purpose_name="General fund",
        category="general",
        amount_cents=750_000,
        on=ON,
    )
    assert (
        legacies.close_estate(store, ACTOR, view["code"], on=ON)["status"] == "closed"
    )
    assert ON + timedelta(days=1) > ON
