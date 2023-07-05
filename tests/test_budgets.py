from datetime import date

import pytest
from conftest import ACTOR
from test_crew import qualified

from whistlepost import budgets
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def draft(store: Store, reserve: int = 0) -> dict:
    qualified(store, "TR01", "station_master")
    return budgets.create_budget(
        store,
        ACTOR,
        title="2026 budget",
        period_from=date(2026, 1, 1),
        period_to=date(2026, 12, 31),
        reserve_cents=reserve,
    )


def approved(store: Store) -> dict:
    draft(store, reserve=20_000)
    budgets.add_line(
        store,
        ACTOR,
        "BUD0001",
        cost_centre="commercial",
        kind="income",
        name="Ticket sales",
        planned_cents=500_000,
    )
    view = budgets.add_line(
        store,
        ACTOR,
        "BUD0001",
        cost_centre="rolling_stock",
        kind="expenditure",
        name="Coal",
        planned_cents=120_000,
    )
    budgets.add_line(
        store,
        ACTOR,
        "BUD0001",
        cost_centre="infrastructure",
        kind="expenditure",
        name="Track materials",
        planned_cents=200_000,
    )
    assert view["line_id"] == 2
    return budgets.approve_budget(store, ACTOR, "BUD0001", approver_ref="TR01", on=ON)


def test_approval_refuses_unfunded_plan(line_store: Store) -> None:
    draft(line_store)
    with pytest.raises(ConflictError, match="no lines"):
        budgets.approve_budget(line_store, ACTOR, "BUD0001", approver_ref="TR01", on=ON)
    budgets.add_line(
        line_store,
        ACTOR,
        "BUD0001",
        cost_centre="commercial",
        kind="income",
        name="Tickets",
        planned_cents=100_000,
    )
    budgets.add_line(
        line_store,
        ACTOR,
        "BUD0001",
        cost_centre="operations",
        kind="expenditure",
        name="Everything",
        planned_cents=150_000,
    )
    with pytest.raises(ConflictError, match="exceeds planned income"):
        budgets.approve_budget(line_store, ACTOR, "BUD0001", approver_ref="TR01", on=ON)
    with pytest.raises(ConflictError, match="already covers"):
        budgets.create_budget(
            line_store,
            ACTOR,
            title="Overlap",
            period_from=date(2026, 6, 1),
            period_to=date(2027, 5, 31),
        )


def test_line_validation(line_store: Store) -> None:
    draft(line_store)
    with pytest.raises(ValidationError, match="cost centre"):
        budgets.add_line(
            line_store,
            ACTOR,
            "BUD0001",
            cost_centre="yachts",
            kind="income",
            name="X",
            planned_cents=1,
        )
    budgets.add_line(
        line_store,
        ACTOR,
        "BUD0001",
        cost_centre="museum",
        kind="income",
        name="Admissions",
        planned_cents=10_000,
    )
    with pytest.raises(ConflictError, match="already exists"):
        budgets.add_line(
            line_store,
            ACTOR,
            "BUD0001",
            cost_centre="museum",
            kind="income",
            name="admissions",
            planned_cents=5_000,
        )


def test_commitments_encumber_and_settle(line_store: Store) -> None:
    view = approved(line_store)
    assert view["planned_balance_cents"] == 180_000
    view = budgets.add_entry(
        line_store,
        ACTOR,
        "BUD0001",
        2,
        kind="commitment",
        entry_on=ON,
        description="Coal order",
        amount_cents=100_000,
        reference="PO-7",
    )
    entry_id = view["entry_id"]
    coal = [line for line in view["lines"] if line["name"] == "Coal"][0]
    assert coal["committed_cents"] == 100_000
    assert coal["remaining_cents"] == 20_000
    with pytest.raises(ConflictError, match="pass the planned"):
        budgets.add_entry(
            line_store,
            ACTOR,
            "BUD0001",
            2,
            kind="actual",
            entry_on=ON,
            description="More coal",
            amount_cents=20_001,
        )
    with pytest.raises(ConflictError, match="still open"):
        budgets.close_budget(line_store, ACTOR, "BUD0001")
    # Settling above the commitment eats the remaining headroom.
    view = budgets.settle_commitment(
        line_store, ACTOR, "BUD0001", entry_id, actual_cents=115_000, on=ON
    )
    coal = [line for line in view["lines"] if line["name"] == "Coal"][0]
    assert coal["actual_cents"] == 115_000
    assert coal["committed_cents"] == 0
    assert coal["used_percent"] == 95.8
    with pytest.raises(ConflictError, match="open commitment"):
        budgets.settle_commitment(
            line_store, ACTOR, "BUD0001", entry_id, actual_cents=1, on=ON
        )


def test_income_receipts_and_cancel_frees_room(line_store: Store) -> None:
    approved(line_store)
    with pytest.raises(ValidationError, match="receipts"):
        budgets.add_entry(
            line_store,
            ACTOR,
            "BUD0001",
            1,
            kind="commitment",
            entry_on=ON,
            description="Expected tickets",
            amount_cents=10_000,
        )
    view = budgets.add_entry(
        line_store,
        ACTOR,
        "BUD0001",
        1,
        kind="actual",
        entry_on=ON,
        description="June tickets",
        amount_cents=60_000,
    )
    assert view["actual_income_cents"] == 60_000
    view = budgets.add_entry(
        line_store,
        ACTOR,
        "BUD0001",
        3,
        kind="commitment",
        entry_on=ON,
        description="Rail order",
        amount_cents=200_000,
    )
    view = budgets.cancel_commitment(
        line_store, ACTOR, "BUD0001", view["entry_id"], note="Deferred"
    )
    track = [line for line in view["lines"] if line["id"] == 3][0]
    assert track["remaining_cents"] == 200_000
    with pytest.raises(ValidationError, match="outside the budget period"):
        budgets.add_entry(
            line_store,
            ACTOR,
            "BUD0001",
            3,
            kind="actual",
            entry_on=date(2027, 2, 1),
            description="Late",
            amount_cents=1,
        )


def test_revision_keeps_history_and_floor(line_store: Store) -> None:
    approved(line_store)
    budgets.add_entry(
        line_store,
        ACTOR,
        "BUD0001",
        2,
        kind="actual",
        entry_on=ON,
        description="Coal",
        amount_cents=110_000,
    )
    with pytest.raises(ConflictError, match="cut below"):
        budgets.revise_line(
            line_store,
            ACTOR,
            "BUD0001",
            2,
            planned_cents=100_000,
            reason="Saving",
            on=ON,
        )
    view = budgets.revise_line(
        line_store,
        ACTOR,
        "BUD0001",
        2,
        planned_cents=150_000,
        reason="Coal price rise",
        on=ON,
    )
    coal = [line for line in view["lines"] if line["id"] == 2][0]
    assert coal["planned_cents"] == 150_000
    assert coal["revisions"] == 1
    assert coal["remaining_cents"] == 40_000


def test_variance_report_and_close(line_store: Store) -> None:
    approved(line_store)
    budgets.add_entry(
        line_store,
        ACTOR,
        "BUD0001",
        2,
        kind="actual",
        entry_on=ON,
        description="Coal",
        amount_cents=115_000,
    )
    report = budgets.variance_report(line_store, "BUD0001", on=ON)
    assert report["by_cost_centre"]["rolling_stock"]["remaining_cents"] == 5_000
    assert report["lines_nearly_spent"][0]["name"] == "Coal"
    assert 40.0 < report["elapsed_percent"] < 45.0
    assert report["spend_vs_expected_cents"] < 0
    view = budgets.close_budget(line_store, ACTOR, "BUD0001", note="Year end")
    assert view["status"] == "closed"
    with pytest.raises(NotFoundError):
        budgets.show(line_store, "BUD9999")
    rows = budgets.list_budgets(line_store, status="closed", on=ON)
    assert [row["code"] for row in rows] == ["BUD0001"]
