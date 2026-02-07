"""Succession: depth verdicts, key people and plan lifecycle."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, succession
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 1)


def person(store: Store, code: str) -> None:
    crew.add_person(
        store, ACTOR, code=code, name=f"Person {code}", joined_on=date(2020, 1, 1)
    )


def grant(store: Store, code: str, role: str, expires: date) -> None:
    crew.grant_competency(
        store,
        ACTOR,
        code,
        role=role,
        assessed_on=date(2025, 1, 1),
        expires_on=expires,
    )


def seed(store: Store) -> None:
    for code in ("SIG", "DR1", "DR2", "DR3", "NEW", "OLD"):
        person(store, code)
    grant(store, "SIG", "signalman", date(2027, 1, 1))
    grant(store, "SIG", "shunter", date(2026, 7, 1))
    for code in ("DR1", "DR2", "DR3"):
        grant(store, code, "driver", date(2027, 6, 1))
    grant(store, "OLD", "guard", date(2026, 1, 1))  # expired


def test_depth_verdicts_and_key_people(store: Store) -> None:
    seed(store)
    report = succession.depth_report(store, on=ON)
    roles = {row["role"]: row for row in report["roles"]}
    assert roles["driver"]["verdict"] == "healthy"
    assert roles["driver"]["depth"] == 3
    assert roles["signalman"]["verdict"] == "critical"
    assert roles["signalman"]["sole_holder"] == "SIG"
    assert roles["guard"]["depth"] == 0
    assert roles["guard"]["expired_holders"] == 1
    assert roles["shunter"]["expiring_soon"] == [
        {"person": "SIG", "expires_on": "2026-07-01"}
    ]
    assert {"person": "SIG", "sole_holder_of": ["shunter", "signalman"]} in (
        report["key_people"]
    )
    assert "signalman" in report["uncovered"]


def test_plan_lifecycle_requires_competency(store: Store) -> None:
    seed(store)
    plan = succession.create_plan(
        store,
        ACTOR,
        role="signalman",
        candidate_ref="NEW",
        mentor_ref="SIG",
        target_on=date(2026, 12, 1),
        on=ON,
    )
    assert plan["code"] == "SUC0001"
    assert plan["status"] == "planned"
    report = succession.depth_report(store, on=ON)
    roles = {row["role"]: row for row in report["roles"]}
    assert roles["signalman"]["live_plans"] == 1
    assert roles["signalman"]["uncovered"] is False
    with pytest.raises(ConflictError, match="already has live plan"):
        succession.create_plan(
            store,
            ACTOR,
            role="signalman",
            candidate_ref="NEW",
            mentor_ref="SIG",
            target_on=date(2027, 1, 1),
            on=ON,
        )
    succession.set_plan_status(store, ACTOR, "SUC0001", "in_training", on=ON)
    with pytest.raises(ConflictError, match="does not hold"):
        succession.set_plan_status(store, ACTOR, "SUC0001", "ready", on=ON)
    grant(store, "NEW", "signalman", date(2028, 1, 1))
    ready = succession.set_plan_status(
        store, ACTOR, "SUC0001", "ready", on=date(2026, 11, 1)
    )
    assert ready["status"] == "ready"
    assert ready["closed_on"] == "2026-11-01"


def test_plan_validation(store: Store) -> None:
    seed(store)
    with pytest.raises(ConflictError, match="already holds"):
        succession.create_plan(
            store,
            ACTOR,
            role="driver",
            candidate_ref="DR1",
            mentor_ref="DR2",
            target_on=date(2026, 12, 1),
            on=ON,
        )
    with pytest.raises(ConflictError, match="does not hold"):
        succession.create_plan(
            store,
            ACTOR,
            role="signalman",
            candidate_ref="NEW",
            mentor_ref="DR1",
            target_on=date(2026, 12, 1),
            on=ON,
        )
    with pytest.raises(ValidationError, match="mentor themselves"):
        succession.create_plan(
            store,
            ACTOR,
            role="signalman",
            candidate_ref="NEW",
            mentor_ref="NEW",
            target_on=date(2026, 12, 1),
            on=ON,
        )
    with pytest.raises(ValidationError, match="in the future"):
        succession.create_plan(
            store,
            ACTOR,
            role="signalman",
            candidate_ref="NEW",
            mentor_ref="SIG",
            target_on=ON,
            on=ON,
        )


def test_report_overdue_plans(store: Store) -> None:
    seed(store)
    succession.create_plan(
        store,
        ACTOR,
        role="shunter",
        candidate_ref="NEW",
        mentor_ref="SIG",
        target_on=date(2026, 5, 1),
        on=date(2026, 1, 1),
    )
    report = succession.succession_report(store, on=ON)
    assert [p["code"] for p in report["overdue_plans"]] == ["SUC0001"]
    assert report["plans"][0]["role"] == "shunter"
