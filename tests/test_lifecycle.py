"""Lifecycle: period cost folding and the overhaul sinking fund."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_steam
from test_trains import plan, ready_passenger

from whistlepost import fuel, lifecycle, maintenance, overhauls, trains
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

FROM = date(2026, 6, 1)
TO = date(2026, 6, 30)


def test_fund_pace_contributions_and_close_rules(line_store: Store) -> None:
    add_steam(line_store)
    fund = lifecycle.create_fund(
        line_store,
        ACTOR,
        locomotive_ref="7802",
        target_cents=12_000_00,
        cycle_start_on=date(2026, 1, 1),
        interval_months=12,
    )
    assert fund["code"] == "FND0001"
    assert fund["cycle_end_on"] == "2027-01-01"
    assert fund["balance_cents"] == 0
    with pytest.raises(ConflictError, match="already has active fund"):
        lifecycle.create_fund(
            line_store,
            ACTOR,
            locomotive_ref="7802",
            target_cents=100,
            cycle_start_on=date(2026, 1, 1),
            interval_months=12,
        )
    view = lifecycle.contribute(
        line_store,
        ACTOR,
        "FND0001",
        amount_cents=3_000_00,
        on=date(2026, 4, 1),
        note="Q1 transfer",
    )
    assert view["balance_cents"] == 3_000_00
    assert view["funded_percent"] == 25.0
    # A quarter into the cycle with a quarter of the target: on pace.
    assert view["pace"] in ("ahead", "on_track")
    behind = lifecycle.show_fund(line_store, "FND0001", on=date(2026, 10, 1))
    assert behind["pace"] == "behind"
    assert behind["expected_cents"] > 8_000_00
    assert behind["monthly_needed_cents"] > 0
    with pytest.raises(ValidationError, match="before fund"):
        lifecycle.contribute(
            line_store,
            ACTOR,
            "FND0001",
            amount_cents=100,
            on=date(2025, 12, 1),
        )
    with pytest.raises(ConflictError, match="still holds"):
        lifecycle.close_fund(
            line_store,
            ACTOR,
            "FND0001",
            on=date(2026, 10, 1),
            reason="Cycle done",
        )


def test_release_pays_only_real_spend_on_same_engine(
    line_store: Store,
) -> None:
    add_steam(line_store)
    add_steam(line_store, "7803")
    lifecycle.create_fund(
        line_store,
        ACTOR,
        locomotive_ref="7802",
        target_cents=50_000_00,
        cycle_start_on=date(2026, 1, 1),
        interval_months=60,
    )
    lifecycle.contribute(
        line_store,
        ACTOR,
        "FND0001",
        amount_cents=10_000_00,
        on=date(2026, 2, 1),
    )
    project = overhauls.create_project(
        line_store,
        ACTOR,
        title="Boiler overhaul",
        kind="boiler",
        budget_cents=40_000_00,
        locomotive_ref="7802",
    )
    with pytest.raises(ConflictError, match="planned"):
        lifecycle.release(
            line_store,
            ACTOR,
            "FND0001",
            amount_cents=100_00,
            project_ref=project["code"],
            on=date(2026, 3, 1),
        )
    overhauls.set_project_status(
        line_store, ACTOR, project["code"], "active", on=date(2026, 3, 1)
    )
    overhauls.add_cost(
        line_store,
        ACTOR,
        project["code"],
        category="materials",
        description="Boiler tubes",
        amount_cents=4_000_00,
        spent_on=date(2026, 3, 15),
    )
    with pytest.raises(ConflictError, match="has not happened"):
        lifecycle.release(
            line_store,
            ACTOR,
            "FND0001",
            amount_cents=4_000_01,
            project_ref=project["code"],
            on=date(2026, 3, 20),
        )
    other = overhauls.create_project(
        line_store,
        ACTOR,
        title="General overhaul",
        kind="general",
        budget_cents=40_000_00,
        locomotive_ref="7803",
    )
    overhauls.set_project_status(
        line_store, ACTOR, other["code"], "active", on=date(2026, 3, 1)
    )
    with pytest.raises(ConflictError, match="not an overhaul of"):
        lifecycle.release(
            line_store,
            ACTOR,
            "FND0001",
            amount_cents=100_00,
            project_ref=other["code"],
            on=date(2026, 3, 20),
        )
    view = lifecycle.release(
        line_store,
        ACTOR,
        "FND0001",
        amount_cents=4_000_00,
        project_ref=project["code"],
        on=date(2026, 3, 20),
    )
    assert view["balance_cents"] == 6_000_00
    assert view["released_cents"] == 4_000_00
    assert view["movements"][-1]["project"] == project["code"]
    with pytest.raises(ConflictError, match="exceeds fund"):
        lifecycle.release(
            line_store,
            ACTOR,
            "FND0001",
            amount_cents=6_000_01,
            project_ref=project["code"],
            on=date(2026, 3, 21),
        )


def test_period_cost_folds_every_book(line_store: Store) -> None:
    ready_passenger(line_store)
    service = plan(line_store)
    trains.set_service_status(line_store, ACTOR, service["id"], "confirmed")
    trains.set_service_status(line_store, ACTOR, service["id"], "completed")
    fuel.configure_stock(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        capacity=100_000,
        opening_quantity=10_000,
        unit_cost_cents=30,
    )
    fuel.record_issue(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        quantity=800,
        locomotive="7802",
        on=date(2026, 6, 6),
    )
    job = maintenance.create_job(
        line_store,
        ACTOR,
        title="Annual exam",
        kind="exam",
        scheduled_on=date(2026, 6, 10),
        locomotive="7802",
        cost_cents=1_200_00,
    )
    maintenance.set_job_status(
        line_store, ACTOR, job["id"], "in_progress", on=date(2026, 6, 10)
    )
    maintenance.set_job_status(
        line_store,
        ACTOR,
        job["id"],
        "completed",
        on=date(2026, 6, 12),
        next_exam_due=date(2027, 6, 12),
    )
    view = lifecycle.locomotive_cost(line_store, "7802", from_date=FROM, to_date=TO)
    assert view["fuel_cents"] == 800 * 30
    assert view["fuel_by_commodity"]["coal"]["quantity"] == 800
    assert view["workshop_cents"] == 1_200_00
    assert view["workshop_jobs"] == 1
    assert view["total_cents"] == 800 * 30 + 1_200_00
    assert view["services"] == 1
    assert view["service_distance_m"] == 11_800
    assert view["cost_per_km_cents"] == pytest.approx(
        round(view["total_cents"] * 1000 / 11_800, 1)
    )
    empty = lifecycle.locomotive_cost(
        line_store,
        "7802",
        from_date=date(2025, 1, 1),
        to_date=date(2025, 1, 31),
    )
    assert empty["total_cents"] == 0
    assert empty["cost_per_km_cents"] is None
    with pytest.raises(ValidationError, match="before its start"):
        lifecycle.locomotive_cost(line_store, "7802", from_date=TO, to_date=FROM)


def test_report_league_table_and_behind_funds(line_store: Store) -> None:
    add_steam(line_store)
    add_steam(line_store, "7803")
    lifecycle.create_fund(
        line_store,
        ACTOR,
        locomotive_ref="7803",
        target_cents=12_000_00,
        cycle_start_on=date(2026, 1, 1),
        interval_months=12,
    )
    fuel.configure_stock(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        capacity=100_000,
        opening_quantity=10_000,
        unit_cost_cents=30,
    )
    fuel.record_issue(
        line_store,
        ACTOR,
        station="ALP",
        commodity="coal",
        quantity=500,
        locomotive="7802",
        on=date(2026, 6, 6),
    )
    report = lifecycle.lifecycle_report(
        line_store, from_date=FROM, to_date=TO, on=date(2026, 10, 1)
    )
    assert report["locomotives"][0]["locomotive"] == "7802"
    assert report["total_cents"] == 500 * 30
    assert [f["code"] for f in report["funds_behind"]] == ["FND0001"]
    assert report["fund_balance_cents"] == 0
