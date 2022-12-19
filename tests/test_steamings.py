from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_stock import add_steam

from whistlepost import maintenance, steamings, stock
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_shed(store: Store) -> None:
    add_steam(store, name="Bradley Manor")
    stock.set_locomotive_status(store, ACTOR, "7802", "operational", on=ON)
    qualified(store, "DR01", "driver")
    qualified(store, "FM01", "fireman")
    qualified(store, "SM01", "station_master")


def light(store: Store, **kw: object) -> dict:
    args: dict = {
        "locomotive_ref": "7802",
        "driver_ref": "DR01",
        "fireman_ref": "FM01",
        "lit_up_min": 6 * 60,
        "on": ON,
    }
    args.update(kw)
    return steamings.light_up(store, ACTOR, **args)  # type: ignore[arg-type]


def test_no_washout_no_steaming(line_store: Store) -> None:
    setup_shed(line_store)
    check = steamings.check_steaming(line_store, "7802", on=ON)
    assert check["may_steam"] is False
    assert any("no washout" in p for p in check["problems"])
    with pytest.raises(ConflictError):
        light(line_store)
    washout = steamings.record_washout(
        line_store,
        ACTOR,
        locomotive_ref="7802",
        washed_by_ref="SM01",
        washed_on=date(2026, 6, 1),
    )
    assert washout["washout_overdue"] is False
    assert steamings.check_steaming(line_store, "7802", on=ON)["may_steam"]
    view = light(line_store)
    assert view["code"] == "STM0001"
    with pytest.raises(ConflictError):  # one steaming per day
        light(line_store)
    with pytest.raises(ConflictError):  # no washout while in steam
        steamings.record_washout(
            line_store,
            ACTOR,
            locomotive_ref="7802",
            washed_by_ref="SM01",
            washed_on=ON,
        )
    with pytest.raises(ValidationError):  # disposal runs forwards
        steamings.dispose(
            line_store,
            ACTOR,
            steaming_ref="STM0001",
            disposed_min=5 * 60,
            distance_m=1000,
            coal_kg=100,
            water_litres=1000,
        )
    with pytest.raises(ValidationError):  # miles need coal
        steamings.dispose(
            line_store,
            ACTOR,
            steaming_ref="STM0001",
            disposed_min=18 * 60,
            distance_m=16093,
            coal_kg=0,
            water_litres=9000,
        )
    disposed = steamings.dispose(
        line_store,
        ACTOR,
        steaming_ref="STM0001",
        disposed_min=18 * 60,
        distance_m=16093,
        coal_kg=500,
        water_litres=9000,
    )
    assert disposed["miles"] == 10.0
    assert disposed["coal_kg_per_mile"] == 50.0
    assert disposed["hours_in_steam"] == 12.0


def test_crew_and_fitness_rules(line_store: Store) -> None:
    setup_shed(line_store)
    steamings.record_washout(
        line_store,
        ACTOR,
        locomotive_ref="7802",
        washed_by_ref="SM01",
        washed_on=date(2026, 6, 1),
    )
    with pytest.raises(ValidationError):  # same person twice
        light(line_store, fireman_ref="DR01")
    with pytest.raises(ConflictError):  # station master is not a driver
        light(line_store, driver_ref="SM01")
    maintenance.report_defect(
        line_store,
        ACTOR,
        locomotive="7802",
        title="cracked spring",
        severity="safety",
        reported_on=ON,
    )
    check = steamings.check_steaming(line_store, "7802", on=ON)
    assert check["may_steam"] is False
    assert any("cracked spring" in p for p in check["problems"])


def test_washout_cycle_limits(line_store: Store) -> None:
    setup_shed(line_store)
    steamings.record_washout(
        line_store,
        ACTOR,
        locomotive_ref="7802",
        washed_by_ref="SM01",
        washed_on=date(2026, 1, 1),
    )
    # Calendar limit: 42 days after 1 Jan is 12 Feb; 13 Feb is over.
    check = steamings.check_steaming(line_store, "7802", on=date(2026, 2, 13))
    assert check["washout_overdue"] is True
    due = steamings.washouts_due(line_store, on=date(2026, 2, 13))
    assert [d["locomotive"] for d in due] == ["7802"]
    deadline = steamings.next_washout_deadline(line_store, "7802", on=date(2026, 1, 2))
    assert deadline["calendar_deadline"] == "2026-02-12"
    # Steaming-days limit: 28 steamings since a washout stops the 29th.
    steamings.record_washout(
        line_store,
        ACTOR,
        locomotive_ref="7802",
        washed_by_ref="SM01",
        washed_on=date(2026, 3, 1),
    )
    for i in range(28):
        day = date(2026, 3, 2) + timedelta(days=i)
        view = light(line_store, on=day)
        steamings.dispose(
            line_store,
            ACTOR,
            steaming_ref=view["code"],
            disposed_min=18 * 60,
            distance_m=16093,
            coal_kg=500,
            water_litres=9000,
        )
    with pytest.raises(ConflictError, match="washout overdue"):
        light(line_store, on=date(2026, 3, 30))
    report = steamings.steamings_report(
        line_store, from_date=date(2026, 1, 1), to_date=date(2026, 12, 31)
    )
    assert report["disposed"] == 28
    assert report["coal_kg"] == 28 * 500
    assert report["washouts"] == 2
    assert report["by_locomotive"][0]["coal_kg_per_mile"] == 50.0
    assert len(steamings.list_steamings(line_store, status="disposed")) == 28
