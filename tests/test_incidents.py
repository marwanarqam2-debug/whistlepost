from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_steam

from whistlepost import crew, incidents, stock
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def _people(store: Store) -> None:
    crew.add_person(store, ACTOR, code="DRV1", name="Dana Driver")
    crew.add_person(store, ACTOR, code="GRD1", name="Gail Guard")


def test_report_rules_and_notifiable(line_store: Store) -> None:
    _people(line_store)
    with pytest.raises(ValidationError, match="at least major"):
        incidents.report_incident(
            line_store,
            ACTOR,
            kind="derailment",
            severity="minor",
            occurred_on=ON,
            title="Wheels off",
            on=ON,
        )
    with pytest.raises(ValidationError, match="in the future"):
        incidents.report_incident(
            line_store,
            ACTOR,
            kind="near_miss",
            severity="minor",
            occurred_on=date(2024, 6, 7),
            title="Tomorrow",
            on=ON,
        )
    view = incidents.report_incident(
        line_store,
        ACTOR,
        kind="spad",
        severity="major",
        occurred_on=ON,
        occurred_min=10 * 60 + 5,
        title="Passed signal S1 at danger",
        section="S1",
        reported_by="GRD1",
        immediate_action="Train stopped, signalman informed",
        on=ON,
    )
    assert view["code"] == "INC0001"
    assert view["notifiable"] is True
    assert view["people"][0]["role"] == "reporter"
    near = incidents.report_incident(
        line_store,
        ACTOR,
        kind="near_miss",
        severity="minor",
        occurred_on=ON,
        title="Trespasser seen near BEX",
        station="BEX",
        on=ON,
    )
    assert near["notifiable"] is False
    awaiting = incidents.list_incidents(line_store, awaiting_notification=True)
    assert [i["code"] for i in awaiting] == ["INC0001"]


def test_investigation_actions_and_close_guards(line_store: Store) -> None:
    _people(line_store)
    incidents.report_incident(
        line_store,
        ACTOR,
        kind="level_crossing",
        severity="serious",
        occurred_on=ON,
        title="Car on crossing at BEX",
        station="BEX",
        on=ON,
    )
    # Cannot close before notifying the regulator.
    with pytest.raises(ConflictError, match="notifiable"):
        incidents.close_incident(
            line_store, ACTOR, "INC0001", root_cause="Driver error", on=ON
        )
    incidents.notify_regulator(line_store, ACTOR, "INC0001", on=ON)
    with pytest.raises(ConflictError, match="already notified"):
        incidents.notify_regulator(line_store, ACTOR, "INC0001", on=ON)
    incidents.set_incident_status(line_store, ACTOR, "INC0001", "investigating")
    action = incidents.add_action(
        line_store,
        ACTOR,
        "INC0001",
        title="Fit crossing lights",
        due_on=date(2024, 7, 1),
        owner="DRV1",
    )
    view = incidents.show_incident(line_store, "INC0001")
    assert view["status"] == "actions_pending"
    assert view["open_actions"] == 1
    with pytest.raises(ConflictError, match="open action"):
        incidents.close_incident(
            line_store, ACTOR, "INC0001", root_cause="No lights", on=ON
        )
    overdue = incidents.list_actions(line_store, overdue_only=True, on=date(2024, 7, 2))
    assert [a["id"] for a in overdue] == [action["id"]]
    incidents.complete_action(
        line_store,
        ACTOR,
        action["id"],
        completion="Lights fitted",
        on=date(2024, 6, 20),
    )
    with pytest.raises(ValidationError, match="root cause"):
        incidents.close_incident(line_store, ACTOR, "INC0001", on=ON)
    view = incidents.close_incident(
        line_store,
        ACTOR,
        "INC0001",
        root_cause="Unlit crossing, road driver misjudged",
        on=date(2024, 6, 21),
    )
    assert view["status"] == "closed"
    assert view["closed_on"] == "2024-06-21"
    with pytest.raises(ConflictError, match="closed"):
        incidents.add_action(
            line_store, ACTOR, "INC0001", title="Late", due_on=date(2024, 8, 1)
        )


def test_people_and_defect_link(line_store: Store) -> None:
    _people(line_store)
    add_steam(line_store, "7802")
    stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    incidents.report_incident(
        line_store,
        ACTOR,
        kind="fire",
        severity="serious",
        occurred_on=ON,
        title="Lineside fire from ashpan",
        locomotive="7802",
        on=ON,
    )
    incidents.add_incident_person(
        line_store, ACTOR, "INC0001", person="DRV1", role="driver"
    )
    with pytest.raises(ConflictError, match="already recorded"):
        incidents.add_incident_person(
            line_store, ACTOR, "INC0001", person="DRV1", role="driver"
        )
    result = incidents.raise_defect(line_store, ACTOR, "INC0001", on=ON)
    assert result["defect"]["severity"] == "safety"  # serious -> safety
    assert result["defect"]["asset"] == "7802"
    # A safety defect grounds operational stock immediately.
    loco = stock.show_locomotive(line_store, "7802", on=ON)
    assert loco["status"] == "maintenance"


def test_minor_close_and_report(line_store: Store) -> None:
    incidents.report_incident(
        line_store,
        ACTOR,
        kind="near_miss",
        severity="minor",
        occurred_on=ON,
        title="Gate left open",
        station="ALP",
        on=ON,
    )
    incidents.report_incident(
        line_store,
        ACTOR,
        kind="trespass",
        severity="minor",
        occurred_on=ON,
        title="Walkers on the line",
        section="S2",
        on=ON,
    )
    # Minor, non-notifiable: closes straight from reported, no root cause.
    view = incidents.close_incident(line_store, ACTOR, "INC0001", on=date(2024, 6, 8))
    assert view["status"] == "closed"
    with pytest.raises(ConflictError, match="not notifiable"):
        incidents.notify_regulator(line_store, ACTOR, "INC0002", on=ON)
    report = incidents.incident_report(
        line_store, from_date=date(2024, 6, 1), to_date=date(2024, 6, 30), on=ON
    )
    assert report["total"] == 2
    assert report["near_misses"] == 1
    assert report["near_miss_share_percent"] == 50
    assert report["average_days_to_close"] == 2.0
    assert report["by_status"]["closed"] == 1
