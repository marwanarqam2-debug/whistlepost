from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, keys
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2024, 1, 5)


def setup_locks(store: Store) -> None:
    crew.add_person(store, ACTOR, code="JD01", name="Jo Driver")
    crew.add_person(store, ACTOR, code="SM01", name="Sam Manager")
    keys.add_lock(
        store,
        ACTOR,
        code="ALP-SB",
        name="Alport signal box",
        kind="signal_box",
        station_ref="ALP",
        max_copies=2,
        rekey_cost_cents=12_000,
    )
    keys.cut_key(store, ACTOR, "ALP-SB", serial="A1", authoriser_ref="SM01", on=ON)
    keys.cut_key(store, ACTOR, "ALP-SB", serial="A2", authoriser_ref="SM01", on=ON)


def test_cutting_is_capped_and_authorised(line_store: Store) -> None:
    setup_locks(line_store)
    view = keys.show_lock(line_store, "ALP-SB")
    assert view["station"] == "ALP"
    assert view["live_copies"] == 2
    assert view["needs_rekey"] is False
    with pytest.raises(ConflictError, match="its cap"):
        keys.cut_key(
            line_store,
            ACTOR,
            "ALP-SB",
            serial="A3",
            authoriser_ref="SM01",
            on=ON,
        )
    keys.destroy_key(line_store, ACTOR, "KEY0002", witness_ref="SM01", on=ON)
    with pytest.raises(ConflictError, match="already stamped"):
        keys.cut_key(
            line_store,
            ACTOR,
            "ALP-SB",
            serial="a1",
            authoriser_ref="SM01",
            on=ON,
        )
    cut = keys.cut_key(
        line_store, ACTOR, "ALP-SB", serial="A3", authoriser_ref="SM01", on=ON
    )
    assert cut["status"] == "in_safe"
    with pytest.raises(ValidationError, match="kind must be"):
        keys.add_lock(line_store, ACTOR, code="X1", name="Nope", kind="vault")
    with pytest.raises(NotFoundError):
        keys.show_key(line_store, "KEY9999")


def test_issue_return_and_overdue(line_store: Store) -> None:
    setup_locks(line_store)
    issue = keys.issue_key(
        line_store,
        ACTOR,
        "KEY0001",
        person_ref="JD01",
        due_on=date(2024, 12, 31),
        on=ON,
        purpose="Signalman",
    )
    assert issue["holder"] == "JD01"
    assert issue["overdue"] is False
    with pytest.raises(ConflictError, match="already holds"):
        keys.issue_key(
            line_store,
            ACTOR,
            "KEY0002",
            person_ref="JD01",
            due_on=date(2024, 12, 31),
            on=ON,
        )
    lock = keys.show_lock(line_store, "ALP-SB")
    assert lock["holders"][0]["person"] == "JD01"
    due = keys.due_list(line_store, on=date(2025, 1, 15))
    assert [k["code"] for k in due["overdue"]] == ["KEY0001"]
    assert [k["code"] for k in due["verification_due"]] == ["KEY0001"]
    verified = keys.verify_key(line_store, ACTOR, "KEY0001", on=date(2025, 1, 15))
    assert verified["verification_due"] is False
    returned = keys.return_key(line_store, ACTOR, "KEY0001", on=date(2025, 1, 20))
    assert returned["status"] == "in_safe"
    assert returned["holder"] is None
    damaged = keys.issue_key(
        line_store,
        ACTOR,
        "KEY0001",
        person_ref="SM01",
        due_on=date(2025, 6, 1),
        on=date(2025, 1, 21),
    )
    assert damaged["holder"] == "SM01"
    back = keys.return_key(
        line_store, ACTOR, "KEY0001", damaged=True, on=date(2025, 2, 1)
    )
    assert back["status"] == "destroyed"


def test_lost_key_forces_rekey(line_store: Store) -> None:
    setup_locks(line_store)
    keys.issue_key(
        line_store,
        ACTOR,
        "KEY0001",
        person_ref="JD01",
        due_on=date(2024, 12, 31),
        on=ON,
    )
    keys.issue_key(
        line_store,
        ACTOR,
        "KEY0002",
        person_ref="SM01",
        due_on=date(2024, 12, 31),
        on=ON,
    )
    lost = keys.report_lost(
        line_store,
        ACTOR,
        "KEY0001",
        on=date(2024, 3, 1),
        note="Dropped lineside",
    )
    assert lost["lock_needs_rekey"] is True
    assert lost["rekey_cost_cents"] == 12_000
    report = keys.report(line_store, on=date(2024, 3, 2))
    assert report["locks_needing_rekey"] == ["ALP-SB"]
    assert report["rekey_exposure_cents"] == 12_000
    # No new copies of a compromised generation.
    with pytest.raises(ConflictError, match="rekey it before"):
        keys.cut_key(
            line_store,
            ACTOR,
            "ALP-SB",
            serial="A9",
            authoriser_ref="SM01",
            on=date(2024, 3, 2),
        )
    rekeyed = keys.rekey_lock(
        line_store,
        ACTOR,
        "ALP-SB",
        reason="Key KEY0001 lost",
        on=date(2024, 3, 5),
    )
    assert rekeyed["generation"] == 2
    assert rekeyed["needs_rekey"] is False
    assert rekeyed["recalled_issues"] == 1  # Sam's old key recalled
    assert rekeyed["rekey_spent_cents"] == 12_000
    assert keys.show_key(line_store, "KEY0002")["status"] == "superseded"
    assert keys.show_key(line_store, "KEY0001")["status"] == "superseded"
    fresh = keys.cut_key(
        line_store,
        ACTOR,
        "ALP-SB",
        serial="A1",
        authoriser_ref="SM01",
        on=date(2024, 3, 6),
    )
    assert fresh["generation"] == 2
    report = keys.report(line_store, on=date(2024, 3, 7))
    assert report["rekeys_done"] == 1
    assert report["keys_by_status"]["superseded"] == 2


def test_retire_and_inactive_holder(line_store: Store) -> None:
    setup_locks(line_store)
    with pytest.raises(ConflictError, match="still live"):
        keys.retire_lock(line_store, ACTOR, "ALP-SB")
    keys.issue_key(
        line_store,
        ACTOR,
        "KEY0001",
        person_ref="JD01",
        due_on=date(2024, 12, 31),
        on=ON,
    )
    crew.set_person_status(line_store, ACTOR, "JD01", "left")
    due = keys.due_list(line_store, on=date(2024, 6, 1))
    assert [k["code"] for k in due["held_by_inactive"]] == ["KEY0001"]
    with pytest.raises(ConflictError, match="not active"):
        keys.issue_key(
            line_store,
            ACTOR,
            "KEY0002",
            person_ref="JD01",
            due_on=date(2024, 12, 31),
            on=ON,
        )
    keys.return_key(line_store, ACTOR, "KEY0001", on=date(2024, 6, 2))
    keys.destroy_key(line_store, ACTOR, "KEY0001", witness_ref="SM01", on=ON)
    keys.destroy_key(line_store, ACTOR, "KEY0002", witness_ref="SM01", on=ON)
    retired = keys.retire_lock(line_store, ACTOR, "ALP-SB")
    assert retired["status"] == "retired"
    rows = keys.list_keys(line_store, lock_ref="ALP-SB", status="destroyed")
    assert len(rows) == 2
    assert [
        lock["code"] for lock in keys.list_locks(line_store, kind="signal_box")
    ] == ["ALP-SB"]
