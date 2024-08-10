"""Rule book amendments: bound roles, acknowledgements, supersession."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, rulebook
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 1)


def world(store: Store) -> None:
    for code, name, role, expires in (
        ("DRV1", "Dan Driver", "driver", date(2025, 1, 1)),
        ("DRV2", "Dee Driver", "driver", date(2025, 1, 1)),
        ("GRD1", "Gwen Guard", "guard", date(2025, 1, 1)),
        ("OLD1", "Ollie Lapsed", "driver", date(2024, 1, 1)),
        ("SHOP", "Sue Shop", "ticket_inspector", date(2025, 1, 1)),
    ):
        crew.add_person(store, ACTOR, code=code, name=name, joined_on=date(2020, 1, 1))
        crew.grant_competency(
            store,
            ACTOR,
            code,
            role=role,
            assessed_on=date(2023, 1, 1),
            expires_on=expires,
        )


def draft(store: Store, **overrides: object) -> dict:
    args: dict = {
        "title": "Token exchange at Bexhill Road",
        "section": "3.4",
        "summary": "The driver stops at the token instrument, not the box.",
        "roles": ["driver", "guard"],
        "on": ON,
    }
    args.update(overrides)
    return rulebook.create_amendment(store, ACTOR, **args)


def issued(store: Store) -> dict:
    draft(store)
    return rulebook.issue_amendment(
        store, ACTOR, "RULE0001", effective_on=date(2024, 6, 15), on=ON
    )


def test_outstanding_is_derived_from_live_competencies(
    line_store: Store,
) -> None:
    world(line_store)
    view = issued(line_store)
    # The lapsed driver and the ticket inspector are not bound.
    assert view["bound_people"] == 3
    assert view["outstanding"] == ["DRV1", "DRV2", "GRD1"]
    view = rulebook.acknowledge(
        line_store, ACTOR, "RULE0001", person_ref="DRV1", on=date(2024, 6, 2)
    )
    assert view["acknowledged"] == 1
    assert view["outstanding"] == ["DRV2", "GRD1"]
    assert view["acknowledgements"][0]["late"] is False


def test_unbound_or_lapsed_people_cannot_acknowledge(
    line_store: Store,
) -> None:
    world(line_store)
    issued(line_store)
    with pytest.raises(ConflictError, match="does not bind them"):
        rulebook.acknowledge(line_store, ACTOR, "RULE0001", person_ref="SHOP", on=ON)
    with pytest.raises(ConflictError, match="does not bind them"):
        rulebook.acknowledge(line_store, ACTOR, "RULE0001", person_ref="OLD1", on=ON)
    rulebook.acknowledge(line_store, ACTOR, "RULE0001", person_ref="GRD1", on=ON)
    with pytest.raises(ConflictError, match="already acknowledged"):
        rulebook.acknowledge(line_store, ACTOR, "RULE0001", person_ref="GRD1", on=ON)


def test_newly_qualified_driver_joins_the_outstanding_list(
    line_store: Store,
) -> None:
    world(line_store)
    issued(line_store)
    for code in ("DRV1", "DRV2", "GRD1"):
        rulebook.acknowledge(line_store, ACTOR, "RULE0001", person_ref=code, on=ON)
    assert rulebook.show_amendment(line_store, "RULE0001", on=ON)["outstanding"] == []
    crew.add_person(
        line_store, ACTOR, code="DRV3", name="New Driver", joined_on=date(2024, 6, 1)
    )
    crew.grant_competency(
        line_store,
        ACTOR,
        "DRV3",
        role="driver",
        assessed_on=ON,
        expires_on=date(2025, 6, 1),
    )
    view = rulebook.show_amendment(line_store, "RULE0001", on=ON)
    assert view["outstanding"] == ["DRV3"]


def test_issue_needs_a_future_effective_date(line_store: Store) -> None:
    world(line_store)
    draft(line_store)
    with pytest.raises(ValidationError, match="before it is issued"):
        rulebook.issue_amendment(
            line_store, ACTOR, "RULE0001", effective_on=date(2024, 5, 1), on=ON
        )
    with pytest.raises(ConflictError, match="only an issued amendment"):
        rulebook.acknowledge(line_store, ACTOR, "RULE0001", person_ref="DRV1", on=ON)


def test_acknowledged_amendment_is_superseded_not_withdrawn(
    line_store: Store,
) -> None:
    world(line_store)
    issued(line_store)
    rulebook.acknowledge(line_store, ACTOR, "RULE0001", person_ref="DRV1", on=ON)
    with pytest.raises(ConflictError, match="superseded, never quietly"):
        rulebook.withdraw_amendment(line_store, ACTOR, "RULE0001", on=ON)
    replacement = draft(
        line_store,
        title="Token exchange, revised",
        supersedes_ref="RULE0001",
    )
    assert replacement["supersedes"] == "RULE0001"
    rulebook.issue_amendment(
        line_store,
        ACTOR,
        replacement["code"],
        effective_on=date(2024, 7, 1),
        on=ON,
    )
    assert (
        rulebook.show_amendment(line_store, "RULE0001", on=ON)["status"] == "superseded"
    )


def test_late_acknowledgement_is_flagged(line_store: Store) -> None:
    world(line_store)
    issued(line_store)
    view = rulebook.acknowledge(
        line_store,
        ACTOR,
        "RULE0001",
        person_ref="DRV2",
        method="briefed",
        on=date(2024, 6, 20),
    )
    assert view["acknowledgements"][0]["late"] is True
    assert view["in_force"] is True


def test_report_in_force_gaps_and_effective_soon(line_store: Store) -> None:
    world(line_store)
    issued(line_store)
    draft(line_store, title="Shunting limit", section="5.1")
    report = rulebook.rulebook_report(line_store, on=date(2024, 6, 10))
    assert report["drafts"] == ["RULE0002"]
    assert report["in_force_with_outstanding"] == []
    assert [a["code"] for a in report["effective_soon"]] == ["RULE0001"]
    # Once effective with people outstanding, it is an in-force gap.
    report = rulebook.rulebook_report(line_store, on=date(2024, 6, 16))
    gaps = report["in_force_with_outstanding"]
    assert gaps[0]["code"] == "RULE0001"
    assert gaps[0]["outstanding"] == ["DRV1", "DRV2", "GRD1"]
    for code in ("DRV1", "DRV2", "GRD1"):
        rulebook.acknowledge(
            line_store, ACTOR, "RULE0001", person_ref=code, on=date(2024, 6, 16)
        )
    report = rulebook.rulebook_report(line_store, on=date(2024, 6, 16))
    assert report["fully_acknowledged"] == ["RULE0001"]


def test_amendment_must_bind_a_role(line_store: Store) -> None:
    world(line_store)
    with pytest.raises(ValidationError, match="at least one"):
        draft(line_store, roles=[])
