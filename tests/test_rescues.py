from datetime import date, datetime

import pytest
from conftest import ACTOR

from whistlepost import crew, line, rescues, stock, trains
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

DAY = date(2024, 9, 5)


def at(hour: int, minute: int, day: int = 5) -> datetime:
    return datetime(2024, 9, day, hour, minute)


def setup_people(store: Store) -> None:
    people = (
        ("SM01", "Sue Stationmaster", "station_master"),
        ("GD01", "Gail Guard", "guard"),
        ("SG01", "Sid Signalman", "signalman"),
        ("DR01", "Dan Driver", "driver"),
        ("DR02", "Dee Driver", "driver"),
        ("FM01", "Flo Fireman", "fireman"),
    )
    for code, name, role in people:
        crew.add_person(store, ACTOR, code=code, name=name)
        crew.grant_competency(
            store,
            ACTOR,
            code,
            role=role,
            assessed_on=date(2024, 1, 1),
            expires_on=date(2025, 6, 1),
        )
    crew.add_person(store, ACTOR, code="XX01", name="Xan Nobody")
    for section in ("S1", "S2"):
        crew.grant_route_knowledge(
            store, ACTOR, "DR01", section_ref=section, expires_on=date(2025, 6, 1)
        )


def add_loco(store: Store, number: str, **kw: object) -> None:
    args: dict = {
        "kind": "diesel",
        "wheel_arrangement": "B",
        "weight_kg": 40_000,
        "max_trailing_kg": 150_000,
        "max_speed_kmh": 60,
        "tractive_effort_deci_kn": 900,
        "exam_due": date(2025, 12, 1),
    }
    args.update(kw)
    stock.add_locomotive(store, ACTOR, number=number, **args)  # type: ignore[arg-type]
    stock.set_locomotive_status(store, ACTOR, number, "operational", on=DAY)


def setup_railway(store: Store) -> None:
    """Failed steam train SVC1 plus rescue engines of varying worth."""
    setup_people(store)
    add_loco(
        store,
        "7820",
        kind="steam",
        wheel_arrangement="4-6-0",
        weight_kg=64_500,
        max_trailing_kg=200_000,
        boiler_cert_expires=date(2025, 12, 1),
    )
    add_loco(store, "8137")  # capable diesel rescue engine
    add_loco(store, "D99", weight_kg=20_000, max_trailing_kg=50_000)  # too weak
    add_loco(
        store,
        "5555",
        kind="steam",
        wheel_arrangement="0-6-0",
        weight_kg=50_000,
        max_trailing_kg=180_000,
        boiler_cert_expires=date(2025, 12, 1),
    )
    add_loco(store, "D98")
    stock.set_locomotive_status(store, ACTOR, "D98", "maintenance", on=DAY)
    for number in ("C1", "C2"):
        stock.add_vehicle(
            store,
            ACTOR,
            number=number,
            kind="carriage",
            weight_kg=30_000,
            length_m=17,
            brake_type="vacuum",
            exam_due=date(2025, 12, 1),
            seats=60,
        )
        stock.set_vehicle_status(store, ACTOR, number, "operational", on=DAY)
    trains.create_formation(
        store, ACTOR, code="F1", purpose="passenger", locomotive="7820"
    )
    trains.add_vehicle_to_formation(store, ACTOR, "F1", "C1")
    trains.add_vehicle_to_formation(store, ACTOR, "F1", "C2")
    trains.set_formation_status(store, ACTOR, "F1", "ready", on=DAY)
    trains.plan_service(
        store,
        ACTOR,
        code="SVC1",
        service_date=DAY,
        formation_ref="F1",
        from_station="ALP",
        to_station="CIN",
        depart_min=600,
        arrive_min=660,
    )
    trains.plan_service(
        store,
        ACTOR,
        code="SVC2",
        service_date=DAY,
        formation_ref="F1",
        from_station="CIN",
        to_station="ALP",
        depart_min=780,
        arrive_min=840,
    )


def report(store: Store, **kw: object) -> dict:
    args: dict = {
        "service_ref": "SVC1",
        "section_ref": "S1",
        "chainage_m": 3200,
        "cause": "loco_failure",
        "passengers_aboard": 80,
        "vulnerable_aboard": 6,
        "description": "Injector failure, no steam",
        "reported_by_ref": "GD01",
        "at": at(10, 20),
    }
    args.update(kw)
    return rescues.report_rescue(store, ACTOR, **args)  # type: ignore[arg-type]


def assess_and_authorise(
    store: Store, code: str = "RES0001", valid_minutes: int = 120
) -> None:
    rescues.assess(
        store,
        ACTOR,
        code,
        assessed_by_ref="SM01",
        haul_to_station_ref="BEX",
        estimated_clear_minutes=90,
        at=at(10, 35),
    )
    rescues.issue_authority(
        store,
        ACTOR,
        code,
        issued_by_ref="SG01",
        valid_minutes=valid_minutes,
        at=at(10, 40),
    )


def dispatch(store: Store, code: str = "RES0001", **kw: object) -> dict:
    args: dict = {
        "rescue_loco_ref": "8137",
        "driver_ref": "DR01",
        "at": at(10, 50),
    }
    args.update(kw)
    return rescues.dispatch(store, ACTOR, code, **args)  # type: ignore[arg-type]


def drive_to_reopened(store: Store, code: str = "RES0001") -> dict:
    """The happy path from report to a reopened line."""
    assess_and_authorise(store, code)
    dispatch(store, code)
    rescues.couple(store, ACTOR, code, at=at(11, 15))
    rescues.haul_clear(store, ACTOR, code, cleared_to_station_ref="BEX", at=at(11, 50))
    rescues.surrender_authority(store, ACTOR, code, at=at(11, 55))
    return rescues.reopen_line(
        store, ACTOR, code, reopened_by_ref="SG01", at=at(12, 10)
    )


def test_report_rules(line_store: Store) -> None:
    setup_railway(line_store)
    view = report(line_store)
    assert view["code"] == "RES0001"
    assert view["status"] == "reported"
    assert view["failed_locomotive"] == "7820"
    # 64.5t engine + two 30t carriages; only the carriages brake.
    assert view["failed_train_weight_kg"] == 124_500
    assert view["braked_weight_kg"] == 60_000
    assert view["passengers"]["remaining"] == 80
    assert view["passengers"]["vulnerable_remaining"] == 6
    # The same service, and the same occupied section, refuse a second.
    with pytest.raises(ConflictError, match="already has live rescue"):
        report(line_store, at=at(10, 25))
    with pytest.raises(ValidationError, match="actor"):
        rescues.report_rescue(
            line_store,
            None,
            service_ref="SVC2",
            section_ref="S2",
            chainage_m=100,
            cause="medical",
            passengers_aboard=10,
            at=at(13, 5),
        )


def test_report_validation(line_store: Store) -> None:
    setup_railway(line_store)
    line.add_station(line_store, ACTOR, code="DUN", name="Dunmere", milepost_m=16000)
    line.add_section(
        line_store,
        ACTOR,
        code="S3",
        from_station="CIN",
        to_station="DUN",
        length_m=4200,
        gradient_denominator=25,
        speed_limit_kmh=25,
    )
    with pytest.raises(ValidationError, match="not on the route"):
        report(line_store, section_ref="S3")
    with pytest.raises(ValidationError, match="beyond section"):
        report(line_store, chainage_m=6401)
    with pytest.raises(ValidationError, match="seats 120"):
        report(line_store, passengers_aboard=121)
    with pytest.raises(ValidationError, match="cannot outnumber"):
        report(line_store, vulnerable_aboard=81)
    with pytest.raises(ValidationError, match="outside"):
        report(line_store, at=at(8, 0))
    with pytest.raises(ValidationError, match="cause"):
        report(line_store, cause="act_of_god")
    # A cancelled service cannot then fail.
    trains.set_service_status(line_store, ACTOR, "SVC1", "cancelled", on=DAY)
    with pytest.raises(ConflictError, match="is cancelled"):
        report(line_store)


def test_lifecycle_transitions(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    with pytest.raises(TransitionError, match="cannot go from reported"):
        dispatch(line_store)
    with pytest.raises(TransitionError, match="cannot go from reported"):
        rescues.couple(line_store, ACTOR, "RES0001", at=at(10, 30))
    with pytest.raises(TransitionError, match="cannot go from reported"):
        rescues.close(line_store, ACTOR, "RES0001", at=at(10, 30))
    with pytest.raises(ConflictError, match="holds none of"):
        rescues.assess(
            line_store, ACTOR, "RES0001", assessed_by_ref="XX01", at=at(10, 35)
        )
    with pytest.raises(ValidationError, match="not an end of section"):
        rescues.assess(
            line_store,
            ACTOR,
            "RES0001",
            assessed_by_ref="SM01",
            haul_to_station_ref="CIN",
            at=at(10, 35),
        )
    assess_and_authorise(line_store)
    with pytest.raises(TransitionError, match="already assessed"):
        rescues.assess(
            line_store, ACTOR, "RES0001", assessed_by_ref="SM01", at=at(10, 45)
        )
    dispatch(line_store)
    with pytest.raises(TransitionError, match="cannot go from dispatched"):
        rescues.cancel_rescue(
            line_store, ACTOR, "RES0001", reason="recovered", at=at(11, 0)
        )
    with pytest.raises(TransitionError, match="cannot go from dispatched"):
        rescues.haul_clear(
            line_store, ACTOR, "RES0001", cleared_to_station_ref="BEX", at=at(11, 0)
        )
    with pytest.raises(FitnessError, match="brake test"):
        rescues.couple(
            line_store, ACTOR, "RES0001", brake_test_passed=False, at=at(11, 15)
        )
    rescues.couple(line_store, ACTOR, "RES0001", at=at(11, 15))
    with pytest.raises(ConflictError, match="assessment said haul clear to BEX"):
        rescues.haul_clear(
            line_store, ACTOR, "RES0001", cleared_to_station_ref="ALP", at=at(11, 50)
        )
    rescues.haul_clear(
        line_store, ACTOR, "RES0001", cleared_to_station_ref="BEX", at=at(11, 50)
    )
    # The token is still out: the line does not reopen around it.
    with pytest.raises(ConflictError, match="still out"):
        rescues.reopen_line(
            line_store, ACTOR, "RES0001", reopened_by_ref="SG01", at=at(12, 0)
        )
    rescues.surrender_authority(line_store, ACTOR, "RES0001", at=at(11, 55))
    view = rescues.reopen_line(
        line_store, ACTOR, "RES0001", reopened_by_ref="SG01", at=at(12, 10)
    )
    assert view["status"] == "line_reopened"
    assert view["delay_minutes"] == 110
    assert view["minutes_to_dispatch"] == 30
    assert view["minutes_to_reopen"] == 110


def test_authority_expiry_gate(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    rescues.assess(
        line_store,
        ACTOR,
        "RES0001",
        assessed_by_ref="SM01",
        haul_to_station_ref="BEX",
        at=at(10, 35),
    )
    # No authority at all: dispatch into the occupied section refused.
    with pytest.raises(ConflictError, match="no active authority"):
        dispatch(line_store)
    with pytest.raises(ConflictError, match="holds no signalman"):
        rescues.issue_authority(
            line_store, ACTOR, "RES0001", issued_by_ref="GD01", at=at(10, 40)
        )
    view = rescues.issue_authority(
        line_store,
        ACTOR,
        "RES0001",
        issued_by_ref="SG01",
        valid_minutes=30,
        at=at(10, 40),
    )
    assert view["issued_authority"]["code"] == "AUTH0001"
    assert view["issued_authority"]["expires_at"] == "2024-09-05T11:10"
    # Expired by dispatch time.
    with pytest.raises(ConflictError, match="expired"):
        dispatch(line_store, at=at(11, 15))
    # Renewal supersedes; the old authority stays on the record.
    view = rescues.issue_authority(
        line_store,
        ACTOR,
        "RES0001",
        issued_by_ref="SG01",
        valid_minutes=45,
        at=at(11, 16),
    )
    assert view["issued_authority"]["code"] == "AUTH0002"
    dispatch(line_store, at=at(11, 20))
    # Coupling after the renewed authority lapses is blocked too.
    with pytest.raises(ConflictError, match="expired"):
        rescues.couple(line_store, ACTOR, "RES0001", at=at(12, 5))
    compliance = rescues.compliance(line_store, "RES0001", now=at(12, 5))
    assert compliance["authority_in_date"] is False
    assert any("expired" in p for p in compliance["problems"])
    rescues.issue_authority(
        line_store,
        ACTOR,
        "RES0001",
        issued_by_ref="SG01",
        authority_type="pilotman",
        valid_minutes=120,
        at=at(12, 6),
    )
    rescues.couple(line_store, ACTOR, "RES0001", at=at(12, 15))
    shown = rescues.show_rescue(line_store, "RES0001", now=at(12, 15))
    assert [a["status"] for a in shown["authorities"]] == [
        "superseded",
        "superseded",
        "active",
    ]


def test_dispatch_refusals(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    assess_and_authorise(line_store)
    with pytest.raises(FitnessError, match="cannot rescue itself"):
        dispatch(line_store, rescue_loco_ref="7820")
    with pytest.raises(FitnessError, match="status is maintenance"):
        dispatch(line_store, rescue_loco_ref="D98")
    # 124.5t of dead train against a 50t trailing limit.
    with pytest.raises(FitnessError, match="may haul 50.0t"):
        dispatch(line_store, rescue_loco_ref="D99")
    with pytest.raises(ConflictError, match="route knowledge"):
        dispatch(line_store, driver_ref="DR02")
    with pytest.raises(ValidationError, match="needs a fireman"):
        dispatch(line_store, rescue_loco_ref="5555")
    with pytest.raises(ValidationError, match="same person"):
        dispatch(line_store, rescue_loco_ref="5555", fireman_ref="DR01")
    view = dispatch(line_store, rescue_loco_ref="5555", fireman_ref="FM01")
    assert view["rescue_locomotive"] == "5555"
    assert view["haulage"]["dead_train_kg"] == 124_500
    assert view["haulage"]["effective_limit_kg"] == 180_000


def test_gradient_reduces_trailing_limit() -> None:
    loco = {"max_trailing_kg": 150_000}
    assert (
        rescues.effective_trailing_limit_kg(loco, {"gradient_denominator": 0})
        == 150_000
    )
    assert (
        rescues.effective_trailing_limit_kg(loco, {"gradient_denominator": 75})
        == 150_000
    )
    # 1 in 25 halves the limit a 1-in-50 rating assumes.
    assert (
        rescues.effective_trailing_limit_kg(loco, {"gradient_denominator": 25})
        == 75_000
    )


def test_brake_force_refusal(line_store: Store) -> None:
    setup_people(line_store)
    add_loco(
        line_store,
        "9001",
        kind="steam",
        wheel_arrangement="2-8-0",
        weight_kg=90_000,
        max_trailing_kg=300_000,
        boiler_cert_expires=date(2025, 12, 1),
    )
    add_loco(line_store, "D77", weight_kg=20_000, max_trailing_kg=300_000)
    for number in ("W1", "W2"):
        stock.add_vehicle(
            line_store,
            ACTOR,
            number=number,
            kind="wagon",
            weight_kg=40_000,
            length_m=10,
            brake_type="hand",
            exam_due=date(2025, 12, 1),
            payload_kg=20_000,
        )
        stock.set_vehicle_status(line_store, ACTOR, number, "operational", on=DAY)
    stock.add_vehicle(
        line_store,
        ACTOR,
        number="BV1",
        kind="brake_van",
        weight_kg=20_000,
        length_m=8,
        brake_type="hand",
        exam_due=date(2025, 12, 1),
    )
    stock.set_vehicle_status(line_store, ACTOR, "BV1", "operational", on=DAY)
    trains.create_formation(
        line_store, ACTOR, code="F9", purpose="freight", locomotive="9001"
    )
    for number in ("W1", "W2", "BV1"):
        trains.add_vehicle_to_formation(line_store, ACTOR, "F9", number)
    trains.set_formation_status(line_store, ACTOR, "F9", "ready", on=DAY)
    trains.plan_service(
        line_store,
        ACTOR,
        code="SVC9",
        service_date=DAY,
        formation_ref="F9",
        from_station="ALP",
        to_station="BEX",
        depart_min=900,
        arrive_min=940,
        kind="empty",
    )
    view = rescues.report_rescue(
        line_store,
        ACTOR,
        service_ref="SVC9",
        section_ref="S1",
        chainage_m=1000,
        cause="derailment",
        passengers_aboard=0,
        at=at(15, 10),
    )
    assert view["braked_weight_kg"] == 50_000  # hand brakes count half
    rescues.assess(
        line_store,
        ACTOR,
        "RES0001",
        assessed_by_ref="SM01",
        haul_to_station_ref="ALP",
        at=at(15, 25),
    )
    rescues.issue_authority(
        line_store, ACTOR, "RES0001", issued_by_ref="SG01", at=at(15, 30)
    )
    # Strong enough to pull 190t, nowhere near enough brake to stop it.
    with pytest.raises(FitnessError, match="braked weight ratio"):
        rescues.dispatch(
            line_store,
            ACTOR,
            "RES0001",
            rescue_loco_ref="D77",
            driver_ref="DR01",
            at=at(15, 40),
        )


def test_passenger_reconciliation(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    with pytest.raises(ConflictError, match="only 80 passengers remain"):
        rescues.detrain(
            line_store,
            ACTOR,
            "RES0001",
            count=81,
            supervised_by_ref="GD01",
            at=at(10, 45),
        )
    with pytest.raises(ValidationError, match="is supervised"):
        rescues.detrain(line_store, ACTOR, "RES0001", count=10, at=at(10, 45))
    with pytest.raises(ValidationError, match="names the station"):
        rescues.detrain(
            line_store, ACTOR, "RES0001", count=10, method="platform", at=at(10, 45)
        )
    view = rescues.detrain(
        line_store,
        ACTOR,
        "RES0001",
        count=50,
        vulnerable_count=4,
        supervised_by_ref="GD01",
        at=at(11, 0),
    )
    assert view["passengers"]["detrained"] == 50
    assert view["passengers"]["remaining"] == 30
    assert view["passengers"]["vulnerable_remaining"] == 2
    with pytest.raises(ConflictError, match="vulnerable passengers remain"):
        rescues.detrain(
            line_store,
            ACTOR,
            "RES0001",
            count=5,
            vulnerable_count=3,
            supervised_by_ref="GD01",
            at=at(11, 5),
        )
    # A welfare headcount that disagrees is a discrepancy, not a filing.
    with pytest.raises(ConflictError, match="discrepancy"):
        rescues.welfare_check(
            line_store,
            ACTOR,
            "RES0001",
            checked_by_ref="GD01",
            passengers_present=29,
            at=at(11, 10),
        )
    view = rescues.welfare_check(
        line_store,
        ACTOR,
        "RES0001",
        checked_by_ref="GD01",
        water_provided=True,
        at=at(11, 10),
    )
    assert view["welfare"]["checks"] == 1
    assert view["welfare"]["overdue"] is False
    # Forty-six minutes later with people still aboard: overdue.
    compliance = rescues.compliance(line_store, "RES0001", now=at(11, 56))
    assert compliance["welfare_overdue"] is True
    assert compliance["reconciliation_balanced"] is True
    view = rescues.detrain(
        line_store,
        ACTOR,
        "RES0001",
        count=30,
        vulnerable_count=2,
        method="platform",
        destination_station_ref="BEX",
        at=at(12, 0),
    )
    assert view["passengers"]["remaining"] == 0
    with pytest.raises(ConflictError, match="nobody remains aboard"):
        rescues.welfare_check(
            line_store, ACTOR, "RES0001", checked_by_ref="GD01", at=at(12, 5)
        )


def test_onward_transport(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    with pytest.raises(ValidationError, match="capacity"):
        rescues.book_transport(
            line_store,
            ACTOR,
            "RES0001",
            kind="taxi",
            provider="City Cabs",
            capacity=20,
            at=at(10, 45),
        )
    view = rescues.book_transport(
        line_store,
        ACTOR,
        "RES0001",
        kind="bus",
        provider="Valley Coaches",
        capacity=50,
        cost_cents=40_000,
        departs_at=at(12, 30),
        at=at(10, 55),
    )
    assert view["transport"]["code"] == "RTP0001"
    rescues.detrain(
        line_store,
        ACTOR,
        "RES0001",
        count=40,
        vulnerable_count=4,
        supervised_by_ref="GD01",
        at=at(11, 0),
    )
    with pytest.raises(TransitionError, match="cannot go from booked"):
        rescues.update_transport(
            line_store,
            ACTOR,
            "RTP0001",
            status="departed",
            passengers_carried=50,
            at=at(11, 30),
        )
    rescues.update_transport(
        line_store, ACTOR, "RTP0001", status="arrived", at=at(12, 15)
    )
    with pytest.raises(ValidationError, match="states how many"):
        rescues.update_transport(
            line_store, ACTOR, "RTP0001", status="departed", at=at(12, 35)
        )
    # Only 40 have detrained; the bus cannot carry 50 of them.
    with pytest.raises(ConflictError, match="already carried"):
        rescues.update_transport(
            line_store,
            ACTOR,
            "RTP0001",
            status="departed",
            passengers_carried=50,
            at=at(12, 35),
        )
    view = rescues.update_transport(
        line_store,
        ACTOR,
        "RTP0001",
        status="departed",
        passengers_carried=40,
        at=at(12, 35),
    )
    assert view["passengers"]["carried_onward"] == 40
    assert view["settlement"]["onward_transport_cents"] == 40_000
    rescues.update_transport(
        line_store, ACTOR, "RTP0001", status="completed", at=at(13, 10)
    )


def test_cancellations_costs_and_close_gates(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    view = drive_to_reopened(line_store)
    assert view["status"] == "line_reopened"
    # Knock-on: SVC2 is cancelled in the timetable, liability estimated.
    view = rescues.record_cancellation(
        line_store,
        ACTOR,
        "RES0001",
        service_ref="SVC2",
        passengers_affected=40,
        at=at(12, 15),
    )
    assert view["cancellation"]["refund_liability_cents"] == 60_000
    assert trains.show_service(line_store, "SVC2", on=DAY)["status"] == "cancelled"
    with pytest.raises(ConflictError, match="is cancelled"):
        rescues.record_cancellation(
            line_store, ACTOR, "RES0001", service_ref="SVC2", at=at(12, 16)
        )
    with pytest.raises(ValidationError, match="not a knock-on"):
        rescues.record_cancellation(
            line_store, ACTOR, "RES0001", service_ref="SVC1", at=at(12, 16)
        )
    # Close gates, in order: people aboard, then no costs.
    with pytest.raises(ConflictError, match="still aboard"):
        rescues.close(line_store, ACTOR, "RES0001", at=at(12, 20))
    rescues.detrain(
        line_store,
        ACTOR,
        "RES0001",
        count=80,
        vulnerable_count=6,
        method="platform",
        destination_station_ref="BEX",
        at=at(12, 25),
    )
    with pytest.raises(ConflictError, match="no costs recorded"):
        rescues.close(line_store, ACTOR, "RES0001", at=at(12, 30))
    # The diesel rescue engine burns no coal.
    with pytest.raises(ValidationError, match="burns no coal"):
        rescues.record_cost(
            line_store,
            ACTOR,
            "RES0001",
            kind="coal",
            amount_cents=5000,
            coal_kg=400,
            at=at(12, 31),
        )
    with pytest.raises(ValidationError, match="states its crew minutes"):
        rescues.record_cost(
            line_store,
            ACTOR,
            "RES0001",
            kind="crew",
            amount_cents=18_000,
            at=at(12, 31),
        )
    with pytest.raises(ConflictError, match="not on the train"):
        rescues.record_cost(
            line_store,
            ACTOR,
            "RES0001",
            kind="compensation_vouchers",
            amount_cents=81_000,
            vouchers_issued=81,
            at=at(12, 31),
        )
    rescues.record_cost(
        line_store,
        ACTOR,
        "RES0001",
        kind="crew",
        amount_cents=18_000,
        crew_minutes=240,
        at=at(12, 32),
    )
    view = rescues.record_cost(
        line_store,
        ACTOR,
        "RES0001",
        kind="compensation_vouchers",
        amount_cents=80_000,
        vouchers_issued=80,
        at=at(12, 33),
    )
    settlement = view["settlement"]
    assert settlement["crew_cents"] == 18_000
    assert settlement["refund_liability_cents"] == 60_000
    assert settlement["total_cents"] == 158_000
    view = rescues.close(line_store, ACTOR, "RES0001", at=at(12, 40))
    assert view["status"] == "closed"
    assert view["compliance"]["compliant"] is True
    shown = rescues.show_rescue(line_store, "RES0001", now=at(13, 0))
    kinds = [t["kind"] for t in shown["timeline"]]
    assert kinds[0] == "reported"
    assert "line_reopened" in kinds and kinds[-1] == "closed"
    assert shown["attributed_delay_minutes"] == 110


def test_close_blocked_by_outstanding_transport(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store, passengers_aboard=10, vulnerable_aboard=0)
    rescues.book_transport(
        line_store,
        ACTOR,
        "RES0001",
        kind="minibus",
        provider="Valley Coaches",
        capacity=16,
        cost_cents=12_000,
        at=at(10, 45),
    )
    drive_to_reopened(line_store)
    rescues.detrain(
        line_store,
        ACTOR,
        "RES0001",
        count=10,
        method="platform",
        destination_station_ref="BEX",
        at=at(12, 20),
    )
    rescues.record_cost(
        line_store,
        ACTOR,
        "RES0001",
        kind="other",
        amount_cents=0,
        notes="nil return",
        at=at(12, 21),
    )
    with pytest.raises(ConflictError, match="transport still outstanding"):
        rescues.close(line_store, ACTOR, "RES0001", at=at(12, 25))
    rescues.update_transport(
        line_store, ACTOR, "RTP0001", status="cancelled", at=at(12, 26)
    )
    view = rescues.close(line_store, ACTOR, "RES0001", at=at(12, 30))
    assert view["status"] == "closed"
    # Cancelled transport drops out of the settlement.
    assert view["settlement"]["onward_transport_cents"] == 0


def test_cancel_rescue_stands_down(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store, cause="medical", passengers_aboard=40, vulnerable_aboard=1)
    assess_and_authorise(line_store)
    view = rescues.cancel_rescue(
        line_store,
        ACTOR,
        "RES0001",
        reason="Passenger taken ill recovered; train proceeding",
        at=at(11, 0),
    )
    assert view["status"] == "cancelled"
    assert view["authority"] is None
    shown = rescues.show_rescue(line_store, "RES0001", now=at(11, 5))
    assert shown["authorities"][0]["status"] == "surrendered"
    # The section is free for a fresh incident on the same service.
    view = report(line_store, at=at(11, 10))
    assert view["code"] == "RES0002"


def test_derailment_needs_inspection(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store, cause="derailment")
    assess_and_authorise(line_store)
    dispatch(line_store)
    rescues.couple(line_store, ACTOR, "RES0001", at=at(11, 15))
    rescues.haul_clear(
        line_store, ACTOR, "RES0001", cleared_to_station_ref="BEX", at=at(11, 50)
    )
    rescues.surrender_authority(line_store, ACTOR, "RES0001", at=at(11, 55))
    with pytest.raises(FitnessError, match="inspected"):
        rescues.reopen_line(
            line_store,
            ACTOR,
            "RES0001",
            reopened_by_ref="SG01",
            inspection_passed=False,
            at=at(12, 10),
        )
    rescues.log_entry(
        line_store,
        ACTOR,
        "RES0001",
        kind="inspection",
        summary="Track inspected, two sleepers replaced",
        delay_minutes=20,
        recorded_by_ref="SM01",
        at=at(12, 5),
    )
    view = rescues.reopen_line(
        line_store, ACTOR, "RES0001", reopened_by_ref="SG01", at=at(12, 10)
    )
    assert view["status"] == "line_reopened"


def test_timeline_log_rules(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    # Transition kinds cannot be forged through the log command.
    with pytest.raises(ValidationError, match="timeline kind"):
        rescues.log_entry(
            line_store,
            ACTOR,
            "RES0001",
            kind="dispatched",
            summary="pretend",
            at=at(10, 30),
        )
    rescues.log_entry(
        line_store,
        ACTOR,
        "RES0001",
        kind="announcement",
        summary="Passengers told a rescue engine is coming",
        at=at(10, 30),
    )
    with pytest.raises(ValidationError, match="chronological"):
        rescues.log_entry(
            line_store,
            ACTOR,
            "RES0001",
            kind="note",
            summary="backdated",
            at=at(10, 25),
        )


def test_list_show_report_and_due(line_store: Store) -> None:
    setup_railway(line_store)
    report(line_store)
    due = rescues.due_list(line_store, now=at(11, 10))
    assert due["awaiting_assessment"] == ["RES0001"]
    assert due["welfare_overdue"] == ["RES0001"]
    assert due["passengers_still_aboard"][0]["remaining"] == 80
    rows = rescues.list_rescues(line_store, status="reported", now=at(11, 10))
    assert [r["code"] for r in rows] == ["RES0001"]
    assert rescues.list_rescues(line_store, cause="medical", now=at(11, 10)) == []
    assert len(rescues.list_rescues(line_store, section_ref="S1", on=DAY)) == 1
    with pytest.raises(ValidationError, match="status"):
        rescues.list_rescues(line_store, status="exploded")
    drive_to_reopened(line_store)
    rescues.detrain(
        line_store,
        ACTOR,
        "RES0001",
        count=80,
        vulnerable_count=6,
        method="platform",
        destination_station_ref="BEX",
        at=at(12, 20),
    )
    rescues.record_cost(
        line_store,
        ACTOR,
        "RES0001",
        kind="crew",
        amount_cents=18_000,
        crew_minutes=240,
        at=at(12, 21),
    )
    rescues.close(line_store, ACTOR, "RES0001", at=at(12, 30))
    report_view = rescues.report(line_store, now=at(13, 0))
    assert report_view["rescues"] == 1
    assert report_view["open"] == 0
    assert report_view["by_status"] == {"closed": 1}
    assert report_view["by_cause"] == {"loco_failure": 1}
    assert report_view["total_delay_minutes"] == 110
    assert report_view["average_minutes_to_reopen"] == 110.0
    assert report_view["settlement_total_cents"] == 18_000
    settlement = rescues.settlement_summary(line_store, "RES0001", now=at(13, 0))
    assert settlement["total"] == "$180.00"
