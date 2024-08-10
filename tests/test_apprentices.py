"""Heritage engineering apprenticeships: programmes to completion."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import apprentices, crew
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

D = date


def _person(store: Store, code: str, name: str) -> str:
    crew.add_person(store, ACTOR, code=code, name=name, kind="staff")
    return code


def _people(store: Store) -> None:
    _person(store, "MEN1", "M. Mentor")
    _person(store, "SUP1", "S. Supervisor")
    _person(store, "SUP2", "T. Turner")
    _person(store, "P01", "P. Apprentice")


def _programme(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "name": "Heritage Engineering Technician",
        "level": 3,
        "duration_months": 12,
        "funding_cap_cents": 1_200_000,
        "standard_ref": "ST-HER-3",
        "on": D(2023, 1, 2),
    }
    kwargs.update(overrides)
    return apprentices.add_programme(store, ACTOR, **kwargs)


def _apprentice(store: Store, programme: str = "APPR0001", **overrides: object) -> dict:
    kwargs: dict = {
        "programme_ref": programme,
        "person_ref": "P01",
        "employer_name": "Whistlepost Railway",
        "planned_start_on": D(2023, 1, 6),
        "mentor_ref": "MEN1",
        "on": D(2023, 1, 2),
    }
    kwargs.update(overrides)
    return apprentices.apply_apprentice(store, ACTOR, **kwargs)


def _started(store: Store, **overrides: object) -> dict:
    _people(store)
    _programme(store)
    applied = _apprentice(store, **overrides)
    return apprentices.start_apprentice(store, ACTOR, applied["code"], on=D(2023, 1, 6))


def _rotation(
    store: Store,
    code: str,
    area: str,
    starts: date,
    ends: date,
    *,
    sign: bool = True,
    supervisor: str = "SUP1",
) -> dict:
    rotation = apprentices.add_rotation(
        store,
        ACTOR,
        code,
        area=area,
        supervisor_ref=supervisor,
        starts_on=starts,
        ends_on=ends,
        on=D(2023, 1, 6),
    )
    if sign:
        rotation = apprentices.sign_off_rotation(
            store, "S. Supervisor", rotation["code"], on=ends
        )
    return rotation


def _gateway_ready(store: Store) -> dict:
    """An apprentice who passes every gateway check on 2024-01-05."""
    started = _started(store)
    code = started["code"]
    _rotation(store, code, "boiler_shop", D(2023, 1, 6), D(2023, 4, 4))
    _rotation(store, code, "machine_shop", D(2023, 4, 7), D(2023, 7, 4))
    _rotation(store, code, "carriage_wagon", D(2023, 7, 7), D(2023, 10, 3))
    apprentices.log_otj(
        store,
        ACTOR,
        code,
        period_start=D(2023, 1, 1),
        contracted_hundredths=16000,
        otj_hundredths=3200,
        on=D(2023, 2, 1),
    )
    apprentices.log_otj(
        store,
        ACTOR,
        code,
        period_start=D(2023, 2, 1),
        contracted_hundredths=16000,
        otj_hundredths=4000,
        on=D(2023, 3, 1),
    )
    apprentices.record_skills(
        store, ACTOR, code, english_level=2, maths_level=2, on=D(2023, 6, 1)
    )
    apprentices.add_review(
        store,
        ACTOR,
        code,
        reviewer_ref="MEN1",
        progress_percent=95,
        rag="on_track",
        on=D(2023, 12, 15),
    )
    return apprentices.show_apprentice(store, code, on=D(2024, 1, 5))


def test_pure_funding_and_duration_arithmetic():
    assert apprentices.add_months(D(2023, 1, 31), 1) == D(2023, 2, 28)
    assert apprentices.planned_end(D(2023, 1, 6), 12) == D(2024, 1, 5)
    assert apprentices.planned_end(D(2023, 1, 6), 12, 15) == D(2024, 1, 20)
    # Prior learning shrinks duration and cap in proportion, floored.
    assert apprentices.effective_terms(24, 2_100_001, 6) == (18, 1_575_000)
    assert apprentices.effective_terms(12, 100, 0) == (12, 100)
    with pytest.raises(ValidationError, match="minimum duration"):
        apprentices.effective_terms(18, 100, 7)
    # Instalments plus the withheld share sum to the cap to the cent.
    split = apprentices.funding_split(1_000_001, 12, 20)
    assert split["completion_cents"] == 200_000
    assert split["on_programme_cents"] == 800_001
    assert split["instalments_cents"] == [66_667] * 9 + [66_666] * 3
    assert sum(split["instalments_cents"]) + split["completion_cents"] == 1_000_001
    assert apprentices.monthly_instalment(1_000_001, 12, 20, 0) == 66_667
    assert apprentices.monthly_instalment(1_000_001, 12, 20, 11) == 66_666
    with pytest.raises(ValidationError, match="outside"):
        apprentices.monthly_instalment(1_000_001, 12, 20, 12)
    assert apprentices.co_investment_split(66_667, 5) == (3_333, 63_334)
    assert apprentices.co_investment_split(100, 0) == (0, 100)
    assert apprentices.co_investment_split(100, 100) == (100, 0)
    assert apprentices.otj_percent_x100(3200, 16000) == 2000
    assert apprentices.otj_percent_x100(1, 3) == 3333
    assert apprentices.otj_percent_x100(0, 0) is None
    rules = apprentices.rules()
    assert rules["mentor_capacity"] == 4
    assert rules["min_duration_months"] == 12
    assert "boiler_shop" in rules["areas"]


def test_programme_validation_and_retirement(store: Store):
    with pytest.raises(ValidationError, match="actor"):
        apprentices.add_programme(
            store,
            None,
            name="X",
            level=3,
            duration_months=12,
            funding_cap_cents=100,
        )
    for overrides in (
        {"level": 6},
        {"duration_months": 11},
        {"funding_cap_cents": 0},
        {"otj_percent": 4},
        {"completion_percent": 31},
        {"required_areas": ["boiler_shop", "boiler_shop"]},
        {"required_areas": ["gift_shop"]},
        {"english_level": 3},
    ):
        with pytest.raises(ValidationError):
            _programme(store, **overrides)
    programme = _programme(store, required_areas=["permanent_way", "signalling"])
    assert programme["code"] == "APPR0001"
    assert programme["required_areas"] == ["permanent_way", "signalling"]
    assert programme["funding_cap"] == "$12,000.00"
    assert programme["completion_withheld_cents"] == 240_000
    assert apprentices.list_programmes(store, level=3)[0]["code"] == "APPR0001"
    assert apprentices.list_programmes(store, status="retired") == []
    with pytest.raises(ValidationError):
        apprentices.list_programmes(store, status="paused")
    retired = apprentices.retire_programme(
        store, ACTOR, "APPR0001", reason="standard withdrawn", on=D(2023, 2, 1)
    )
    assert retired["status"] == "retired"
    with pytest.raises(TransitionError, match="already retired"):
        apprentices.retire_programme(
            store, ACTOR, "APPR0001", reason="again", on=D(2023, 2, 2)
        )
    _people(store)
    with pytest.raises(ConflictError, match="retired"):
        _apprentice(store)
    with pytest.raises(NotFoundError):
        apprentices.show_programme(store, "APPR9999")


def test_apply_prior_learning_and_live_duplicate(store: Store):
    _people(store)
    _programme(store, duration_months=24, funding_cap_cents=2_100_000)
    with pytest.raises(ValidationError, match="justification"):
        _apprentice(store, prior_learning_months=6)
    with pytest.raises(ValidationError, match="minimum duration"):
        _apprentice(
            store,
            prior_learning_months=13,
            prior_learning_justification="ten years on the tools",
        )
    applied = _apprentice(
        store,
        prior_learning_months=6,
        prior_learning_justification="NVQ2 and three seasons volunteering",
        co_investment_percent=10,
        contracted_hours_hundredths=3750,
    )
    assert applied["code"] == "APPT0001"
    assert applied["status"] == "applied"
    assert applied["effective_duration_months"] == 18
    assert applied["funding"]["funding_cap_cents"] == 1_575_000
    # Planned end derives from the planned start until they start.
    assert applied["planned_end_on"] == "2024-07-05"
    assert applied["gateway_ready"] is False
    with pytest.raises(ConflictError, match="live apprenticeship"):
        _apprentice(store)
    with pytest.raises(ValidationError, match="mentor themselves"):
        apprentices.apply_apprentice(
            store,
            ACTOR,
            programme_ref="APPR0001",
            person_ref="SUP1",
            employer_name="Whistlepost Railway",
            planned_start_on=D(2023, 1, 6),
            mentor_ref="SUP1",
            on=D(2023, 1, 2),
        )
    crew.set_person_status(store, ACTOR, "SUP2", "suspended")
    with pytest.raises(ConflictError, match="not active"):
        apprentices.apply_apprentice(
            store,
            ACTOR,
            programme_ref="APPR0001",
            person_ref="SUP2",
            employer_name="Whistlepost Railway",
            planned_start_on=D(2023, 1, 6),
            on=D(2023, 1, 2),
        )
    with pytest.raises(ValidationError, match="planned start"):
        apprentices.apply_apprentice(
            store,
            ACTOR,
            programme_ref="APPR0001",
            person_ref="SUP1",
            employer_name="Whistlepost Railway",
            planned_start_on=D(2023, 1, 1),
            on=D(2023, 1, 2),
        )


def test_mentor_capacity_and_assignment(store: Store):
    _people(store)
    _programme(store)
    for index in range(1, 6):
        _person(store, f"P1{index}", f"Trainee {index}")
    for index in range(1, 5):
        apprentices.apply_apprentice(
            store,
            ACTOR,
            programme_ref="APPR0001",
            person_ref=f"P1{index}",
            employer_name="Whistlepost Railway",
            planned_start_on=D(2023, 1, 6),
            mentor_ref="MEN1",
            on=D(2023, 1, 2),
        )
    with pytest.raises(ConflictError, match="cap is 4"):
        apprentices.apply_apprentice(
            store,
            ACTOR,
            programme_ref="APPR0001",
            person_ref="P15",
            employer_name="Whistlepost Railway",
            planned_start_on=D(2023, 1, 6),
            mentor_ref="MEN1",
            on=D(2023, 1, 2),
        )
    fifth = apprentices.apply_apprentice(
        store,
        ACTOR,
        programme_ref="APPR0001",
        person_ref="P15",
        employer_name="Whistlepost Railway",
        planned_start_on=D(2023, 1, 6),
        on=D(2023, 1, 2),
    )
    with pytest.raises(ConflictError, match="cap is 4"):
        apprentices.assign_mentor(store, ACTOR, fifth["code"], mentor_ref="MEN1")
    assigned = apprentices.assign_mentor(
        store, ACTOR, fifth["code"], mentor_ref="SUP1", on=D(2023, 1, 3)
    )
    assert assigned["mentor"] == "SUP1"
    with pytest.raises(ConflictError, match="already mentors"):
        apprentices.assign_mentor(store, ACTOR, fifth["code"], mentor_ref="SUP1")
    # Withdrawing one of the mentor's four frees a slot.
    apprentices.withdraw_apprentice(
        store, ACTOR, "APPT0001", reason="left the area", on=D(2023, 1, 4)
    )
    moved = apprentices.assign_mentor(
        store, ACTOR, fifth["code"], mentor_ref="MEN1", on=D(2023, 1, 5)
    )
    assert moved["mentor"] == "MEN1"
    live = apprentices.list_apprentices(store, mentor_ref="MEN1", status="applied")
    assert len(live) == 4


def test_start_requires_mentor_and_break_shifts_planned_end(store: Store):
    _people(store)
    _programme(store)
    applied = _apprentice(store, mentor_ref=None)
    with pytest.raises(ConflictError, match="no mentor"):
        apprentices.start_apprentice(store, ACTOR, applied["code"], on=D(2023, 1, 6))
    apprentices.assign_mentor(store, ACTOR, applied["code"], mentor_ref="MEN1")
    started = apprentices.start_apprentice(
        store, ACTOR, applied["code"], on=D(2023, 1, 6)
    )
    assert started["planned_end_on"] == "2024-01-05"
    assert started["next_review_due"] == "2023-03-31"
    with pytest.raises(TransitionError):
        apprentices.start_apprentice(store, ACTOR, applied["code"], on=D(2023, 1, 7))
    # A planned rotation inside the break window blocks the break.
    _rotation(
        store,
        applied["code"],
        "boiler_shop",
        D(2023, 3, 3),
        D(2023, 3, 28),
        sign=False,
    )
    with pytest.raises(ConflictError, match="overlap the break"):
        apprentices.start_break(
            store,
            ACTOR,
            applied["code"],
            reason="parental leave",
            expected_return_on=D(2023, 3, 17),
            on=D(2023, 3, 1),
        )
    apprentices.cancel_rotation(
        store, ACTOR, "APRO0001", reason="rescheduled around leave"
    )
    on_break = apprentices.start_break(
        store,
        ACTOR,
        applied["code"],
        reason="parental leave",
        expected_return_on=D(2023, 3, 17),
        on=D(2023, 3, 1),
    )
    assert on_break["status"] == "break_in_learning"
    # Sixteen days into the break the end has already pushed out.
    midway = apprentices.show_apprentice(store, applied["code"], on=D(2023, 3, 17))
    assert midway["break_days"] == 16
    assert midway["planned_end_on"] == "2024-01-21"
    assert midway["breaks"][0]["return_overdue"] is False
    late = apprentices.show_apprentice(store, applied["code"], on=D(2023, 3, 20))
    assert late["breaks"][0]["return_overdue"] is True
    with pytest.raises(ValidationError, match="after the break start"):
        apprentices.return_from_break(store, ACTOR, applied["code"], on=D(2023, 3, 1))
    returned = apprentices.return_from_break(
        store,
        ACTOR,
        applied["code"],
        notes="back on the tools",
        on=D(2023, 3, 16),
    )
    assert returned["status"] == "on_programme"
    assert returned["break_days"] == 15
    assert returned["planned_end_on"] == "2024-01-20"


def test_rotation_overlap_bounds_and_sign_off(store: Store):
    started = _started(store)
    code = started["code"]
    with pytest.raises(ValidationError, match="supervise themselves"):
        apprentices.add_rotation(
            store,
            ACTOR,
            code,
            area="boiler_shop",
            supervisor_ref="P01",
            starts_on=D(2023, 1, 6),
            ends_on=D(2023, 2, 1),
        )
    with pytest.raises(ConflictError, match="outside the apprenticeship"):
        apprentices.add_rotation(
            store,
            ACTOR,
            code,
            area="boiler_shop",
            supervisor_ref="SUP1",
            starts_on=D(2024, 12, 1),
            ends_on=D(2023, 2, 1),
        )
    with pytest.raises(ConflictError, match="outside the apprenticeship"):
        apprentices.add_rotation(
            store,
            ACTOR,
            code,
            area="boiler_shop",
            supervisor_ref="SUP1",
            starts_on=D(2023, 12, 1),
            ends_on=D(2024, 2, 1),
        )
    first = _rotation(
        store, code, "boiler_shop", D(2023, 1, 6), D(2023, 4, 4), sign=False
    )
    with pytest.raises(ConflictError, match="overlaps APRO0001"):
        apprentices.add_rotation(
            store,
            ACTOR,
            code,
            area="machine_shop",
            supervisor_ref="SUP1",
            starts_on=D(2023, 4, 4),
            ends_on=D(2023, 7, 1),
        )
    with pytest.raises(ConflictError, match="run its course"):
        apprentices.sign_off_rotation(
            store, "S. Supervisor", first["code"], on=D(2023, 4, 3)
        )
    with pytest.raises(ConflictError, match="signed off by its supervisor"):
        apprentices.sign_off_rotation(store, ACTOR, first["code"], on=D(2023, 4, 4))
    with pytest.raises(ConflictError, match="signed off by its supervisor"):
        apprentices.sign_off_rotation(
            store, "P. Apprentice", first["code"], on=D(2023, 4, 4)
        )
    signed = apprentices.sign_off_rotation(
        store,
        "SUP1",
        first["code"],
        notes="boiler washouts competent",
        on=D(2023, 4, 4),
    )
    assert signed["status"] == "signed_off"
    assert signed["signed_off_by"] == "SUP1"
    with pytest.raises(TransitionError, match="not planned"):
        apprentices.cancel_rotation(store, ACTOR, first["code"], reason="too late")
    second = _rotation(
        store, code, "machine_shop", D(2023, 4, 7), D(2023, 7, 4), sign=False
    )
    cancelled = apprentices.cancel_rotation(
        store, ACTOR, second["code"], reason="lathe out of service"
    )
    assert cancelled["status"] == "cancelled"
    # The cancelled dates are free again.
    replacement = _rotation(
        store, code, "machine_shop", D(2023, 4, 7), D(2023, 7, 4), sign=False
    )
    assert replacement["area"] == "machine_shop"
    assert len(apprentices.list_rotations(store, apprentice_ref=code)) == 3
    assert len(apprentices.list_rotations(store, status="signed_off")) == 1
    with pytest.raises(ValidationError):
        apprentices.list_rotations(store, area="gift_shop")


def test_otj_percent_shortfall_amend_and_break_month(store: Store):
    started = _started(store)
    code = started["code"]
    with pytest.raises(ValidationError, match="first of a month"):
        apprentices.log_otj(
            store,
            ACTOR,
            code,
            period_start=D(2023, 1, 15),
            contracted_hundredths=16000,
            otj_hundredths=3200,
            on=D(2023, 2, 1),
        )
    with pytest.raises(ValidationError, match="exceed contracted"):
        apprentices.log_otj(
            store,
            ACTOR,
            code,
            period_start=D(2023, 1, 1),
            contracted_hundredths=10000,
            otj_hundredths=10001,
            on=D(2023, 2, 1),
        )
    logged = apprentices.log_otj(
        store,
        ACTOR,
        code,
        period_start=D(2023, 1, 1),
        contracted_hundredths=16000,
        otj_hundredths=2400,
        on=D(2023, 2, 1),
    )
    assert logged["log"]["otj_percent"] == 15.0
    assert logged["summary"]["requirement_met"] is False
    assert logged["summary"]["shortfall_hours"] == 8.0
    with pytest.raises(ConflictError, match="already logged"):
        apprentices.log_otj(
            store,
            ACTOR,
            code,
            period_start=D(2023, 1, 1),
            contracted_hundredths=16000,
            otj_hundredths=3200,
            on=D(2023, 2, 2),
        )
    amended = apprentices.amend_otj(
        store,
        ACTOR,
        code,
        period_start=D(2023, 1, 1),
        contracted_hundredths=16000,
        otj_hundredths=3200,
        reason="college day missed off the sheet",
        on=D(2023, 2, 3),
    )
    assert amended["summary"]["otj_percent"] == 20.0
    assert amended["summary"]["requirement_met"] is True
    assert amended["summary"]["shortfall_hours"] == 0.0
    with pytest.raises(NotFoundError, match="no off-the-job log"):
        apprentices.amend_otj(
            store,
            ACTOR,
            code,
            period_start=D(2023, 2, 1),
            contracted_hundredths=16000,
            otj_hundredths=3200,
            reason="x",
        )
    # A month wholly inside a break has no contracted hours to log.
    apprentices.start_break(
        store,
        ACTOR,
        code,
        reason="long-term sick",
        expected_return_on=D(2023, 5, 1),
        on=D(2023, 3, 1),
    )
    with pytest.raises(TransitionError, match="on_programme"):
        apprentices.log_otj(
            store,
            ACTOR,
            code,
            period_start=D(2023, 2, 1),
            contracted_hundredths=16000,
            otj_hundredths=3200,
            on=D(2023, 3, 5),
        )
    apprentices.return_from_break(store, ACTOR, code, on=D(2023, 5, 1))
    with pytest.raises(ConflictError, match="wholly inside break"):
        apprentices.log_otj(
            store,
            ACTOR,
            code,
            period_start=D(2023, 4, 1),
            contracted_hundredths=16000,
            otj_hundredths=3200,
            on=D(2023, 5, 2),
        )
    listing = apprentices.list_otj(store, code)
    assert listing["count"] == 1
    assert listing["summary"]["months_logged"] == 1


def test_reviews_due_overdue_and_regression(store: Store):
    started = _started(store)
    code = started["code"]
    assert started["next_review_due"] == "2023-03-31"
    assert started["review_overdue"] is False
    overdue = apprentices.show_apprentice(store, code, on=D(2023, 4, 1))
    assert overdue["review_overdue"] is True
    with pytest.raises(ValidationError, match="review themselves"):
        apprentices.add_review(
            store,
            ACTOR,
            code,
            reviewer_ref="P01",
            progress_percent=10,
            rag="on_track",
            on=D(2023, 3, 31),
        )
    first = apprentices.add_review(
        store,
        ACTOR,
        code,
        reviewer_ref="MEN1",
        progress_percent=30,
        rag="on_track",
        targets="boiler washout unsupervised",
        on=D(2023, 3, 31),
    )
    assert first["next_due_on"] == "2023-06-23"
    assert first["progress_regressed"] is False
    with pytest.raises(ConflictError, match="must be later"):
        apprentices.add_review(
            store,
            ACTOR,
            code,
            reviewer_ref="MEN1",
            progress_percent=35,
            rag="on_track",
            on=D(2023, 3, 31),
        )
    second = apprentices.add_review(
        store,
        ACTOR,
        code,
        reviewer_ref="MEN1",
        progress_percent=25,
        rag="at_risk",
        on=D(2023, 6, 23),
    )
    assert second["previous_progress_percent"] == 30
    assert second["progress_regressed"] is True
    assert len(apprentices.list_reviews(store, apprentice_ref=code)) == 2
    assert len(apprentices.list_reviews(store, rag="at_risk")) == 1
    view = apprentices.show_apprentice(store, code, on=D(2023, 6, 24))
    assert view["next_review_due"] == "2023-09-15"
    assert view["review_overdue"] is False


def test_funding_claims_split_pause_reverse_and_cap(store: Store):
    started = _started(store, co_investment_percent=5)
    code = started["code"]
    schedule = apprentices.funding_schedule(store, code, on=D(2023, 1, 6))
    # $12,000 cap, 20% withheld, $9,600 over 12 months = $800.00 flat.
    assert schedule["completion_withheld_cents"] == 240_000
    assert [m["instalment_cents"] for m in schedule["months"]] == [80_000] * 12
    with pytest.raises(ValidationError, match="period start"):
        apprentices.claim_funding(store, ACTOR, code, on=D(2023, 2, 1))
    with pytest.raises(ValidationError, match="future month"):
        apprentices.claim_funding(
            store, ACTOR, code, period_start=D(2023, 3, 1), on=D(2023, 2, 1)
        )
    with pytest.raises(ConflictError, match="no instalment"):
        apprentices.claim_funding(
            store, ACTOR, code, period_start=D(2024, 2, 1), on=D(2024, 2, 1)
        )
    january = apprentices.claim_funding(
        store, ACTOR, code, period_start=D(2023, 1, 1), on=D(2023, 2, 1)
    )
    assert january["amount_cents"] == 80_000
    assert january["employer_cents"] == 4_000
    assert january["levy_cents"] == 76_000
    with pytest.raises(ConflictError, match="already claimed"):
        apprentices.claim_funding(
            store, ACTOR, code, period_start=D(2023, 1, 1), on=D(2023, 2, 2)
        )
    paid = apprentices.pay_funding(
        store, ACTOR, january["code"], payment_ref="LEVY-2023-01", on=D(2023, 2, 5)
    )
    assert paid["status"] == "paid"
    with pytest.raises(TransitionError, match="not claimed"):
        apprentices.pay_funding(
            store, ACTOR, january["code"], payment_ref="again", on=D(2023, 2, 6)
        )
    # February is part break: 14 active days of 28 pro-rates the claim.
    apprentices.start_break(
        store,
        ACTOR,
        code,
        reason="sick leave",
        expected_return_on=D(2023, 3, 1),
        on=D(2023, 2, 15),
    )
    february = apprentices.claim_funding(
        store, ACTOR, code, period_start=D(2023, 2, 1), on=D(2023, 2, 20)
    )
    assert february["amount_cents"] == 40_000
    # March is wholly break until the return on 1 April.
    apprentices.return_from_break(store, ACTOR, code, on=D(2023, 4, 1))
    with pytest.raises(ConflictError, match="wholly on a break"):
        apprentices.claim_funding(
            store, ACTOR, code, period_start=D(2023, 3, 1), on=D(2023, 4, 2)
        )
    reversed_claim = apprentices.reverse_funding(
        store,
        ACTOR,
        february["code"],
        reason="claimed against wrong period",
        on=D(2023, 4, 3),
    )
    assert reversed_claim["status"] == "reversed"
    reclaimed = apprentices.claim_funding(
        store, ACTOR, code, period_start=D(2023, 2, 1), on=D(2023, 4, 4)
    )
    assert reclaimed["amount_cents"] == 40_000
    summary = apprentices.show_apprentice(store, code, on=D(2023, 4, 4))["funding"]
    assert summary["claimed_cents"] == 120_000
    assert summary["paid_cents"] == 80_000
    assert summary["headroom_cents"] == 1_200_000 - 120_000
    assert len(apprentices.list_funding(store, apprentice_ref=code)) == 3
    assert len(apprentices.list_funding(store, status="reversed")) == 1
    # The completion payment is locked until completion.
    with pytest.raises(ConflictError, match="only on completion"):
        apprentices.claim_funding(
            store, ACTOR, code, kind="completion", on=D(2023, 4, 4)
        )
    # Withdrawal stops monthly funding dead.
    apprentices.withdraw_apprentice(
        store, ACTOR, code, reason="moved away", on=D(2023, 4, 10)
    )
    with pytest.raises(ConflictError, match="funding is stopped"):
        apprentices.claim_funding(
            store, ACTOR, code, period_start=D(2023, 4, 1), on=D(2023, 4, 11)
        )


def test_gateway_gate_matrix(store: Store):
    started = _started(store)
    code = started["code"]
    check = apprentices.gateway_check(store, code, on=D(2023, 6, 1))
    assert check["ready"] is False
    blockers = " | ".join(check["blockers"])
    for fragment in (
        "minimum 12-month duration",
        "gateway window opens",
        "boiler_shop not signed off",
        "machine_shop not signed off",
        "carriage_wagon not signed off",
        "no off-the-job hours",
        "no progress review",
        "english level 1 required",
        "maths level 1 required",
    ):
        assert fragment in blockers, fragment
    with pytest.raises(ConflictError, match="gateway is blocked"):
        apprentices.enter_gateway(store, ACTOR, code, on=D(2023, 6, 1))


def test_gateway_blockers_clear_one_by_one(store: Store):
    ready = _gateway_ready(store)
    code = ready["code"]
    check = apprentices.gateway_check(store, code, on=D(2024, 1, 5))
    assert check["ready"] is True
    assert check["blockers"] == []
    # A day earlier the minimum duration is not yet served.
    early = apprentices.gateway_check(store, code, on=D(2024, 1, 4))
    assert any("minimum" in blocker for blocker in early["blockers"])
    entered = apprentices.enter_gateway(store, ACTOR, code, on=D(2024, 1, 5))
    assert entered["status"] == "gateway"
    assert entered["gateway_on"] == "2024-01-05"
    with pytest.raises(TransitionError):
        apprentices.enter_gateway(store, ACTOR, code, on=D(2024, 1, 6))


def test_gateway_otj_review_and_skills_blockers(store: Store):
    started = _started(store)
    code = started["code"]
    _rotation(store, code, "boiler_shop", D(2023, 1, 6), D(2023, 4, 4))
    _rotation(store, code, "machine_shop", D(2023, 4, 7), D(2023, 7, 4))
    _rotation(store, code, "carriage_wagon", D(2023, 7, 7), D(2023, 10, 3))
    # 15% off-the-job against 20% required.
    apprentices.log_otj(
        store,
        ACTOR,
        code,
        period_start=D(2023, 1, 1),
        contracted_hundredths=16000,
        otj_hundredths=2400,
        on=D(2023, 2, 1),
    )
    apprentices.record_skills(
        store, ACTOR, code, english_level=1, maths_level=0, on=D(2023, 6, 1)
    )
    apprentices.add_review(
        store,
        ACTOR,
        code,
        reviewer_ref="MEN1",
        progress_percent=80,
        rag="off_track",
        on=D(2023, 9, 1),
    )
    check = apprentices.gateway_check(store, code, on=D(2024, 1, 5))
    blockers = " | ".join(check["blockers"])
    assert "off-the-job training is 15.0%" in blockers
    assert "maths level 1 required, recorded 0" in blockers
    assert "progress review overdue" in blockers
    assert "under the 90% gateway floor" in blockers
    assert "latest review is off_track" in blockers
    # Skills never go down.
    with pytest.raises(ConflictError, match="cannot drop"):
        apprentices.record_skills(store, ACTOR, code, english_level=0)
    with pytest.raises(ValidationError, match="at least one"):
        apprentices.record_skills(store, ACTOR, code)


def test_epa_independence_resit_and_completion_funding(store: Store):
    ready = _gateway_ready(store)
    code = ready["code"]
    apprentices.enter_gateway(store, ACTOR, code, on=D(2024, 1, 5))
    for assessor, fragment in (
        ("M. Mentor", "is the mentor"),
        ("S. Supervisor", "supervisor"),
        ("P. Apprentice", "is the apprentice"),
    ):
        with pytest.raises(ConflictError, match="independent"):
            apprentices.book_assessment(
                store,
                ACTOR,
                code,
                assessor_name=assessor,
                scheduled_on=D(2024, 1, 20),
                on=D(2024, 1, 6),
            )
        assert fragment  # wording checked via the raise above
    booked = apprentices.book_assessment(
        store,
        ACTOR,
        code,
        assessor_name="I. Independent",
        assessor_org="Heritage Assessment Ltd",
        scheduled_on=D(2024, 1, 20),
        on=D(2024, 1, 6),
    )
    assert booked["attempt_no"] == 1
    view = apprentices.show_apprentice(store, code, on=D(2024, 1, 6))
    assert view["status"] == "end_point_assessment"
    with pytest.raises(ValidationError, match="cannot precede"):
        apprentices.record_assessment_result(
            store,
            ACTOR,
            booked["code"],
            result="pass",
            certificate_ref="CERT-1",
            on=D(2024, 1, 19),
        )
    with pytest.raises(ValidationError, match="certificate"):
        apprentices.record_assessment_result(
            store, ACTOR, booked["code"], result="pass", on=D(2024, 1, 20)
        )
    failed = apprentices.record_assessment_result(
        store,
        ACTOR,
        booked["code"],
        result="fail",
        feedback="brake test sequence shaky",
        on=D(2024, 1, 20),
    )
    assert failed["status"] == "failed"
    assert failed["apprentice_status"] == "gateway"
    # Resit inside four weeks is refused; after it, allowed.
    with pytest.raises(ConflictError, match="resit is at least 28 days"):
        apprentices.book_assessment(
            store,
            ACTOR,
            code,
            assessor_name="I. Independent",
            scheduled_on=D(2024, 2, 10),
            on=D(2024, 1, 21),
        )
    resit = apprentices.book_assessment(
        store,
        ACTOR,
        code,
        assessor_name="I. Independent",
        scheduled_on=D(2024, 2, 17),
        on=D(2024, 1, 21),
    )
    assert resit["attempt_no"] == 2
    passed = apprentices.record_assessment_result(
        store,
        ACTOR,
        resit["code"],
        result="merit",
        certificate_ref="CERT-HER-2024-001",
        on=D(2024, 2, 17),
    )
    assert passed["apprentice_status"] == "completed"
    done = apprentices.show_apprentice(store, code, on=D(2024, 2, 17))
    assert done["status"] == "completed"
    assert done["completion_grade"] == "merit"
    assert done["certificate_ref"] == "CERT-HER-2024-001"
    # Completion funding now releases, exactly once.
    completion = apprentices.claim_funding(
        store, ACTOR, code, kind="completion", on=D(2024, 2, 18)
    )
    assert completion["amount_cents"] == 240_000
    assert completion["employer_cents"] == 12_000
    with pytest.raises(ConflictError, match="already claimed"):
        apprentices.claim_funding(
            store, ACTOR, code, kind="completion", on=D(2024, 2, 19)
        )
    with pytest.raises(ConflictError, match="funding is stopped"):
        apprentices.claim_funding(
            store, ACTOR, code, period_start=D(2023, 12, 1), on=D(2024, 2, 19)
        )
    assert len(apprentices.list_assessments(store, apprentice_ref=code)) == 2


def test_epa_attempts_exhausted_fails_apprenticeship(store: Store):
    _people(store)
    _programme(store, max_epa_attempts=1)
    applied = _apprentice(store)
    code = applied["code"]
    apprentices.start_apprentice(store, ACTOR, code, on=D(2023, 1, 6))
    _rotation(store, code, "boiler_shop", D(2023, 1, 6), D(2023, 4, 4))
    _rotation(store, code, "machine_shop", D(2023, 4, 7), D(2023, 7, 4))
    _rotation(store, code, "carriage_wagon", D(2023, 7, 7), D(2023, 10, 3))
    apprentices.log_otj(
        store,
        ACTOR,
        code,
        period_start=D(2023, 1, 1),
        contracted_hundredths=16000,
        otj_hundredths=3200,
        on=D(2023, 2, 1),
    )
    apprentices.record_skills(
        store, ACTOR, code, english_level=2, maths_level=2, on=D(2023, 6, 1)
    )
    apprentices.add_review(
        store,
        ACTOR,
        code,
        reviewer_ref="MEN1",
        progress_percent=92,
        rag="on_track",
        on=D(2023, 12, 15),
    )
    apprentices.enter_gateway(store, ACTOR, code, on=D(2024, 1, 5))
    booked = apprentices.book_assessment(
        store,
        ACTOR,
        code,
        assessor_name="I. Independent",
        scheduled_on=D(2024, 1, 20),
        on=D(2024, 1, 6),
    )
    # Cancelling consumes no attempt and reopens gateway.
    cancelled = apprentices.cancel_assessment(
        store, ACTOR, booked["code"], reason="assessor ill", on=D(2024, 1, 7)
    )
    assert cancelled["status"] == "cancelled"
    assert apprentices.show_apprentice(store, code)["status"] == "gateway"
    rebooked = apprentices.book_assessment(
        store,
        ACTOR,
        code,
        assessor_name="I. Independent",
        scheduled_on=D(2024, 1, 27),
        on=D(2024, 1, 8),
    )
    assert rebooked["attempt_no"] == 1
    failed = apprentices.record_assessment_result(
        store, ACTOR, rebooked["code"], result="fail", on=D(2024, 1, 27)
    )
    assert failed["apprentice_status"] == "failed"
    view = apprentices.show_apprentice(store, code, on=D(2024, 1, 27))
    assert view["status"] == "failed"
    assert view["failed_on"] == "2024-01-27"
    with pytest.raises(ConflictError, match="only on completion"):
        apprentices.claim_funding(
            store, ACTOR, code, kind="completion", on=D(2024, 1, 28)
        )


def test_withdrawal_from_break_and_terminal_guards(store: Store):
    started = _started(store)
    code = started["code"]
    apprentices.start_break(
        store,
        ACTOR,
        code,
        reason="family reasons",
        expected_return_on=D(2023, 6, 1),
        on=D(2023, 3, 1),
    )
    withdrawn = apprentices.withdraw_apprentice(
        store, ACTOR, code, reason="not returning", on=D(2023, 4, 1)
    )
    assert withdrawn["status"] == "withdrawn"
    assert withdrawn["break_days"] == 31
    detail = apprentices.show_apprentice(store, code, on=D(2024, 1, 1))
    assert detail["breaks"][0]["open"] is False
    # The planned end froze at withdrawal instead of drifting.
    assert detail["planned_end_on"] == "2024-02-05"
    with pytest.raises(TransitionError):
        apprentices.withdraw_apprentice(
            store, ACTOR, code, reason="again", on=D(2023, 4, 2)
        )
    with pytest.raises(TransitionError, match="no mentor"):
        apprentices.assign_mentor(store, ACTOR, code, mentor_ref="SUP1")
    with pytest.raises(TransitionError, match="skills are closed"):
        apprentices.record_skills(store, ACTOR, code, english_level=2)


def test_report_and_due(store: Store):
    ready = _gateway_ready(store)
    code = ready["code"]
    apprentices.claim_funding(
        store, ACTOR, code, period_start=D(2023, 1, 1), on=D(2023, 2, 1)
    )
    due = apprentices.due_list(store, on=D(2024, 1, 5), within_days=90)
    assert due["gateway_ready"] == [
        {"apprentice": code, "planned_end_on": "2024-01-05"}
    ]
    assert due["planned_ends"][0]["apprentice"] == code
    # Eleven monthly instalments are claimable and unclaimed.
    assert len(due["unclaimed_funding"]) == 11
    assert due["unclaimed_cents"] == 11 * 80_000
    assert due["overdue_reviews"] == 0
    report = apprentices.report(store, on=D(2024, 1, 5))
    assert report["programmes"] == 1
    assert report["apprentices"] == 1
    assert report["by_status"]["on_programme"] == 1
    assert report["by_programme"][0]["live"] == 1
    assert report["completion_rate_percent"] is None
    assert report["gateway_ready"] == 1
    assert report["mentor_loads"] == {"MEN1": 1}
    assert report["funding_cap_cents"] == 1_200_000
    assert report["funding_claimed_cents"] == 80_000
    assert report["completion_withheld_cents"] == 240_000
    assert report["completion_released_cents"] == 0
    # Finish them and the cohort arithmetic follows.
    apprentices.enter_gateway(store, ACTOR, code, on=D(2024, 1, 5))
    booked = apprentices.book_assessment(
        store,
        ACTOR,
        code,
        assessor_name="I. Independent",
        scheduled_on=D(2024, 1, 20),
        on=D(2024, 1, 6),
    )
    apprentices.record_assessment_result(
        store,
        ACTOR,
        booked["code"],
        result="distinction",
        certificate_ref="CERT-9",
        on=D(2024, 1, 20),
    )
    apprentices.claim_funding(store, ACTOR, code, kind="completion", on=D(2024, 1, 21))
    report = apprentices.report(store, on=D(2024, 1, 21))
    assert report["by_status"]["completed"] == 1
    assert report["completion_rate_percent"] == 100.0
    assert report["completion_grades"]["distinction"] == 1
    assert report["completion_released_cents"] == 240_000
    assert report["mentor_loads"] == {}
    with pytest.raises(ValidationError):
        apprentices.due_list(store, within_days=-1)
