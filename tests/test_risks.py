"""Risk register: scoring, controls, reviews and closure gates."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, incidents, risks
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 1)


def people(store: Store) -> None:
    crew.add_person(
        store, ACTOR, code="OWN", name="Olive Owner", joined_on=date(2020, 1, 1)
    )
    crew.add_person(
        store, ACTOR, code="REV", name="Ruth Reviewer", joined_on=date(2019, 1, 1)
    )


def hazard(store: Store, **kw: object) -> dict:
    args: dict = {
        "title": "Trespassers at the foot crossing",
        "category": "trespass",
        "likelihood": 4,
        "severity": 5,
        "owner_ref": "OWN",
        "review_due_on": date(2026, 12, 1),
        "station_ref": "BEX",
    }
    args.update(kw)
    return risks.create_hazard(store, ACTOR, **args)  # type: ignore[arg-type]


def test_scoring_bands_and_controls(line_store: Store) -> None:
    people(line_store)
    view = hazard(line_store)
    assert view["code"] == "RSK0001"
    assert view["inherent_score"] == 20
    assert view["inherent_band"] == "extreme"
    assert view["residual_score"] == 20
    assert view["station"] == "BEX"
    assert risks.band(4) == "low"
    assert risks.band(5) == "medium"
    assert risks.band(10) == "high"
    assert risks.band(15) == "extreme"
    with pytest.raises(ConflictError, match="before closing"):
        risks.set_hazard_status(line_store, ACTOR, "RSK0001", "closed", on=ON)
    view = risks.add_control(
        line_store,
        ACTOR,
        "RSK0001",
        kind="engineering",
        description="Fencing and self-closing gates",
        on=ON,
    )
    assert view["controls"][0]["kind"] == "engineering"
    with pytest.raises(ValidationError, match="station or a section"):
        hazard(line_store, section_ref="S1")


def test_review_residual_and_closure_gate(line_store: Store) -> None:
    people(line_store)
    hazard(line_store)
    with pytest.raises(ConflictError, match="cannot close"):
        risks.review_hazard(
            line_store,
            ACTOR,
            "RSK0001",
            reviewer_ref="REV",
            residual_likelihood=3,
            residual_severity=5,
            decision="close",
            on=ON,
        )
    view = risks.review_hazard(
        line_store,
        ACTOR,
        "RSK0001",
        reviewer_ref="REV",
        residual_likelihood=2,
        residual_severity=5,
        decision="continue",
        on=ON,
        next_review_on=date(2027, 6, 1),
    )
    assert view["residual_score"] == 10
    assert view["residual_band"] == "high"
    assert view["review_due_on"] == "2027-06-01"
    view = risks.review_hazard(
        line_store,
        ACTOR,
        "RSK0001",
        reviewer_ref="REV",
        residual_likelihood=1,
        residual_severity=5,
        decision="close",
        on=date(2026, 9, 1),
    )
    assert view["status"] == "closed"
    assert view["residual_band"] == "medium"
    with pytest.raises(ConflictError, match="closed"):
        risks.add_control(
            line_store,
            ACTOR,
            "RSK0001",
            kind="ppe",
            description="Hi-vis",
            on=ON,
        )


def test_acceptance_needs_reason(line_store: Store) -> None:
    people(line_store)
    hazard(line_store)
    with pytest.raises(ValidationError, match="acceptance reason"):
        risks.set_hazard_status(line_store, ACTOR, "RSK0001", "accepted", on=ON)
    view = risks.set_hazard_status(
        line_store,
        ACTOR,
        "RSK0001",
        "accepted",
        reason="Board accepted pending crossing closure order",
        on=ON,
    )
    assert view["status"] == "accepted"
    assert "crossing closure" in view["accepted_reason"]


def test_report_overdue_and_uncovered_categories(
    line_store: Store,
) -> None:
    people(line_store)
    hazard(line_store, review_due_on=date(2026, 5, 1))
    hazard(
        line_store,
        title="Lineside fire in dry summer",
        category="fire",
        likelihood=2,
        severity=4,
        station_ref=None,
        section_ref="S2",
    )
    incidents.report_incident(
        line_store,
        ACTOR,
        kind="trespass",
        severity="minor",
        occurred_on=date(2026, 5, 20),
        title="Walker on the line",
        reported_by="OWN",
        station="BEX",
    )
    incidents.report_incident(
        line_store,
        ACTOR,
        kind="spad",
        severity="major",
        occurred_on=date(2026, 5, 21),
        title="Passed at danger",
        reported_by="OWN",
        station="ALP",
    )
    report = risks.risk_report(line_store, on=ON)
    assert report["live"] == 2
    assert report["bands"] == {"extreme": 1, "medium": 1}
    assert [v["code"] for v in report["overdue_reviews"]] == ["RSK0001"]
    assert report["top_risks"][0]["code"] == "RSK0001"
    categories = {c["category"]: c for c in report["categories"]}
    assert categories["trespass"]["incidents_last_year"] == 1
    assert categories["trespass"]["uncovered"] is False
    assert categories["spad"]["uncovered"] is True
    assert categories["fire"]["worst_residual"] == 8
