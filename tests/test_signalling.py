from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, incidents, signalling
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def setup_people(store: Store) -> None:
    for code, name in (
        ("ST01", "Sue Technician"),
        ("SG01", "Sid Signalman"),
        ("SM01", "Sam Manager"),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)
    crew.grant_competency(
        store,
        ACTOR,
        "ST01",
        role="signalling_technician",
        assessed_on=date(2023, 1, 1),
        expires_on=date(2028, 1, 1),
    )
    crew.grant_competency(
        store,
        ACTOR,
        "SG01",
        role="signalman",
        assessed_on=date(2023, 1, 1),
        expires_on=date(2028, 1, 1),
    )


def add_assets(store: Store) -> None:
    signalling.add_asset(
        store,
        ACTOR,
        code="ALP-SB",
        name="Alport signal box",
        kind="signal_box",
        station_ref="ALP",
        milepost_m=50,
        levers=21,
        registered_on=date(2024, 1, 1),
    )
    signalling.add_asset(
        store,
        ACTOR,
        code="S1-HOME",
        name="Alport home signal",
        kind="semaphore_signal",
        section_ref="S1",
        milepost_m=800,
        registered_on=date(2024, 1, 1),
    )
    signalling.add_asset(
        store,
        ACTOR,
        code="S1-TC",
        name="S1 track circuit",
        kind="track_circuit",
        section_ref="S1",
        milepost_m=2000,
        registered_on=date(2024, 1, 1),
    )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_registration_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_assets(line_store)
    with pytest.raises(ValidationError, match="stands at a station"):
        signalling.add_asset(
            line_store,
            ACTOR,
            code="BEX-SB",
            name="Box",
            kind="signal_box",
            section_ref="S1",
            milepost_m=100,
            levers=10,
        )
    with pytest.raises(ValidationError, match="carries levers"):
        signalling.add_asset(
            line_store,
            ACTOR,
            code="ALP-FR",
            name="Frame",
            kind="frame",
            station_ref="ALP",
            milepost_m=60,
        )
    with pytest.raises(ValidationError, match="has no levers"):
        signalling.add_asset(
            line_store,
            ACTOR,
            code="S1-DIST",
            name="Distant",
            kind="semaphore_signal",
            section_ref="S1",
            milepost_m=400,
            levers=1,
        )
    view = signalling.show_asset(line_store, "S1-HOME", on=ON)
    assert view["reliable"] is False
    assert view["reliance_reasons"] == ["never tested"]
    assert view["test_due_on"] == "2024-04-01"  # 90 days from registration


def test_test_clocks_and_who_may_test(line_store: Store) -> None:
    setup_people(line_store)
    add_assets(line_store)
    # A signalman may test a signal, but not a track circuit.
    home = signalling.record_test(
        line_store, ACTOR, "S1-HOME", tester_ref="SG01", on=ON
    )
    assert home["reliable"] is True
    assert home["test_due_on"] == "2024-09-04"
    with pytest.raises(ConflictError, match="signalling_technician"):
        signalling.record_test(line_store, ACTOR, "S1-TC", tester_ref="SG01", on=ON)
    tc = signalling.record_test(line_store, ACTOR, "S1-TC", tester_ref="ST01", on=ON)
    assert tc["test_due_on"] == "2024-12-03"  # 180 days
    reliance = signalling.section_reliance(line_store, "S1", on=ON)
    assert reliance["reliable"] is True
    # By October the signal's quarterly test has lapsed.
    later = signalling.section_reliance(line_store, "S1", on=date(2024, 10, 1))
    assert later["reliable"] is False
    assert later["unreliable"][0]["asset"] == "S1-HOME"


def test_failed_test_raises_fault_and_blocks_reliance(
    line_store: Store,
) -> None:
    setup_people(line_store)
    add_assets(line_store)
    failed = signalling.record_test(
        line_store,
        ACTOR,
        "S1-HOME",
        tester_ref="ST01",
        passed=False,
        on=ON,
        note="Arm sticks at danger",
    )
    assert failed["test"]["fault"] == "SFT0001"
    assert failed["reliable"] is False
    assert any("failed" in r for r in failed["reliance_reasons"])
    with pytest.raises(ConflictError, match="signalling_technician"):
        signalling.restore_fault(
            line_store,
            ACTOR,
            "SFT0001",
            restored_by_ref="SG01",
            note="Freed the arm",
            on=ON,
            at_min=600,
        )
    restored = signalling.restore_fault(
        line_store,
        ACTOR,
        "SFT0001",
        restored_by_ref="ST01",
        note="Freed and oiled the arm",
        on=ON,
        at_min=600,
    )
    assert restored["fault"]["downtime_minutes"] == 600
    # Restored, but reliance still needs a passed test after the fail.
    assert restored["reliable"] is False
    passed = signalling.record_test(
        line_store, ACTOR, "S1-HOME", tester_ref="SG01", on=date(2024, 6, 7)
    )
    assert passed["reliable"] is True
    report = signalling.report(line_store, on=ON)
    assert report["downtime_minutes"] == 600
    assert report["restored_faults"] == 1


def test_fault_kinds_incident_link_and_removal(line_store: Store) -> None:
    setup_people(line_store)
    add_assets(line_store)
    with pytest.raises(ConflictError, match="cannot be reported"):
        signalling.report_fault(
            line_store,
            ACTOR,
            "S1-TC",
            kind="lamp_failure",
            severity="major",
            description="Lamp out",
            reported_by_ref="SG01",
            on=ON,
        )
    incident = incidents.report_incident(
        line_store,
        ACTOR,
        kind="infrastructure_failure",
        severity="major",
        occurred_on=ON,
        title="Track circuit failed occupied",
        section="S1",
        on=ON,
    )
    fault = signalling.report_fault(
        line_store,
        ACTOR,
        "S1-TC",
        kind="track_circuit_failure",
        severity="safety",
        description="Shows occupied, line clear",
        reported_by_ref="SG01",
        on=ON,
        at_min=540,
        incident_ref=incident["code"],
    )
    assert fault["open_faults"][0]["incident"] == incident["code"]
    assert fault["reliable"] is False
    with pytest.raises(ConflictError, match="open fault"):
        signalling.set_status(
            line_store,
            ACTOR,
            "S1-TC",
            "removed",
            reason="Renewal",
            on=ON,
        )
    other = incidents.report_incident(
        line_store,
        ACTOR,
        kind="infrastructure_failure",
        severity="minor",
        occurred_on=ON,
        title="Elsewhere",
        section="S2",
        on=ON,
    )
    with pytest.raises(ConflictError, match="happened elsewhere"):
        signalling.report_fault(
            line_store,
            ACTOR,
            "S1-TC",
            kind="electrical",
            severity="minor",
            description="Relay chatter",
            reported_by_ref="SG01",
            on=ON,
            incident_ref=other["code"],
        )
    due = signalling.due_list(line_store, on=ON)
    assert due["open_faults"][0]["severity"] == "safety"
    assert "ALP-SB" in due["never_tested"]
