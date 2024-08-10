from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, radio
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="SIG01", name="Sue Signalman")
    crew.add_person(store, ACTOR, code="GRD01", name="Gus Guard")


def add_sets(store: Store) -> None:
    radio.add_set(
        store,
        ACTOR,
        code="BASE-ALP",
        kind="base",
        station_ref="ALP",
        channel=1,
        serial="BS-100",
        registered_on=ON,
    )
    radio.add_set(
        store,
        ACTOR,
        code="HAND-01",
        kind="handset",
        station_ref="ALP",
        channel=1,
        serial="HS-201",
        registered_on=ON,
    )
    radio.add_set(
        store,
        ACTOR,
        code="HAND-02",
        kind="handset",
        station_ref="ALP",
        channel=1,
        serial="HS-202",
        registered_on=ON,
    )


def pass_check(store: Store, code: str, on: date = ON, battery: int = 90) -> None:
    radio.record_check(
        store,
        ACTOR,
        code,
        by_ref="SIG01",
        result="pass",
        signal_bars=4,
        battery_percent=battery,
        on=on,
    )


def test_registration_rules(line_store: Store):
    setup_world(line_store)
    with pytest.raises(ValidationError, match="fixed at a station"):
        radio.add_set(line_store, ACTOR, code="BASE-X", kind="base")
    add_sets(line_store)
    with pytest.raises(ConflictError, match="talk"):
        radio.add_set(
            line_store,
            ACTOR,
            code="BASE-AL2",
            kind="base",
            station_ref="ALP",
            channel=1,
        )
    # A second base set on another channel is fine.
    radio.add_set(
        line_store,
        ACTOR,
        code="BASE-AL2",
        kind="base",
        station_ref="ALP",
        channel=2,
        registered_on=ON,
    )
    with pytest.raises(NotFoundError):
        radio.show_set(line_store, "NOPE")


def test_fitness_is_derived_from_checks(line_store: Store):
    setup_world(line_store)
    add_sets(line_store)
    view = radio.show_set(line_store, "HAND-01", on=ON)
    assert view["fit"] is False
    assert "never checked" in view["fitness_reasons"]
    pass_check(line_store, "HAND-01")
    view = radio.show_set(line_store, "HAND-01", on=ON)
    assert view["fit"] is True
    assert view["check_due_on"] == "2024-06-13"
    # A week later the check has lapsed.
    view = radio.show_set(line_store, "HAND-01", on=date(2024, 6, 20))
    assert view["fit"] is False
    # A flat battery at the check is not fit to start a shift.
    pass_check(line_store, "HAND-02", battery=10)
    view = radio.show_set(line_store, "HAND-02", on=ON)
    assert view["fit"] is False
    assert any("battery" in reason for reason in view["fitness_reasons"])


def test_issue_only_fit_handsets_to_one_person(line_store: Store):
    setup_world(line_store)
    add_sets(line_store)
    pass_check(line_store, "BASE-ALP", battery=100)
    with pytest.raises(ValidationError, match="only handsets"):
        radio.issue_set(line_store, ACTOR, "BASE-ALP", holder_ref="GRD01", on=ON)
    with pytest.raises(ConflictError, match="not fit to issue"):
        radio.issue_set(line_store, ACTOR, "HAND-01", holder_ref="GRD01", on=ON)
    pass_check(line_store, "HAND-01")
    view = radio.issue_set(line_store, ACTOR, "HAND-01", holder_ref="GRD01", on=ON)
    assert view["issued_to"] == {"person": "GRD01", "since": "2024-06-06"}
    with pytest.raises(ConflictError, match="already issued"):
        radio.issue_set(line_store, ACTOR, "HAND-01", holder_ref="SIG01", on=ON)
    view = radio.return_set(line_store, ACTOR, "HAND-01", on=ON)
    assert view["issued_to"] is None
    with pytest.raises(ConflictError, match="not issued out"):
        radio.return_set(line_store, ACTOR, "HAND-01", on=ON)


def test_returned_damaged_raises_a_fault(line_store: Store):
    setup_world(line_store)
    add_sets(line_store)
    pass_check(line_store, "HAND-01")
    radio.issue_set(line_store, ACTOR, "HAND-01", holder_ref="GRD01", on=ON)
    with pytest.raises(ValidationError, match="what is damaged"):
        radio.return_set(line_store, ACTOR, "HAND-01", condition_in="damaged", on=ON)
    view = radio.return_set(
        line_store,
        ACTOR,
        "HAND-01",
        condition_in="damaged",
        on=ON,
        note="dropped on the platform; case cracked",
    )
    assert view["status"] == "faulty"
    assert view["open_faults"][0]["severity"] == "major"
    assert view["open_faults"][0]["due_on"] == "2024-06-13"
    assert view["fit"] is False


def test_failed_check_faults_and_repair_needs_proving(line_store: Store):
    setup_world(line_store)
    add_sets(line_store)
    pass_check(line_store, "HAND-01")
    with pytest.raises(ValidationError, match="what failed"):
        radio.record_check(
            line_store, ACTOR, "HAND-01", by_ref="SIG01", result="fail", on=ON
        )
    view = radio.record_check(
        line_store,
        ACTOR,
        "HAND-01",
        by_ref="SIG01",
        result="fail",
        signal_bars=0,
        on=ON,
        note="no transmit; aerial socket loose",
    )
    assert view["status"] == "faulty"
    fault_code = view["open_faults"][0]["code"]
    view = radio.remedy_fault(
        line_store,
        ACTOR,
        fault_code,
        by_ref="SIG01",
        remedy_note="aerial socket resoldered",
        cost_cents=1500,
        on=date(2024, 6, 8),
    )
    # Repaired is not proved: still faulty until a check passes.
    assert view["status"] == "faulty"
    assert view["open_faults"] == []
    view = radio.record_check(
        line_store,
        ACTOR,
        "HAND-01",
        by_ref="SIG01",
        result="pass",
        signal_bars=5,
        battery_percent=95,
        on=date(2024, 6, 8),
    )
    assert view["status"] == "in_service"
    assert view["fit"] is True
    with pytest.raises(ConflictError, match="already remedied"):
        radio.remedy_fault(
            line_store,
            ACTOR,
            fault_code,
            by_ref="SIG01",
            remedy_note="again",
            on=date(2024, 6, 9),
        )


def test_pass_with_no_signal_is_refused(line_store: Store):
    setup_world(line_store)
    add_sets(line_store)
    with pytest.raises(ValidationError, match="has not passed"):
        radio.record_check(
            line_store,
            ACTOR,
            "HAND-01",
            by_ref="SIG01",
            result="pass",
            signal_bars=0,
            on=ON,
        )


def test_coverage_dead_spots_and_retest_clock(line_store: Store):
    setup_world(line_store)
    add_sets(line_store)
    # Neither section tested: both owe a test.
    report = radio.coverage_report(line_store, on=ON)
    assert report["tests_overdue"] == ["S1", "S2"]
    with pytest.raises(ValidationError, match="where exactly"):
        radio.record_coverage(
            line_store, ACTOR, "S2", by_ref="SIG01", signal_bars=1, on=ON
        )
    view = radio.record_coverage(
        line_store,
        ACTOR,
        "S2",
        by_ref="SIG01",
        signal_bars=1,
        set_ref="HAND-01",
        on=ON,
        note="signal dies in Cinderford cutting",
    )
    assert view["dead_spot"] is True
    radio.record_coverage(line_store, ACTOR, "S1", by_ref="SIG01", signal_bars=5, on=ON)
    report = radio.coverage_report(line_store, on=ON)
    assert report["dead_spots"] == ["S2"]
    assert report["tests_overdue"] == []
    # Half a year on, both sections owe a retest.
    report = radio.coverage_report(line_store, on=date(2025, 1, 1))
    assert report["tests_overdue"] == ["S1", "S2"]
    # A better retest clears the dead spot verdict.
    radio.record_coverage(
        line_store,
        ACTOR,
        "S2",
        by_ref="SIG01",
        signal_bars=4,
        on=date(2024, 9, 1),
        note="repeater moved to the hill",
    )
    report = radio.coverage_report(line_store, on=date(2024, 9, 2))
    assert report["dead_spots"] == []


def test_withdrawal_gates_and_report(line_store: Store):
    setup_world(line_store)
    add_sets(line_store)
    pass_check(line_store, "HAND-01")
    radio.issue_set(line_store, ACTOR, "HAND-01", holder_ref="GRD01", on=ON)
    with pytest.raises(ConflictError, match="issued out"):
        radio.set_status(
            line_store, ACTOR, "HAND-01", "withdrawn", reason="end of life", on=ON
        )
    radio.return_set(line_store, ACTOR, "HAND-01", on=ON)
    view = radio.set_status(
        line_store, ACTOR, "HAND-01", "withdrawn", reason="end of life", on=ON
    )
    assert view["status"] == "withdrawn"
    report = radio.report(line_store, on=ON)
    assert report["sets"] == 3
    assert report["by_kind"] == {"base": 1, "handset": 2}
    assert report["issues"] == 1
    due = radio.due_list(line_store, on=ON)
    # BASE-ALP and HAND-02 were never checked; both sections untested.
    assert {entry["set"] for entry in due["unfit_sets"]} == {"BASE-ALP", "HAND-02"}
    assert due["coverage_tests_overdue"] == ["S1", "S2"]
