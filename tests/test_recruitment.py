"""Recruitment: campaigns, funnel rules, acceptance and reporting."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, recruitment
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

OPENS = date(2024, 3, 1)
CLOSES = date(2024, 4, 30)


def open_campaign(store: Store, *, target: int = 2) -> dict:
    campaign = recruitment.create_campaign(
        store,
        ACTOR,
        title="Spring signalmen",
        target_role="signalman",
        target_count=target,
        opens_on=OPENS,
        closes_on=CLOSES,
    )
    return recruitment.set_campaign_status(
        store, ACTOR, campaign["code"], "open", on=OPENS
    )


def apply(
    store: Store,
    campaign: str,
    name: str,
    *,
    source: str = "open_day",
    on: date = date(2024, 3, 5),
) -> dict:
    return recruitment.add_applicant(
        store,
        ACTOR,
        campaign_ref=campaign,
        name=name,
        contact=f"{name.split()[0].lower()}@example.org",
        source=source,
        applied_on=on,
    )


def walk(
    store: Store, code: str, stages: list[str], *, start: date = date(2024, 3, 10)
) -> dict:
    view = {}
    for offset, stage in enumerate(stages):
        view = recruitment.advance_applicant(
            store,
            ACTOR,
            code,
            stage,
            on=date.fromordinal(start.toordinal() + 7 * offset),
        )
    return view


def test_campaign_lifecycle_and_validation(store: Store) -> None:
    with pytest.raises(ValidationError):
        recruitment.create_campaign(
            store,
            ACTOR,
            title="Backwards",
            target_role="guard",
            target_count=1,
            opens_on=CLOSES,
            closes_on=OPENS,
        )
    with pytest.raises(ValidationError):
        recruitment.create_campaign(
            store,
            ACTOR,
            title="Nobody",
            target_role="guard",
            target_count=0,
            opens_on=OPENS,
            closes_on=CLOSES,
        )
    campaign = open_campaign(store)
    assert campaign["code"] == "RC0001"
    assert campaign["status"] == "open"
    assert campaign["places_left"] == 2
    assert [c["code"] for c in recruitment.list_campaigns(store, status="open")] == [
        "RC0001"
    ]


def test_applicant_window_and_duplicates(store: Store) -> None:
    draft = recruitment.create_campaign(
        store,
        ACTOR,
        title="Guards",
        target_role="guard",
        target_count=1,
        opens_on=OPENS,
        closes_on=CLOSES,
    )
    with pytest.raises(ConflictError, match="open campaign"):
        apply(store, draft["code"], "Ann Able")
    campaign = open_campaign(store)
    with pytest.raises(ConflictError, match="outside campaign"):
        apply(store, campaign["code"], "Ann Able", on=date(2024, 5, 1))
    ann = apply(store, campaign["code"], "Ann Able")
    assert ann["code"] == "APP0001"
    assert ann["stage"] == "applied"
    with pytest.raises(ConflictError, match="already applied"):
        apply(store, campaign["code"], "Ann Other")
    # A rejected applicant may apply again under the same contact.
    recruitment.advance_applicant(
        store,
        ACTOR,
        ann["code"],
        "rejected",
        on=date(2024, 3, 8),
        reason="no weekend availability",
    )
    again = apply(store, campaign["code"], "Ann Able", on=date(2024, 3, 20))
    assert again["code"] == "APP0002"


def test_funnel_rules_and_acceptance_joins_crew_book(store: Store) -> None:
    campaign = open_campaign(store)
    ann = apply(store, campaign["code"], "Ann Able")
    with pytest.raises(Exception, match="cannot go|already"):
        recruitment.advance_applicant(
            store, ACTOR, ann["code"], "trial", on=date(2024, 3, 6)
        )
    with pytest.raises(ValidationError, match="reason"):
        recruitment.advance_applicant(
            store, ACTOR, ann["code"], "rejected", on=date(2024, 3, 6)
        )
    walk(store, ann["code"], ["screened", "induction", "trial"])
    with pytest.raises(ValidationError, match="crew book"):
        recruitment.advance_applicant(
            store, ACTOR, ann["code"], "accepted", on=date(2024, 4, 1)
        )
    accepted = recruitment.advance_applicant(
        store,
        ACTOR,
        ann["code"],
        "accepted",
        on=date(2024, 4, 1),
        person_code_new="SG10",
    )
    assert accepted["stage"] == "accepted"
    assert accepted["person"] == "SG10"
    person = crew.show_person(store, "SG10")
    assert person["name"] == "Ann Able"
    assert person["joined_on"] == "2024-04-01"
    assert [h["to"] for h in accepted["history"]] == [
        "applied",
        "screened",
        "induction",
        "trial",
        "accepted",
    ]
    view = recruitment.show_campaign(store, campaign["code"])
    assert view["accepted"] == 1
    assert view["places_left"] == 1
    assert view["filled"] is False


def test_target_cap_waitlists_instead_of_over_recruiting(store: Store) -> None:
    campaign = open_campaign(store, target=1)
    first = apply(store, campaign["code"], "Ann Able")
    second = apply(store, campaign["code"], "Bob Baker", source="website")
    for applicant, code in ((first, "SG10"), (second, "SG11")):
        walk(store, applicant["code"], ["screened", "induction", "trial"])
        if code == "SG10":
            recruitment.advance_applicant(
                store,
                ACTOR,
                applicant["code"],
                "accepted",
                on=date(2024, 4, 1),
                person_code_new=code,
            )
    with pytest.raises(ConflictError, match="waitlist"):
        recruitment.advance_applicant(
            store,
            ACTOR,
            second["code"],
            "accepted",
            on=date(2024, 4, 2),
            person_code_new="SG11",
        )
    waitlisted = recruitment.advance_applicant(
        store, ACTOR, second["code"], "waitlisted", on=date(2024, 4, 2)
    )
    assert waitlisted["stage"] == "waitlisted"
    assert recruitment.show_campaign(store, campaign["code"])["filled"] is True


def test_close_refuses_undecided_unless_forced(store: Store) -> None:
    campaign = open_campaign(store)
    ann = apply(store, campaign["code"], "Ann Able")
    with pytest.raises(ConflictError, match="undecided"):
        recruitment.set_campaign_status(
            store, ACTOR, campaign["code"], "closed", on=date(2024, 5, 1)
        )
    closed = recruitment.set_campaign_status(
        store, ACTOR, campaign["code"], "closed", on=date(2024, 5, 1), force=True
    )
    assert closed["status"] == "closed"
    view = recruitment.show_applicant(store, ann["code"], on=date(2024, 5, 2))
    assert view["stage"] == "withdrawn"
    assert "closed" in (view["decision_reason"] or "")


def test_report_funnel_sources_and_stale(store: Store) -> None:
    campaign = open_campaign(store)
    ann = apply(store, campaign["code"], "Ann Able", source="open_day")
    bob = apply(store, campaign["code"], "Bob Baker", source="website")
    cat = apply(store, campaign["code"], "Cat Carr", source="open_day")
    walk(store, ann["code"], ["screened", "induction", "trial"])
    recruitment.advance_applicant(
        store,
        ACTOR,
        ann["code"],
        "accepted",
        on=date(2024, 4, 4),
        person_code_new="SG10",
    )
    recruitment.advance_applicant(
        store, ACTOR, bob["code"], "screened", on=date(2024, 3, 12)
    )
    recruitment.advance_applicant(
        store,
        ACTOR,
        cat["code"],
        "rejected",
        on=date(2024, 3, 9),
        reason="lives too far away",
    )
    report = recruitment.recruitment_report(
        store, campaign_ref=campaign["code"], on=date(2024, 4, 20)
    )
    assert report["applicants"] == 3
    funnel = {entry["stage"]: entry for entry in report["funnel"]}
    assert funnel["applied"]["reached"] == 3
    assert funnel["screened"]["reached"] == 2
    assert funnel["accepted"]["reached"] == 1
    assert funnel["accepted"]["conversion_from_previous"] == 100.0
    sources = {entry["source"]: entry for entry in report["by_source"]}
    assert sources["open_day"]["acceptance_rate"] == 50.0
    assert sources["website"]["accepted"] == 0
    assert report["median_days_to_accept"] == 30.0
    assert [s["code"] for s in report["stale"]] == [bob["code"]]
    assert report["rejected"] == 1
