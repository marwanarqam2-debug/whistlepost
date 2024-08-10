from datetime import date, timedelta

import pytest
from conftest import ACTOR

from whistlepost import crew, expenses, shifts
from whistlepost.errors import ConflictError, TransitionError, ValidationError
from whistlepost.store import Store

DAY = date(2024, 6, 13)  # a Saturday
TREASURER = "T. Treasurer"


def people(store: Store) -> None:
    crew.add_person(
        store, ACTOR, code="ANN", name="Ann Volunteer", joined_on=date(2023, 1, 1)
    )
    crew.add_person(
        store, ACTOR, code="BEN", name="Ben Volunteer", joined_on=date(2023, 1, 1)
    )


def claim(store: Store, **kw: object) -> dict:
    args: dict = {
        "person_ref": "ANN",
        "category": "mileage",
        "description": "drove to the shed",
        "incurred_on": DAY,
        "submitted_on": DAY + timedelta(days=2),
        "miles_x10": 245,
    }
    args.update(kw)
    return expenses.submit_claim(store, ACTOR, **args)  # type: ignore[arg-type]


def test_mileage_priced_from_rate_and_paid(line_store: Store) -> None:
    people(line_store)
    submitted = claim(line_store)
    assert submitted["code"] == "EXP0001"
    assert submitted["miles"] == 24.5
    # 24.5 miles at 45 cents, rounded to the nearest cent.
    assert submitted["amount_cents"] == 1103
    approved = expenses.approve_claim(
        line_store, TREASURER, "EXP0001", on=DAY + timedelta(days=5)
    )
    assert approved["approved_cents"] == 1103
    paid = expenses.pay_claim(
        line_store, TREASURER, "EXP0001", method="bank", on=DAY + timedelta(days=9)
    )
    assert paid["status"] == "paid" and paid["paid_method"] == "bank"
    with pytest.raises(TransitionError):
        expenses.pay_claim(line_store, TREASURER, "EXP0001")


def test_claimant_cannot_decide_own_claim(line_store: Store) -> None:
    people(line_store)
    claim(line_store)
    with pytest.raises(ConflictError):
        expenses.approve_claim(line_store, "Ann Volunteer", "EXP0001")
    with pytest.raises(ConflictError):
        expenses.reject_claim(line_store, "ANN", "EXP0001", reason="no")
    rejected = expenses.reject_claim(
        line_store,
        TREASURER,
        "EXP0001",
        reason="no duty that day",
        on=DAY + timedelta(days=3),
    )
    assert rejected["status"] == "rejected"
    # A rejected claim frees the duplicate guard for a corrected resubmission.
    again = claim(line_store, description="drove to the shed, corrected")
    assert again["code"] == "EXP0002"


def test_cut_needs_reason_and_never_raises(line_store: Store) -> None:
    people(line_store)
    claim(line_store)
    with pytest.raises(ValidationError):
        expenses.approve_claim(line_store, TREASURER, "EXP0001", approved_cents=2000)
    with pytest.raises(ValidationError):
        expenses.approve_claim(line_store, TREASURER, "EXP0001", approved_cents=900)
    cut = expenses.approve_claim(
        line_store,
        TREASURER,
        "EXP0001",
        approved_cents=900,
        reason="shorter route via Bexhill",
        on=DAY + timedelta(days=4),
    )
    assert cut["approved_cents"] == 900


def test_receipts_caps_and_stale_claims(line_store: Store) -> None:
    people(line_store)
    with pytest.raises(ValidationError):  # uniform always needs a receipt
        claim(line_store, category="uniform", miles_x10=None, amount_cents=4000)
    with pytest.raises(ValidationError):  # meals cap
        claim(line_store, category="meals", miles_x10=None, amount_cents=2000)
    with pytest.raises(ValidationError):  # over the receipt threshold
        claim(line_store, category="travel", miles_x10=None, amount_cents=3000)
    with pytest.raises(ValidationError):  # stale
        claim(line_store, submitted_on=DAY + timedelta(days=120))
    with pytest.raises(ValidationError):  # future
        claim(line_store, incurred_on=DAY + timedelta(days=10))
    ok = claim(
        line_store,
        category="uniform",
        miles_x10=None,
        amount_cents=4000,
        receipt_ref="RCPT-9",
    )
    assert ok["receipt_ref"] == "RCPT-9"


def test_duplicate_and_monthly_cap(line_store: Store) -> None:
    people(line_store)
    claim(line_store)
    with pytest.raises(ConflictError):
        claim(line_store)
    big = claim(
        line_store,
        category="tools",
        miles_x10=None,
        amount_cents=18000,
        receipt_ref="RCPT-1",
        incurred_on=DAY + timedelta(days=1),
        submitted_on=DAY + timedelta(days=3),
    )
    assert big["amount_cents"] == 18000
    with pytest.raises(ConflictError):  # 1103 + 18000 + 1500 over the cap
        claim(
            line_store,
            category="meals",
            miles_x10=None,
            amount_cents=1500,
            incurred_on=DAY + timedelta(days=2),
            submitted_on=DAY + timedelta(days=3),
        )
    # Next month is a fresh allowance.
    july = claim(
        line_store,
        category="meals",
        miles_x10=None,
        amount_cents=1500,
        incurred_on=date(2024, 7, 1),
        submitted_on=date(2024, 7, 2),
    )
    assert july["status"] == "submitted"


def test_shift_link_requires_real_signup(line_store: Store) -> None:
    people(line_store)
    created = shifts.create_shift(
        line_store,
        ACTOR,
        role="station_host",
        shift_date=DAY,
        start_min=9 * 60,
        end_min=17 * 60,
        station_ref="ALP",
    )
    code = created["shift"]["code"]
    with pytest.raises(ConflictError):  # ANN never signed up
        claim(line_store, shift_ref=code)
    shifts.sign_up(line_store, ACTOR, code, "ANN")
    linked = claim(line_store, shift_ref=code)
    assert linked["shift"] == code
    with pytest.raises(ValidationError):  # incurred nowhere near the shift
        claim(
            line_store,
            shift_ref=code,
            miles_x10=100,
            incurred_on=DAY + timedelta(days=20),
            submitted_on=DAY + timedelta(days=21),
        )


def test_suspended_person_cannot_claim(line_store: Store) -> None:
    people(line_store)
    crew.set_person_status(line_store, ACTOR, "BEN", "suspended")
    with pytest.raises(ConflictError):
        claim(line_store, person_ref="BEN")


def test_due_and_report(line_store: Store) -> None:
    people(line_store)
    claim(line_store)
    other = claim(
        line_store,
        person_ref="BEN",
        category="meals",
        miles_x10=None,
        amount_cents=1200,
    )
    expenses.approve_claim(
        line_store, TREASURER, other["code"], on=DAY + timedelta(days=4)
    )
    due = expenses.expense_due(line_store, on=DAY + timedelta(days=30))
    assert [c["code"] for c in due["decisions_owed"]] == ["EXP0001"]
    assert due["decisions_owed"][0]["waiting_days"] == 28
    assert [c["code"] for c in due["payments_owed"]] == [other["code"]]
    assert due["payments_owed_cents"] == 1200
    expenses.pay_claim(
        line_store, TREASURER, other["code"], on=DAY + timedelta(days=31)
    )
    report = expenses.expense_report(
        line_store, from_date=date(2024, 6, 1), to_date=date(2024, 6, 30)
    )
    assert report["claims"] == 2
    assert report["claimed_cents"] == 1103 + 1200
    assert report["paid_cents"] == 1200
    assert report["people_repaid"] == 1
    by_cat = {b["category"]: b for b in report["by_category"]}
    assert by_cat["mileage"]["claims"] == 1
    assert report["average_decision_days"] == 2.0


def test_withdraw_and_list_filters(line_store: Store) -> None:
    people(line_store)
    claim(line_store)
    claim(line_store, person_ref="BEN", miles_x10=100)
    withdrawn = expenses.withdraw_claim(line_store, ACTOR, "EXP0001")
    assert withdrawn["status"] == "withdrawn"
    assert len(expenses.list_claims(line_store, status="submitted")) == 1
    assert len(expenses.list_claims(line_store, person_ref="ANN")) == 1
    assert expenses.show_claim(line_store, "EXP0002")["person"] == "BEN"
    with pytest.raises(ValidationError):
        expenses.list_claims(line_store, status="pending")
