"""Shared helpers: batch lookups, child rows and values.add_months.

The block register and the fencing list used to resolve every
foreign key they display row by row -- three queries per movement,
four-plus per boundary run.  The query-count tests below count the
SELECTs the sqlite trace hook sees, so the N+1 cannot quietly come
back as the register grows.
"""

from datetime import date

import pytest
from conftest import ACTOR
from test_block import accept, second_service
from test_crew import qualified
from test_fencing import add_runs, setup_people
from test_tickets import setup_train
from test_trains import ON

from whistlepost import block, crew, fencing
from whistlepost.errors import ValidationError
from whistlepost.lookups import child_rows, person_code, rows_by_id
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


def _count_selects(store: Store, fn: object) -> tuple[object, int]:
    seen: list[str] = []
    store.conn.set_trace_callback(seen.append)
    try:
        result = fn()  # type: ignore[operator]
    finally:
        store.conn.set_trace_callback(None)
    selects = [sql for sql in seen if sql.lstrip().upper().startswith("SELECT")]
    return result, len(selects)


def test_rows_by_id_batches_and_dedupes(line_store: Store) -> None:
    rows = rows_by_id(line_store, "stations", [3, 1, 1, 999])
    assert sorted(rows) == [1, 3]
    assert rows[1]["code"] == "ALP"
    assert rows_by_id(line_store, "stations", []) == {}
    with pytest.raises(ValidationError):
        rows_by_id(line_store, "stations; DROP TABLE stations", [1])


def test_block_list_query_count_is_constant(line_store: Store) -> None:
    setup_train(line_store)
    qualified(line_store, "SG01", "signalman")
    accept(line_store)
    block.enter_section(line_store, ACTOR, movement_ref="BLK0001", entered_min=540)
    block.clear_section(line_store, ACTOR, movement_ref="BLK0001", cleared_min=551)
    second_service(line_store)
    accept(line_store, service_ref="2A02", accepted_min=10 * 60 + 55)
    views, queries = _count_selects(
        line_store, lambda: block.list_movements(line_store)
    )
    assert len(views) == 2  # type: ignore[arg-type]
    # The movements plus one batched query each for sections,
    # services and people -- however many rows there are.
    assert queries == 4
    report, queries = _count_selects(
        line_store,
        lambda: block.block_report(line_store, from_date=ON, to_date=ON),
    )
    assert report["movements"] == 2  # type: ignore[index]
    assert queries == 4
    filtered = block.list_movements(line_store, section_ref="S1", status="cleared")
    assert [view["code"] for view in filtered] == ["BLK0001"]
    assert block.list_movements(line_store, on=date(2026, 6, 7)) == []


def test_fencing_list_query_count_is_constant(line_store: Store) -> None:
    setup_people(line_store)
    add_runs(line_store)
    views, queries = _count_selects(
        line_store, lambda: fencing.list_runs(line_store, on=date(2026, 6, 6))
    )
    assert len(views) == 3  # type: ignore[arg-type]
    # Runs, sections, stations, inspections, breaches, renewals.
    assert queries == 6
    hedge = fencing.list_runs(line_store, kind="hedge", on=date(2026, 6, 6))
    assert [view["code"] for view in hedge] == ["ALP-HEDGE"]
    empty, queries = _count_selects(
        line_store,
        lambda: fencing.list_runs(line_store, kind="wall", on=date(2026, 6, 6)),
    )
    assert empty == []
    assert queries == 1


def test_station_code_shared_helper(line_store: Store) -> None:
    from whistlepost.lookups import CodeBook, station_code

    assert station_code(line_store, None) is None
    assert station_code(line_store, 999_999) is None
    row = line_store.one("SELECT id FROM stations WHERE code = 'BEX'")
    assert row is not None
    assert station_code(line_store, row["id"]) == "BEX"
    codes = CodeBook(line_store, {"stations": [row["id"]]})
    assert station_code(line_store, row["id"], codes) == "BEX"
    assert person_code(line_store, None, codes) is None
