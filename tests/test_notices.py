from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_tickets import setup_train
from test_trains import ON

from whistlepost import crew, notices
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

FROM = ON - timedelta(days=7)
TO = ON + timedelta(days=21)


def draft(store: Store, **kw: object) -> dict:
    args: dict = {
        "title": "Temporary speed restriction over Bexhill viaduct",
        "body": "15 km/h over the viaduct until the timbers are renewed.",
        "valid_from": FROM,
        "valid_to": TO,
        "category": "speed",
        "severity": "safety_critical",
        "section": "S1",
        "roles": ["driver", "guard"],
    }
    args.update(kw)
    return notices.create_notice(store, ACTOR, **args)  # type: ignore[arg-type]


def test_create_issue_acknowledge(line_store: Store) -> None:
    qualified(line_store, "DR01", "driver")
    qualified(line_store, "GD01", "guard")
    qualified(line_store, "SM01", "station_master")
    notice = draft(line_store)
    assert notice["code"] == "WON0001" and notice["status"] == "draft"
    with pytest.raises(ConflictError):  # drafts are not acknowledged
        notices.acknowledge_notice(
            line_store,
            ACTOR,
            notice_ref="WON0001",
            person_ref="DR01",
            on=ON,
        )
    issued = notices.issue_notice(line_store, ACTOR, notice_ref="WON0001", on=FROM)
    assert issued["status"] == "issued" and issued["audience"] == 2
    with pytest.raises(ValidationError):  # station master not addressed
        notices.acknowledge_notice(
            line_store,
            ACTOR,
            notice_ref="WON0001",
            person_ref="SM01",
            on=ON,
        )
    acked = notices.acknowledge_notice(
        line_store, ACTOR, notice_ref="WON0001", person_ref="DR01", on=ON
    )
    assert acked["acknowledged"] == 1 and acked["outstanding"] == 1
    with pytest.raises(ConflictError):  # twice is not more read
        notices.acknowledge_notice(
            line_store,
            ACTOR,
            notice_ref="WON0001",
            person_ref="DR01",
            on=ON,
        )
    shown = notices.show_notice(line_store, "WON0001", on=ON)
    assert [a["person"] for a in shown["acknowledgements"]] == ["DR01"]
    assert [p["person"] for p in shown["outstanding_people"]] == ["GD01"]
    missing = notices.outstanding_for_person(line_store, "GD01", on=ON)
    assert missing["count"] == 1
    assert notices.outstanding_for_person(line_store, "DR01", on=ON)["count"] == 0
    with pytest.raises(NotFoundError):
        notices.show_notice(line_store, "WON9999")


def test_unscoped_safety_notice_refused(line_store: Store) -> None:
    with pytest.raises(ValidationError):
        draft(line_store, section=None)
    with pytest.raises(ValidationError):  # unknown role
        draft(line_store, roles=["pilot"])
    with pytest.raises(ValidationError):  # backwards window
        draft(line_store, valid_from=TO, valid_to=FROM)
    general = draft(
        line_store,
        category="general",
        severity="info",
        section=None,
        roles=None,
        title="Gala weekend parking",
        body="Staff parking moves to the goods yard.",
    )
    assert general["applies_to_roles"] == []


def test_supersede_withdraws_old(line_store: Store) -> None:
    old = draft(line_store)
    notices.issue_notice(line_store, ACTOR, notice_ref=old["code"], on=FROM)
    new = draft(
        line_store,
        title="Viaduct restriction lifted to 25 km/h",
        body="Timbers partly renewed; 25 km/h until further notice.",
        supersedes=old["code"],
    )
    issued = notices.issue_notice(line_store, ACTOR, notice_ref=new["code"], on=ON)
    assert issued["superseded"] == old["code"]
    shown_old = notices.show_notice(line_store, old["code"], on=ON)
    assert shown_old["status"] == "withdrawn"
    assert shown_old["withdraw_reason"] == f"superseded by {new['code']}"
    with pytest.raises(ConflictError):  # withdrawn cannot be superseded
        draft(line_store, supersedes=old["code"])


def test_service_readiness_names_unread_crew(line_store: Store) -> None:
    setup_train(line_store)
    qualified(line_store, "DR01", "driver")
    qualified(line_store, "FM01", "fireman")
    qualified(line_store, "GD01", "guard")
    crew.assign_crew(
        line_store,
        ACTOR,
        service_ref="2A01",
        person_ref="DR01",
        role="driver",
        on=ON,
    )
    crew.assign_crew(
        line_store,
        ACTOR,
        service_ref="2A01",
        person_ref="FM01",
        role="fireman",
        on=ON,
    )
    crew.assign_crew(
        line_store,
        ACTOR,
        service_ref="2A01",
        person_ref="GD01",
        role="guard",
        on=ON,
    )
    notice = draft(line_store)  # S1, driver+guard, safety_critical
    notices.issue_notice(line_store, ACTOR, notice_ref=notice["code"], on=FROM)
    # An info notice and an off-route notice do not block readiness.
    info = draft(
        line_store,
        category="event",
        severity="info",
        section=None,
        roles=None,
        title="Gala",
        body="Extra trains Saturday.",
    )
    notices.issue_notice(line_store, ACTOR, notice_ref=info["code"], on=FROM)
    readiness = notices.service_readiness(line_store, "2A01", on=ON)
    assert readiness["ready"] is False
    assert readiness["sections"] == ["S1", "S2"]
    assert {(p["person"], p["notice"]) for p in readiness["problems"]} == {
        ("DR01", notice["code"]),
        ("GD01", notice["code"]),
    }  # fireman not addressed by this notice
    notices.acknowledge_notice(
        line_store,
        ACTOR,
        notice_ref=notice["code"],
        person_ref="DR01",
        on=ON,
    )
    notices.acknowledge_notice(
        line_store,
        ACTOR,
        notice_ref=notice["code"],
        person_ref="GD01",
        on=ON,
    )
    assert notices.service_readiness(line_store, "2A01", on=ON)["ready"]


def test_expire_and_withdraw(line_store: Store) -> None:
    qualified(line_store, "DR01", "driver")
    notice = draft(line_store, valid_to=ON)
    notices.issue_notice(line_store, ACTOR, notice_ref=notice["code"], on=FROM)
    with pytest.raises(ConflictError):  # outside validity
        notices.acknowledge_notice(
            line_store,
            ACTOR,
            notice_ref=notice["code"],
            person_ref="DR01",
            on=ON + timedelta(days=1),
        )
    expired = notices.expire_notices(line_store, ACTOR, on=ON + timedelta(days=1))
    assert expired["expired"] == [notice["code"]]
    assert notices.list_notices(line_store, live_on=ON, on=ON) == []
    other = draft(line_store, title="Second notice")
    withdrawn = notices.withdraw_notice(
        line_store,
        ACTOR,
        notice_ref=other["code"],
        reason="issued in error",
        on=ON,
    )
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(ConflictError):
        notices.withdraw_notice(
            line_store,
            ACTOR,
            notice_ref=other["code"],
            reason="again",
            on=ON,
        )
    with pytest.raises(ValidationError):
        notices.list_notices(line_store, status="pinned")


def test_report_counts_and_ack_pace(line_store: Store) -> None:
    qualified(line_store, "DR01", "driver")
    notice = draft(line_store)
    notices.issue_notice(line_store, ACTOR, notice_ref=notice["code"], on=FROM)
    notices.acknowledge_notice(
        line_store,
        ACTOR,
        notice_ref=notice["code"],
        person_ref="DR01",
        on=FROM + timedelta(days=2),
    )
    report = notices.notice_report(
        line_store, from_date=date(2024, 1, 1), to_date=date(2024, 12, 31)
    )
    assert report["notices"] == 1
    assert report["by_category"] == {"speed": 1}
    assert report["by_severity"] == {"safety_critical": 1}
    assert report["acknowledgements"] == 1
    assert report["average_ack_days"] == 2.0
    with pytest.raises(ValidationError):
        notices.notice_report(line_store, from_date=TO, to_date=FROM)
