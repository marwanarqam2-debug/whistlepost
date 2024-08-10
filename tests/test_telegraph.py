from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, telegraph
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def setup_people(store: Store) -> None:
    crew.add_person(store, ACTOR, code="ST01", name="Sue Tech")
    crew.grant_competency(
        store,
        ACTOR,
        "ST01",
        role="signalling_technician",
        assessed_on=date(2024, 1, 1),
        expires_on=date(2025, 1, 1),
    )
    crew.add_person(store, ACTOR, code="SM01", name="Sam Signalman")


def add_circuits(store: Store) -> None:
    telegraph.add_circuit(
        store,
        ACTOR,
        code="ALP-BEX-BELL",
        name="Alport-Bexhill block bell",
        kind="block_bell",
        station_a_ref="ALP",
        station_b_ref="BEX",
        pairs=2,
        spare_pairs=1,
        commissioned_on=date(2024, 1, 1),
    )
    telegraph.add_circuit(
        store,
        ACTOR,
        code="ALP-BEX-TEL",
        name="Alport-Bexhill telephone",
        kind="telephone",
        station_a_ref="ALP",
        station_b_ref="BEX",
        pairs=4,
        spare_pairs=2,
        commissioned_on=date(2024, 1, 1),
    )


def test_registration_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_circuits(line_store)
    view = telegraph.show_circuit(line_store, "ALP-BEX-BELL", on=ON)
    assert view["length_m"] == 6400
    assert view["reliable"] is False  # never tested
    with pytest.raises(ValidationError, match="two different"):
        telegraph.add_circuit(
            line_store,
            ACTOR,
            code="LOOP",
            name="Loop",
            kind="telephone",
            station_a_ref="ALP",
            station_b_ref="ALP",
        )
    with pytest.raises(ValidationError, match="spare"):
        telegraph.add_circuit(
            line_store,
            ACTOR,
            code="X1",
            name="X",
            kind="telephone",
            station_a_ref="ALP",
            station_b_ref="BEX",
            pairs=1,
            spare_pairs=2,
        )
    with pytest.raises(ConflictError, match="already exists"):
        add_circuits(line_store)


def test_test_verdicts_and_reliance(line_store: Store) -> None:
    setup_people(line_store)
    add_circuits(line_store)
    with pytest.raises(ConflictError, match="competency"):
        telegraph.record_test(
            line_store,
            ACTOR,
            "ALP-BEX-BELL",
            tester_ref="SM01",
            insulation_mohm=50,
            loop_ohms=400,
            battery_tenths=120,
            on=ON,
        )
    view = telegraph.record_test(
        line_store,
        ACTOR,
        "ALP-BEX-BELL",
        tester_ref="ST01",
        insulation_mohm=50,
        loop_ohms=400,
        battery_tenths=120,
        on=ON,
    )
    assert view["test"]["verdict"] == "pass"
    assert view["reliable"] is True
    reliance = telegraph.pair_reliance(line_store, "BEX", "ALP", on=ON)
    assert reliance["reliable"] is True
    # Leaking insulation fails and raises a safety fault on a bell.
    view = telegraph.record_test(
        line_store,
        ACTOR,
        "ALP-BEX-BELL",
        tester_ref="ST01",
        insulation_mohm=1,
        loop_ohms=400,
        battery_tenths=120,
        on=date(2024, 6, 7),
        note="earth on the down side",
    )
    assert view["test"]["verdict"] == "fail"
    assert view["open_faults"][0]["severity"] == "safety"
    assert view["reliable"] is False
    fault = view["open_faults"][0]["code"]
    with pytest.raises(ConflictError, match="open fault"):
        telegraph.set_status(
            line_store, ACTOR, "ALP-BEX-BELL", "decommissioned", reason="renewed", on=ON
        )
    view = telegraph.restore_fault(
        line_store,
        ACTOR,
        fault,
        restored_by_ref="ST01",
        note="re-insulated joint",
        cost_cents=12000,
        on=date(2024, 6, 8),
    )
    assert view["fault"]["days_open"] == 1
    assert view["restoration_cost_cents"] == 12000


def test_faults_due_and_report(line_store: Store) -> None:
    setup_people(line_store)
    add_circuits(line_store)
    telegraph.record_test(
        line_store,
        ACTOR,
        "ALP-BEX-TEL",
        tester_ref="ST01",
        insulation_mohm=50,
        loop_ohms=400,
        battery_tenths=480,
        on=ON,
    )
    view = telegraph.report_fault(
        line_store,
        ACTOR,
        "ALP-BEX-TEL",
        kind="storm_damage",
        severity="major",
        description="pole down at milepost 3",
        reported_by_ref="SM01",
        on=ON,
    )
    assert view["fault"]["code"] == "WFT0001"
    assert view["reliable"] is False
    due = telegraph.due_list(line_store, on=date(2024, 7, 1))
    assert due["overdue_faults"][0]["code"] == "WFT0001"
    assert "ALP-BEX-BELL" in due["never_tested"]
    report = telegraph.report(line_store, on=ON)
    assert report["circuits"] == 2
    assert report["by_kind"] == {"block_bell": 1, "telephone": 1}
    assert report["spare_pairs"] == 3
    with pytest.raises(ValidationError):
        telegraph.list_circuits(line_store, kind="smoke_signal", on=ON)


def test_advisory_verdict_and_status_cycle(line_store: Store) -> None:
    setup_people(line_store)
    add_circuits(line_store)
    # Insulation above the 2 Mohm floor but under three times it:
    # usable, with an advisory verdict, and no fault raised.
    view = telegraph.record_test(
        line_store,
        ACTOR,
        "ALP-BEX-BELL",
        tester_ref="ST01",
        insulation_mohm=4,
        loop_ohms=400,
        battery_tenths=120,
        on=ON,
    )
    assert view["test"]["verdict"] == "advisory"
    assert view["reliable"] is True
    assert view["open_faults"] == []
    view = telegraph.set_status(
        line_store,
        ACTOR,
        "ALP-BEX-BELL",
        "out_of_use",
        reason="pole renewal",
        on=ON,
    )
    assert view["reliable"] is False
    assert telegraph.pair_reliance(line_store, "ALP", "BEX", on=ON)["reliable"] is False
    view = telegraph.set_status(
        line_store,
        ACTOR,
        "ALP-BEX-BELL",
        "in_use",
        reason="renewal done",
        on=ON,
    )
    assert view["reliable"] is True
    with pytest.raises(ValidationError, match="two different"):
        telegraph.pair_reliance(line_store, "ALP", "ALP", on=ON)
    with pytest.raises(ValidationError, match="actor"):
        telegraph.add_circuit(
            line_store,
            None,
            code="X9",
            name="X",
            kind="telephone",
            station_a_ref="ALP",
            station_b_ref="BEX",
        )
