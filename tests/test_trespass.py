"""Trespass: placement, actions, closure and hotspots."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, trespass
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 1)


def world(store: Store) -> None:
    crew.add_person(
        store, ACTOR, code="DRV", name="Dan Driver", joined_on=date(2020, 1, 1)
    )
    crew.add_person(
        store, ACTOR, code="PW", name="Pat Permanent-Way", joined_on=date(2019, 1, 1)
    )


def incident(store: Store, **overrides: object) -> dict:
    args: dict = {
        "kind": "trespass",
        "description": "Two walkers on the embankment by the footbridge",
        "reported_by_ref": "DRV",
        "section_ref": "S1",
        "on": ON,
    }
    args.update(overrides)
    return trespass.record_incident(store, ACTOR, **args)


def test_incident_is_placed_at_exactly_one_place(line_store: Store) -> None:
    world(line_store)
    view = incident(line_store, trains_affected=2, delay_minutes=25)
    assert view["code"] == "TRS0001"
    assert view["place"] == "section S1"
    assert view["delay_minutes"] == 25
    with pytest.raises(ValidationError, match="exactly one"):
        incident(line_store, station_ref="ALP")
    with pytest.raises(ValidationError, match="exactly one"):
        incident(line_store, section_ref=None)
    with pytest.raises(ValidationError, match="does not add up"):
        incident(line_store, delay_minutes=10)


def test_actions_gate_closure(line_store: Store) -> None:
    world(line_store)
    incident(line_store)
    action = trespass.add_action(
        line_store,
        ACTOR,
        "TRS0001",
        kind="fence_repair",
        title="Repair the gap by the footbridge",
        owner_ref="PW",
        due_on=date(2026, 6, 10),
        on=ON,
    )
    assert action["code"] == "TRA0001"
    with pytest.raises(ConflictError, match="planned action"):
        trespass.close_incident(line_store, ACTOR, "TRS0001", on=ON)
    trespass.complete_action(line_store, ACTOR, "TRA0001", on=date(2026, 6, 5))
    closed = trespass.close_incident(line_store, ACTOR, "TRS0001", on=ON)
    assert closed["status"] == "closed"
    assert closed["open_actions"] == 0
    with pytest.raises(ConflictError, match="open incident"):
        trespass.add_action(
            line_store,
            ACTOR,
            "TRS0001",
            kind="patrol",
            title="Patrol",
            owner_ref="PW",
            due_on=date(2026, 6, 20),
            on=ON,
        )


def test_no_further_action_needs_a_reason(line_store: Store) -> None:
    world(line_store)
    incident(line_store, kind="livestock", description="Sheep through a gate")
    with pytest.raises(ValidationError, match="no-further-action reason"):
        trespass.close_incident(
            line_store, ACTOR, "TRS0001", status="no_further_action", on=ON
        )
    closed = trespass.close_incident(
        line_store,
        ACTOR,
        "TRS0001",
        status="no_further_action",
        reason="Farmer repaired the gate the same day",
        on=ON,
    )
    assert closed["status"] == "no_further_action"


def test_report_hotspots_overdue_and_cost(line_store: Store) -> None:
    world(line_store)
    for _ in range(3):
        incident(line_store, trains_affected=1, delay_minutes=10)
    incident(
        line_store,
        kind="theft",
        section_ref=None,
        station_ref="ALP",
        description="Cable cut in the siding",
        police_ref="POL-123",
    )
    trespass.add_action(
        line_store,
        ACTOR,
        "TRS0001",
        kind="signage",
        title="No trespassing signs at the gap",
        owner_ref="PW",
        due_on=date(2026, 5, 20),
        on=ON,
    )
    report = trespass.trespass_report(line_store, on=ON)
    assert report["incidents_in_window"] == 4
    assert report["hotspots"] == [{"place": "section S1", "incidents": 3}]
    assert report["by_kind"] == {"trespass": 3, "theft": 1}
    assert report["trains_affected_in_window"] == 3
    assert report["delay_minutes_in_window"] == 30
    assert report["with_police_ref"] == 1
    assert [a["code"] for a in report["overdue_actions"]] == ["TRA0001"]
    # Outside the window the hotspot evidence ages away.
    later = trespass.trespass_report(line_store, on=date(2026, 12, 1))
    assert later["hotspots"] == []
    assert later["incidents_in_window"] == 0
