from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_carriage, add_steam

from whistlepost import appeals, overhauls, stock
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_fleet(store: Store) -> None:
    add_steam(store, name="Bradley Manor")
    stock.set_locomotive_status(store, ACTOR, "7802", "operational", on=ON)
    add_carriage(store)


def project(store: Store, **kw: object) -> dict:
    args: dict = {
        "title": "Ten-year boiler overhaul",
        "kind": "boiler",
        "budget_cents": 4_500_000,
        "locomotive_ref": "7802",
        "target_date": date(2027, 3, 31),
    }
    args.update(kw)
    return overhauls.create_project(store, ACTOR, **args)  # type: ignore[arg-type]


def test_project_lifecycle_and_progress(line_store: Store) -> None:
    setup_fleet(line_store)
    view = project(line_store)
    assert view["code"] == "OVP0001"
    assert view["status"] == "planned"
    overhauls.add_milestone(
        line_store, ACTOR, "OVP0001", title="Boiler out", weight_percent=40
    )
    overhauls.add_milestone(
        line_store, ACTOR, "OVP0001", title="Tubes fitted", weight_percent=40
    )
    view = overhauls.add_milestone(
        line_store, ACTOR, "OVP0001", title="Steam test", weight_percent=20
    )
    assert view["progress_percent"] == 0.0
    with pytest.raises(ValidationError):  # weights pass 100
        overhauls.add_milestone(
            line_store, ACTOR, "OVP0001", title="Paint", weight_percent=1
        )
    with pytest.raises(ConflictError):  # costs before work is live
        overhauls.add_cost(
            line_store,
            ACTOR,
            "OVP0001",
            category="materials",
            description="tubes",
            amount_cents=1000,
        )
    view = overhauls.set_project_status(line_store, ACTOR, "OVP0001", "active", on=ON)
    assert view["started_on"] == ON.isoformat()
    assert stock.show_locomotive(line_store, "7802", on=ON)["status"] == (
        "maintenance"
    )
    first = view["milestone_list"][0]["id"]
    view = overhauls.set_milestone_status(line_store, ACTOR, first, "done", on=ON)
    assert view["progress_percent"] == 40.0
    with pytest.raises(ConflictError):  # pending milestones block completion
        overhauls.set_project_status(line_store, ACTOR, "OVP0001", "completed", on=ON)
    second, third = view["milestone_list"][1]["id"], view["milestone_list"][2]["id"]
    overhauls.set_milestone_status(line_store, ACTOR, second, "done", on=ON)
    with pytest.raises(ValidationError):  # waiver needs a reason
        overhauls.set_milestone_status(line_store, ACTOR, third, "waived", on=ON)
    view = overhauls.set_milestone_status(
        line_store, ACTOR, third, "waived", on=ON, notes="inspector signed at tubes"
    )
    assert view["progress_percent"] == 100.0
    view = overhauls.set_project_status(
        line_store, ACTOR, "OVP0001", "completed", on=date(2027, 2, 1)
    )
    assert view["status"] == "completed"
    assert stock.show_locomotive(line_store, "7802", on=ON)["status"] == "stored"


def test_costs_budget_and_overrun(line_store: Store) -> None:
    setup_fleet(line_store)
    project(line_store, budget_cents=100_000)
    overhauls.set_project_status(line_store, ACTOR, "OVP0001", "active", on=ON)
    view = overhauls.add_cost(
        line_store,
        ACTOR,
        "OVP0001",
        category="contractors",
        description="boiler shop week 1",
        amount_cents=60_000,
        spent_on=ON,
    )
    assert view["spent_percent"] == 60.0
    assert view["over_budget"] is False
    view = overhauls.add_cost(
        line_store,
        ACTOR,
        "OVP0001",
        category="materials",
        description="new tubes",
        amount_cents=55_000,
        spent_on=ON,
    )
    assert view["over_budget"] is True
    assert view["remaining_cents"] == -15_000
    report = overhauls.overhauls_report(line_store, on=date(2027, 4, 1))
    assert report["over_budget"] == ["OVP0001"]
    assert report["past_target"] == ["OVP0001"]
    assert report["live_spent_cents"] == 115_000
    with pytest.raises(ValidationError):
        overhauls.add_cost(
            line_store,
            ACTOR,
            "OVP0001",
            category="bribes",
            description="no",
            amount_cents=1,
        )


def test_one_active_project_per_asset(line_store: Store) -> None:
    setup_fleet(line_store)
    project(line_store)
    project(line_store, title="Cosmetic repaint", kind="cosmetic")
    overhauls.set_project_status(line_store, ACTOR, "OVP0001", "active", on=ON)
    with pytest.raises(ConflictError):
        overhauls.set_project_status(line_store, ACTOR, "OVP0002", "active", on=ON)
    overhauls.set_project_status(line_store, ACTOR, "OVP0001", "on_hold", on=ON)
    view = overhauls.set_project_status(line_store, ACTOR, "OVP0002", "active", on=ON)
    assert view["status"] == "active"
    with pytest.raises(ValidationError):  # cancel needs a reason
        overhauls.set_project_status(line_store, ACTOR, "OVP0001", "cancelled", on=ON)
    view = overhauls.set_project_status(
        line_store, ACTOR, "OVP0001", "cancelled", on=ON, reason="money ran out"
    )
    assert view["cancel_reason"] == "money ran out"


def test_appeal_funding_gap(line_store: Store) -> None:
    setup_fleet(line_store)
    appeals.create_appeal(
        line_store,
        ACTOR,
        code="BOILER",
        title="Boiler appeal",
        purpose="locomotive",
        target_cents=4_500_000,
        opens_on=date(2026, 1, 1),
        closes_on=date(2027, 1, 1),
    )
    appeals.open_appeal(line_store, ACTOR, appeal_ref="BOILER", on=date(2026, 1, 2))
    pledge = appeals.pledge(
        line_store,
        ACTOR,
        appeal_ref="BOILER",
        donor_name="D. Donor",
        amount_cents=500_000,
        pledged_on=ON,
    )
    appeals.pay_pledge(
        line_store,
        ACTOR,
        pledge_ref=pledge["code"],
        amount_cents=500_000,
        method="transfer",
        paid_on=ON,
    )
    view = project(line_store, appeal_ref="BOILER")
    assert view["funded_cents"] == 500_000
    assert view["funding_gap_cents"] == -500_000
    overhauls.set_project_status(line_store, ACTOR, "OVP0001", "active", on=ON)
    view = overhauls.add_cost(
        line_store,
        ACTOR,
        "OVP0001",
        category="inspection",
        description="boiler inspector",
        amount_cents=700_000,
        spent_on=ON,
    )
    assert view["funding_gap_cents"] == 200_000


def test_validation(line_store: Store) -> None:
    setup_fleet(line_store)
    with pytest.raises(ValidationError):  # boiler job on a carriage
        project(line_store, locomotive_ref=None, vehicle_ref="M123")
    with pytest.raises(ValidationError):
        project(line_store, kind="warp")
    with pytest.raises(ValidationError):
        project(line_store, vehicle_ref="M123")
    stock.set_vehicle_status(line_store, ACTOR, "M123", "withdrawn", on=ON)
    with pytest.raises(ConflictError):
        project(
            line_store, locomotive_ref=None, vehicle_ref="M123", kind="general"
        )
    assert overhauls.list_projects(line_store) == []
    with pytest.raises(ValidationError):
        overhauls.list_projects(line_store, status="scrapped")
