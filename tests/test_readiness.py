from datetime import timedelta

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_trains import ON, plan, ready_passenger

from whistlepost import crew, ftr, readiness, trains
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store


def ready_day(store: Store) -> None:
    """One confirmed steam service, fully crewed, FTR passed."""
    ready_passenger(store)
    plan(store)
    trains.set_service_status(store, ACTOR, "2A01", "confirmed", on=ON)
    for code, role in (
        ("DR01", "driver"),
        ("FM01", "fireman"),
        ("GD01", "guard"),
        ("FT01", "fitter"),
    ):
        qualified(store, code, role)
    for code, role in (("DR01", "driver"), ("FM01", "fireman"), ("GD01", "guard")):
        crew.assign_crew(
            store, ACTOR, service_ref="2A01", person_ref=code, role=role, on=ON
        )
    ftr.record_exam(
        store,
        ACTOR,
        examiner_ref="FT01",
        items={item: "ok" for item in ftr.checklist_for("steam")},
        locomotive_ref="7802",
        on=ON,
    )


def open_and_assess(store: Store) -> dict:
    readiness.open_day(store, ACTOR, on=ON, duty_officer="D. Officer")
    return readiness.assess(store, ACTOR, "DAY0001")


def test_clean_day_signs_off_and_freezes(line_store: Store) -> None:
    ready_day(line_store)
    view = open_and_assess(line_store)
    assert view["code"] == "DAY0001"
    assert view["verdict"] == "ready"
    assert view["open_counts"]["blocker"] == 0
    assert view["open_counts"]["caution"] == 0
    assert any(c["category"] == "passengers" for c in view["checks"])
    view = readiness.sign_off(line_store, ACTOR, "DAY0001")
    assert view["status"] == "signed_off"
    assert view["signed_off_by"] == ACTOR
    with pytest.raises(ConflictError, match="frozen"):
        readiness.assess(line_store, ACTOR, "DAY0001")
    with pytest.raises(TransitionError):
        readiness.stand_down(line_store, ACTOR, "DAY0001", note="too late")


def test_blockers_named_and_cannot_be_accepted(line_store: Store) -> None:
    ready_passenger(line_store)
    plan(line_store)  # planned, uncrewed, no FTR
    view = open_and_assess(line_store)
    assert view["verdict"] == "not_ready"
    messages = " ".join(c["message"] for c in view["checks"])
    assert "no driver rostered" in messages
    assert "no fireman rostered" in messages
    assert "no guard rostered" in messages
    assert "fitness-to-run" in messages
    blocker = next(c for c in view["checks"] if c["severity"] == "blocker")
    with pytest.raises(ConflictError, match="cannot be accepted"):
        readiness.accept_check(
            line_store, ACTOR, "DAY0001", blocker["id"], note="wave it"
        )
    with pytest.raises(ConflictError, match="blocker"):
        readiness.sign_off(line_store, ACTOR, "DAY0001")
    view = readiness.stand_down(line_store, ACTOR, "DAY0001", note="no crew available")
    assert view["status"] == "stood_down"
    assert view["note"] == "no crew available"


def test_caution_acceptance_survives_reassessment(line_store: Store) -> None:
    ready_day(line_store)
    # A second, still-planned service is a caution, not a blocker.
    plan(line_store, "2A02", depart_min=11 * 60, arrive_min=11 * 60 + 35)
    for code, role in (("DR02", "driver"), ("FM02", "fireman"), ("GD02", "guard")):
        qualified(line_store, code, role)
    for code, role in (("DR02", "driver"), ("FM02", "fireman"), ("GD02", "guard")):
        crew.assign_crew(
            line_store,
            ACTOR,
            service_ref="2A02",
            person_ref=code,
            role=role,
            on=ON,
        )
    view = open_and_assess(line_store)
    assert view["verdict"] == "ready_with_cautions"
    caution = next(c for c in view["checks"] if c["severity"] == "caution")
    with pytest.raises(ConflictError, match="caution"):
        readiness.sign_off(line_store, ACTOR, "DAY0001")
    view = readiness.accept_check(
        line_store,
        ACTOR,
        "DAY0001",
        caution["id"],
        note="second train confirms at the morning meeting",
    )
    assert view["open_counts"]["caution"] == 0
    view = readiness.assess(line_store, ACTOR, "DAY0001")
    accepted = [c for c in view["checks"] if c["status"] == "accepted"]
    assert len(accepted) == 1
    assert accepted[0]["accepted_by"] == ACTOR
    # Confirming the service removes the cause; the acceptance goes too.
    trains.set_service_status(line_store, ACTOR, "2A02", "confirmed", on=ON)
    view = readiness.assess(line_store, ACTOR, "DAY0001")
    assert view["verdict"] == "ready"
    assert not [c for c in view["checks"] if c["status"] == "accepted"]
    assert readiness.sign_off(line_store, ACTOR, "DAY0001")["status"] == ("signed_off")


def test_empty_day_and_validation(line_store: Store) -> None:
    view = open_and_assess(line_store)
    assert view["verdict"] == "not_ready"
    assert "no live services" in view["checks"][0]["message"]
    with pytest.raises(ConflictError, match="already has operating day"):
        readiness.open_day(line_store, ACTOR, on=ON, duty_officer="Other")
    with pytest.raises(NotFoundError):
        readiness.show(line_store, "DAY9999")
    with pytest.raises(ValidationError):
        readiness.list_days(line_store, status="banana")
    with pytest.raises(ValidationError):
        readiness.readiness_report(
            line_store, from_date=ON, to_date=ON - timedelta(days=1)
        )
    report = readiness.readiness_report(
        line_store, from_date=ON, to_date=ON + timedelta(days=6)
    )
    assert report["days"] == 1
    assert report["by_verdict"] == {"not_ready": 1}
    assert report["blockers_by_category"]["services"] == 1
    assert readiness.list_days(line_store, status="assessed")[0]["code"] == ("DAY0001")
