"""Shared helpers: lookups.person_code/child_rows and values.add_months."""

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew
from whistlepost.errors import ValidationError
from whistlepost.lookups import child_rows, person_code
from whistlepost.store import Store
from whistlepost.values import add_months


def test_person_code_none_and_missing(store: Store) -> None:
    assert person_code(store, None) is None
    assert person_code(store, 999_999) is None


def test_person_code_resolves(store: Store) -> None:
    crew.add_person(store, ACTOR, code="DR01", name="Dan Driver")
    row = store.one("SELECT id FROM people WHERE code = 'DR01'")
    assert row is not None
    assert person_code(store, row["id"]) == "DR01"
    assert person_code(store, str(row["id"])) == "DR01"


def test_child_rows_orders_and_filters(store: Store) -> None:
    crew.add_person(store, ACTOR, code="DR01", name="Dan Driver")
    crew.add_person(store, ACTOR, code="GD01", name="Gail Guard")
    for code, role in (("DR01", "driver"), ("DR01", "fireman"), ("GD01", "guard")):
        crew.grant_competency(
            store,
            ACTOR,
            code,
            role=role,
            assessed_on=date(2026, 1, 1),
            expires_on=date(2027, 6, 1),
        )
    person = store.one("SELECT id FROM people WHERE code = 'DR01'")
    assert person is not None
    rows = child_rows(store, "competencies", "person_id", int(person["id"]), "role, id")
    assert [row["role"] for row in rows] == ["driver", "fireman"]


def test_child_rows_rejects_bad_identifiers(store: Store) -> None:
    with pytest.raises(ValidationError):
        child_rows(store, "competencies; DROP TABLE people", "person_id", 1, "id")
    with pytest.raises(ValidationError):
        child_rows(store, "competencies", "person_id OR 1=1", 1, "id")
    with pytest.raises(ValidationError):
        child_rows(store, "competencies", "person_id", 1, "id; DELETE")


@pytest.mark.parametrize(
    ("day", "months", "expected"),
    [
        (date(2026, 1, 15), 1, date(2026, 2, 15)),
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2024, 1, 31), 1, date(2024, 2, 29)),
        (date(2026, 3, 31), -1, date(2026, 2, 28)),
        (date(2026, 12, 15), 2, date(2027, 2, 15)),
        (date(2026, 6, 30), 12, date(2027, 6, 30)),
        (date(2026, 6, 30), 0, date(2026, 6, 30)),
        (date(2026, 1, 1), -13, date(2024, 12, 1)),
    ],
)
def test_add_months(day: date, months: int, expected: date) -> None:
    assert add_months(day, months) == expected
