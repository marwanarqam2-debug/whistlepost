from datetime import date

import pytest
from conftest import ACTOR
from test_crew import plan_train, qualified
from test_trains import ON, ready_passenger

from whistlepost import crew, medicals
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store


def record(store: Store, person: str = "DR01", **kw: object) -> dict:
    args: dict = {
        "person_ref": person,
        "kind": "initial",
        "examiner": "Dr E. Sight",
        "examined_on": date(2026, 1, 10),
        "result": "fit",
    }
    args.update(kw)
    return medicals.record_exam(store, ACTOR, **args)  # type: ignore[arg-type]


def test_fit_expiry_and_restrictions(line_store: Store) -> None:
    qualified(line_store, "DR01", "driver")
    status = medicals.medical_status(line_store, "DR01", on=ON, role="driver")
    assert status["fit"] is False
    assert any("no medical" in r for r in status["reasons"])
    view = record(
        line_store,
        result="fit_with_restrictions",
        restrictions=["glasses"],
        valid_months=12,
    )
    assert view["code"] == "MED0001"
    assert view["valid_until"] == "2027-01-09"
    status = medicals.medical_status(line_store, "DR01", on=ON, role="driver")
    assert status["fit"] is True
    assert status["restrictions"] == ["glasses"]
    # The day after validity runs out, the driver is grounded.
    status = medicals.medical_status(
        line_store, "DR01", on=date(2027, 1, 10), role="driver"
    )
    assert status["fit"] is False
    assert any("expired" in r for r in status["reasons"])
    # A ticket inspector needs no medical at all.
    status = medicals.medical_status(line_store, "DR01", on=ON, role="ticket_inspector")
    assert status["medical_required"] is False
    assert status["fit"] is True


def test_unfit_grounds_until_return_to_work(line_store: Store) -> None:
    qualified(line_store, "DR01", "driver")
    record(line_store)
    with pytest.raises(ConflictError):  # no unfit result to return from
        record(
            line_store,
            kind="return_to_work",
            examined_on=date(2026, 2, 1),
        )
    with pytest.raises(ConflictError):  # initial happens once
        record(line_store, examined_on=date(2026, 2, 1))
    record(
        line_store,
        kind="periodic",
        examined_on=date(2026, 3, 1),
        result="unfit",
        reason="blood pressure",
    )
    status = medicals.medical_status(line_store, "DR01", on=ON, role="driver")
    assert status["fit"] is False
    assert any("unfit" in r for r in status["reasons"])
    due = medicals.medicals_due(line_store, on=ON)
    assert [e["person"] for e in due["unfit"]] == ["DR01"]
    record(
        line_store,
        kind="return_to_work",
        examined_on=date(2026, 5, 1),
        result="fit_with_restrictions",
        restrictions=["no_night_work"],
    )
    status = medicals.medical_status(line_store, "DR01", on=ON, role="driver")
    assert status["fit"] is True
    assert status["restrictions"] == ["no_night_work"]


def test_record_validation(line_store: Store) -> None:
    qualified(line_store, "DR01", "driver")
    with pytest.raises(ValidationError):  # restrictions must be named
        record(line_store, result="fit_with_restrictions")
    with pytest.raises(ValidationError):  # plain fit, no restrictions
        record(line_store, restrictions=["glasses"])
    with pytest.raises(ValidationError):  # unfit needs its reason
        record(line_store, result="unfit")
    with pytest.raises(ValidationError):  # unknown restriction
        record(
            line_store,
            result="fit_with_restrictions",
            restrictions=["no_tea"],
        )


def test_service_check_names_problems_and_restrictions(
    line_store: Store,
) -> None:
    ready_passenger(line_store)
    plan_train(line_store)
    qualified(line_store, "DR01", "driver")
    qualified(line_store, "FM01", "fireman")
    qualified(line_store, "GD01", "guard")
    for person, role in (("DR01", "driver"), ("FM01", "fireman"), ("GD01", "guard")):
        crew.assign_crew(
            line_store, ACTOR, service_ref="2A01", person_ref=person, role=role, on=ON
        )
    record(
        line_store,
        "DR01",
        result="fit_with_restrictions",
        restrictions=["glasses"],
    )
    record(line_store, "FM01")
    # The guard has no medical: the check says so, and the driver's
    # restriction is named for the turn to honour.
    check = medicals.service_medical_check(line_store, "2A01", on=ON)
    assert check["crew_checked"] == 3
    assert check["fit"] is False
    assert any("GD01" in p and "no medical" in p for p in check["problems"])
    assert any("glasses" in p for p in check["problems"])
    record(line_store, "GD01")
    check = medicals.service_medical_check(line_store, "2A01", on=ON)
    assert check["fit"] is True
    due = medicals.medicals_due(line_store, on=ON, within_days=90)
    assert due["missing_medical"] == []
    report = medicals.medicals_report(
        line_store, from_date=date(2026, 1, 1), to_date=date(2026, 12, 31)
    )
    assert report["exams"] == 3
    assert report["fit_with_restrictions"] == 1
    assert report["restrictions"] == [{"restriction": "glasses", "exams": 1}]
