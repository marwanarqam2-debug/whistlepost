"""Station adoption: groups, tasks, inspections and reporting."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import adoption, crew
from whistlepost.errors import ConflictError
from whistlepost.store import Store

ON = date(2024, 6, 1)


def people(store: Store) -> None:
    crew.add_person(
        store, ACTOR, code="LEAD", name="Lena Lead", joined_on=date(2020, 1, 1)
    )
    crew.add_person(
        store, ACTOR, code="INSP", name="Ian Inspector", joined_on=date(2019, 1, 1)
    )


def group(store: Store) -> dict:
    return adoption.create_group(
        store,
        ACTOR,
        name="Friends of Bexhill Road",
        station_ref="BEX",
        lead_ref="LEAD",
        started_on=date(2024, 1, 1),
    )


def test_one_group_per_station_and_tasks(line_store: Store) -> None:
    people(line_store)
    view = group(line_store)
    assert view["code"] == "ADOPT0001"
    assert view["station"] == "BEX"
    with pytest.raises(ConflictError, match="already adopted"):
        group(line_store)
    task = adoption.add_task(
        line_store,
        ACTOR,
        "ADOPT0001",
        title="Spring planters",
        kind="planters",
        due_on=date(2024, 5, 1),
        on=ON,
    )
    assert task["overdue"] is True
    done = adoption.complete_task(
        line_store,
        ACTOR,
        task["code"],
        volunteers=6,
        volunteer_minutes=720,
        on=ON,
    )
    assert done["status"] == "done"
    view = adoption.list_groups(line_store, on=ON)[0]
    assert view["tasks_done"] == 1
    assert view["volunteer_minutes"] == 720
    assert view["volunteers"] == 6


def test_inspection_independence_and_ending(line_store: Store) -> None:
    people(line_store)
    group(line_store)
    with pytest.raises(ConflictError, match="own station"):
        adoption.record_inspection(
            line_store,
            ACTOR,
            "ADOPT0001",
            inspector_ref="LEAD",
            score=5,
            on=ON,
        )
    view = adoption.record_inspection(
        line_store,
        ACTOR,
        "ADOPT0001",
        inspector_ref="INSP",
        score=4,
        on=ON,
        notes="Beds tidy, posters fresh",
    )
    assert view["latest_inspection"]["score"] == 4
    task = adoption.add_task(
        line_store,
        ACTOR,
        "ADOPT0001",
        title="Paint the shelter",
        kind="painting",
        due_on=date(2024, 7, 1),
        on=ON,
    )
    with pytest.raises(ConflictError, match="planned task"):
        adoption.set_group_status(line_store, ACTOR, "ADOPT0001", "ended", on=ON)
    adoption.cancel_task(line_store, ACTOR, task["code"], on=ON)
    ended = adoption.set_group_status(line_store, ACTOR, "ADOPT0001", "ended", on=ON)
    assert ended["status"] == "ended"
    # The station can be adopted again once the group has ended.
    assert group(line_store)["code"] == "ADOPT0002"


def test_report_unadopted_overdue_and_stale(line_store: Store) -> None:
    people(line_store)
    group(line_store)
    adoption.add_task(
        line_store,
        ACTOR,
        "ADOPT0001",
        title="Litter pick",
        kind="litter",
        due_on=date(2024, 5, 15),
        on=ON,
    )
    report = adoption.adoption_report(line_store, on=ON)
    assert report["live_groups"] == 1
    assert report["unadopted_stations"] == ["ALP", "CIN"]
    assert [t["title"] for t in report["overdue_tasks"]] == ["Litter pick"]
    assert report["stale_inspections"] == ["ADOPT0001"]
    adoption.record_inspection(
        line_store,
        ACTOR,
        "ADOPT0001",
        inspector_ref="INSP",
        score=3,
        on=ON,
    )
    report = adoption.adoption_report(line_store, on=ON)
    assert report["stale_inspections"] == []
