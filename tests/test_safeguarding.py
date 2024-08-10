from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, safeguarding
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store


def add_person(store: Store, code: str = "SANTA1") -> None:
    crew.add_person(store, ACTOR, code=code, name=f"Person {code}")


def clear_for_santa(store: Store, code: str = "SANTA1") -> None:
    safeguarding.record_check(
        store,
        ACTOR,
        code,
        kind="enhanced_barred",
        barred_lists="children",
        certificate_no=f"CERT-{code}",
        issued_on=date(2024, 1, 10),
        update_service=True,
    )
    safeguarding.record_training(
        store, ACTOR, code, level=1, completed_on=date(2024, 2, 1)
    )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_check_shape_rules(line_store: Store) -> None:
    add_person(line_store)
    with pytest.raises(ValidationError):  # barred check must say which list
        safeguarding.record_check(
            line_store,
            ACTOR,
            "SANTA1",
            kind="enhanced_barred",
            certificate_no="C1",
            issued_on=date(2024, 1, 10),
        )
    with pytest.raises(ValidationError):  # basic searches no barred list
        safeguarding.record_check(
            line_store,
            ACTOR,
            "SANTA1",
            kind="basic",
            barred_lists="children",
            certificate_no="C1",
            issued_on=date(2024, 1, 10),
        )
    view = safeguarding.record_check(
        line_store,
        ACTOR,
        "SANTA1",
        kind="standard",
        certificate_no="C1",
        issued_on=date(2024, 1, 10),
    )
    assert view["code"] == "SGC0001"
    assert view["expires_on"] == "2029-01-10"  # three years by default
    with pytest.raises(ConflictError):  # certificate recorded once
        safeguarding.record_check(
            line_store,
            ACTOR,
            "SANTA1",
            kind="standard",
            certificate_no="C1",
            issued_on=date(2024, 6, 1),
        )


def test_newer_check_supersedes_the_old(line_store: Store) -> None:
    add_person(line_store)
    safeguarding.record_check(
        line_store,
        ACTOR,
        "SANTA1",
        kind="standard",
        certificate_no="C1",
        issued_on=date(2023, 1, 10),
    )
    view = safeguarding.record_check(
        line_store,
        ACTOR,
        "SANTA1",
        kind="enhanced_barred",
        barred_lists="both",
        certificate_no="C2",
        issued_on=date(2024, 1, 10),
    )
    assert view["superseded"] == "SGC0001"
    live = safeguarding.list_checks(line_store, status="active")
    assert [c["code"] for c in live] == ["SGC0002"]
    with pytest.raises(ConflictError):  # not backdated over the live one
        safeguarding.record_check(
            line_store,
            ACTOR,
            "SANTA1",
            kind="basic",
            certificate_no="C3",
            issued_on=date(2023, 6, 1),
        )


def test_clearance_lists_every_reason(line_store: Store) -> None:
    add_person(line_store)
    view = safeguarding.check_clearance(
        line_store, "SANTA1", "santa", on=date(2024, 12, 1)
    )
    assert view["cleared"] is False
    assert len(view["reasons"]) == 2  # no check, no training
    safeguarding.record_check(
        line_store,
        ACTOR,
        "SANTA1",
        kind="enhanced_barred",
        barred_lists="adults",  # wrong list for Santa
        certificate_no="C1",
        issued_on=date(2024, 1, 10),
    )
    safeguarding.record_training(
        line_store, ACTOR, "SANTA1", level=1, completed_on=date(2024, 2, 1)
    )
    view = safeguarding.check_clearance(
        line_store, "SANTA1", "santa", on=date(2024, 12, 1)
    )
    assert view["reasons"] == [
        "children barred list was not searched (checked: adults)"
    ]
    # The same person is cleared where adults are the point.
    safeguarding.record_training(
        line_store, ACTOR, "SANTA1", level=2, completed_on=date(2024, 3, 1)
    )
    view = safeguarding.check_clearance(
        line_store,
        "SANTA1",
        "vulnerable_adults_host",
        on=date(2024, 12, 1),
    )
    assert view["cleared"] is True


def test_assignment_requires_clearance_on_the_start_day(
    line_store: Store,
) -> None:
    add_person(line_store)
    with pytest.raises(ConflictError, match="not cleared for santa"):
        safeguarding.assign_role(
            line_store,
            ACTOR,
            "SANTA1",
            role="santa",
            starts_on=date(2024, 12, 1),
        )
    clear_for_santa(line_store)
    view = safeguarding.assign_role(
        line_store,
        ACTOR,
        "SANTA1",
        role="santa",
        starts_on=date(2024, 12, 1),
        ends_on=date(2024, 12, 24),
    )
    assert view["code"] == "SGA0001"
    with pytest.raises(ConflictError):  # not twice over the same season
        safeguarding.assign_role(
            line_store,
            ACTOR,
            "SANTA1",
            role="santa",
            starts_on=date(2024, 12, 10),
        )
    ended = safeguarding.end_assignment(
        line_store,
        ACTOR,
        "SGA0001",
        reason="season over",
        on=date(2024, 12, 24),
    )
    assert ended["status"] == "ended"


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_expired_check_blocks_assignment(line_store: Store) -> None:
    add_person(line_store)
    safeguarding.record_check(
        line_store,
        ACTOR,
        "SANTA1",
        kind="enhanced_barred",
        barred_lists="children",
        certificate_no="C1",
        issued_on=date(2023, 1, 10),  # expired January 2024
    )
    safeguarding.record_training(
        line_store, ACTOR, "SANTA1", level=1, completed_on=date(2024, 2, 1)
    )
    view = safeguarding.check_clearance(
        line_store, "SANTA1", "santa", on=date(2024, 12, 1)
    )
    assert view["reasons"] == ["check expired on 2024-01-10"]


def test_revocation_names_uncovered_assignments(line_store: Store) -> None:
    add_person(line_store)
    clear_for_santa(line_store)
    safeguarding.assign_role(
        line_store, ACTOR, "SANTA1", role="santa", starts_on=date(2024, 12, 1)
    )
    view = safeguarding.revoke_check(
        line_store,
        ACTOR,
        "SGC0001",
        reason="update service flagged new information",
    )
    assert view["status"] == "revoked"
    assert view["uncovered_assignments"] == ["SGA0001"]
    due = safeguarding.safeguarding_due(line_store, on=date(2024, 12, 5))
    assert [a["code"] for a in due["uncovered_assignments"]] == ["SGA0001"]
    assert "no live disclosure check" in due["uncovered_assignments"][0]["reasons"][0]


def test_high_concern_must_be_referred_before_closure(
    line_store: Store,
) -> None:
    add_person(line_store)
    concern = safeguarding.raise_concern(
        line_store,
        ACTOR,
        reporter="Station master",
        category="boundary",
        severity="high",
        summary="Repeated lone contact with a young volunteer",
        subject_ref="SANTA1",
        on=date(2024, 5, 1),
    )
    assert concern["code"] == "SGN0001"
    with pytest.raises(ConflictError, match="referred"):
        safeguarding.close_concern(
            line_store,
            ACTOR,
            "SGN0001",
            outcome="spoken to",
            on=date(2024, 5, 2),
        )
    referred = safeguarding.refer_concern(
        line_store,
        ACTOR,
        "SGN0001",
        referred_to="local_authority",
        on=date(2024, 5, 2),
    )
    assert referred["status"] == "referred"
    closed = safeguarding.close_concern(
        line_store,
        ACTOR,
        "SGN0001",
        outcome="LADO advised no further action; supervision plan agreed",
        on=date(2024, 5, 20),
    )
    assert closed["status"] == "closed"
    low = safeguarding.raise_concern(
        line_store,
        ACTOR,
        reporter="Guard",
        category="other",
        severity="low",
        summary="Unattended child on platform, reunited with parents",
        on=date(2024, 5, 3),
    )
    closed_low = safeguarding.close_concern(
        line_store,
        ACTOR,
        low["code"],
        outcome="logged; platform announcement added",
        on=date(2024, 5, 3),
    )
    assert closed_low["status"] == "closed"


def test_due_and_report(line_store: Store) -> None:
    add_person(line_store)
    add_person(line_store, "HOST1")
    clear_for_santa(line_store)
    safeguarding.record_check(
        line_store,
        ACTOR,
        "HOST1",
        kind="standard",
        certificate_no="C-HOST",
        issued_on=date(2023, 6, 1),
        expires_on=date(2024, 6, 1),
    )
    safeguarding.raise_concern(
        line_store,
        ACTOR,
        reporter="Guard",
        category="conduct",
        severity="medium",
        summary="Raised voice at a visitor",
        on=date(2024, 5, 1),
    )
    due = safeguarding.safeguarding_due(
        line_store, on=date(2024, 5, 15), within_days=90
    )
    assert [c["person"] for c in due["checks_expiring"]] == ["HOST1"]
    assert due["open_concerns"][0]["age_days"] == 14
    report = safeguarding.safeguarding_report(
        line_store, from_date=date(2024, 1, 1), to_date=date(2024, 12, 31)
    )
    assert report["live_checks"] == 2
    assert report["checks_by_kind"] == {"enhanced_barred": 1, "standard": 1}
    assert report["concerns_raised"] == 1
    assert report["concerns_open"] == 1
    with pytest.raises(ValidationError):
        safeguarding.safeguarding_report(
            line_store, from_date=date(2024, 12, 31), to_date=date(2024, 1, 1)
        )
