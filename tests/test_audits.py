from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import qualified

from whistlepost import audits
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def people(store: Store) -> None:
    qualified(store, "AU01", "station_master")
    qualified(store, "OW01", "fitter")


def running_audit(store: Store) -> dict:
    people(store)
    audits.schedule_audit(
        store,
        ACTOR,
        title="Shed safety",
        area="rolling_stock",
        scheduled_on=ON,
        auditor_ref="AU01",
    )
    return audits.start_audit(store, ACTOR, "AUD0001")


def test_audit_lifecycle_and_derived_outcome(line_store: Store) -> None:
    view = running_audit(line_store)
    assert view["code"] == "AUD0001"
    assert view["status"] == "in_progress"
    view = audits.raise_finding(
        line_store,
        ACTOR,
        "AUD0001",
        title="Pit boards missing",
        severity="critical",
        evidence="No boards over the inspection pit",
        owner_ref="OW01",
        action="Fit pit boards",
        due_on=ON + timedelta(days=14),
        on=ON,
    )
    finding = view["findings"][0]
    assert finding["status"] == "action_agreed"
    assert finding["owner"] == "OW01"
    # The owner cannot close their own critical finding.
    with pytest.raises(ConflictError, match="own owner"):
        audits.close_finding(
            line_store,
            "Person OW01",
            "AUD0001",
            finding["id"],
            note="done",
            on=ON,
        )
    view = audits.complete_audit(
        line_store,
        ACTOR,
        "AUD0001",
        summary="One critical finding, action agreed",
        on=ON,
        repeat_months=6,
    )
    assert view["status"] == "completed"
    assert view["outcome"] == "serious_concerns"
    assert view["successor"] == "AUD0002"
    successor = audits.show(line_store, "AUD0002")
    assert successor["scheduled_on"] == "2026-12-06"
    assert successor["status"] == "planned"
    # Somebody else can close it after completion.
    view = audits.close_finding(
        line_store,
        ACTOR,
        "AUD0001",
        finding["id"],
        note="Boards fitted and photographed",
        on=ON + timedelta(days=7),
    )
    assert view["open_findings"] == 0


def test_severity_deadlines_and_unagreed_block(line_store: Store) -> None:
    running_audit(line_store)
    with pytest.raises(ValidationError, match="within 30 days"):
        audits.raise_finding(
            line_store,
            ACTOR,
            "AUD0001",
            title="Slow fix",
            severity="critical",
            evidence="seen",
            due_on=ON + timedelta(days=60),
            on=ON,
        )
    view = audits.raise_finding(
        line_store,
        ACTOR,
        "AUD0001",
        title="Oil store untidy",
        severity="minor",
        evidence="Drums outside the bund",
        on=ON,
    )
    finding = view["findings"][0]
    assert finding["status"] == "open"
    with pytest.raises(ConflictError, match="no agreed action"):
        audits.complete_audit(line_store, ACTOR, "AUD0001", summary="done", on=ON)
    view = audits.agree_action(
        line_store,
        ACTOR,
        "AUD0001",
        finding["id"],
        owner_ref="OW01",
        action="Move drums into the bund",
        due_on=ON + timedelta(days=30),
        on=ON,
    )
    assert view["findings"][0]["status"] == "action_agreed"
    view = audits.complete_audit(
        line_store, ACTOR, "AUD0001", summary="Minor only", on=ON
    )
    assert view["outcome"] == "satisfactory"
    due = audits.due_findings(line_store, on=ON + timedelta(days=45))
    assert due["overdue_count"] == 1
    assert due["overdue"][0]["days_overdue"] == 15
    assert due["critical_overdue"] == 0


def test_programme_report_and_validation(line_store: Store) -> None:
    running_audit(line_store)
    audits.raise_finding(
        line_store,
        ACTOR,
        "AUD0001",
        title="Pit boards missing",
        severity="major",
        evidence="seen",
        owner_ref="OW01",
        action="Fit boards",
        due_on=ON + timedelta(days=30),
        on=ON,
    )
    audits.complete_audit(line_store, ACTOR, "AUD0001", summary="Major finding", on=ON)
    # Same finding title in a second audit is a repeat.
    audits.schedule_audit(
        line_store,
        ACTOR,
        title="Shed safety again",
        area="rolling_stock",
        scheduled_on=ON + timedelta(days=90),
        auditor_ref="AU01",
    )
    audits.start_audit(line_store, ACTOR, "AUD0002")
    audits.raise_finding(
        line_store,
        ACTOR,
        "AUD0002",
        title="Pit boards missing",
        severity="major",
        evidence="still missing",
        on=ON + timedelta(days=90),
    )
    report = audits.programme_report(
        line_store, from_date=ON, to_date=ON + timedelta(days=180), on=ON
    )
    assert report["audits"] == 2
    assert report["by_outcome"] == {"improvements_required": 1}
    assert "operations" in report["areas_without_audit"]
    assert report["repeat_findings"] == [{"title": "pit boards missing", "audits": 2}]
    with pytest.raises(ConflictError, match="already has audit"):
        audits.schedule_audit(
            line_store,
            ACTOR,
            title="Clash",
            area="rolling_stock",
            scheduled_on=ON + timedelta(days=90),
            auditor_ref="AU01",
        )
    with pytest.raises(ValidationError):
        audits.schedule_audit(
            line_store,
            ACTOR,
            title="Bad",
            area="banana",
            scheduled_on=ON,
            auditor_ref="AU01",
        )
    with pytest.raises(NotFoundError):
        audits.show(line_store, "AUD9999")
    with pytest.raises(ValidationError):
        audits.list_audits(line_store, status="banana")
    assert audits.list_audits(line_store, area="rolling_stock")[0]["code"] == "AUD0001"
    view = audits.cancel_audit(line_store, ACTOR, "AUD0002", note="auditor unavailable")
    assert view["status"] == "cancelled"
