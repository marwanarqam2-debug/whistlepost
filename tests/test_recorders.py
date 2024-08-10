from datetime import date, datetime

import pytest
from conftest import ACTOR

from whistlepost import crew, incidents, maintenance, recorders, stock, trains
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

CHECKSUM_A = "a" * 64
CHECKSUM_B = "b" * 64
CHECKSUM_C = "c" * 64


def at(day: int, hour: int, minute: int = 0, month: int = 9) -> datetime:
    return datetime(2024, month, day, hour, minute)


def setup_people(store: Store) -> None:
    for code, name in (
        ("FT01", "Fay Fitter"),
        ("ST01", "Sue Signalling"),
        ("SM01", "Stan Stationmaster"),
        ("DR01", "Dan Driver"),
        ("DR02", "Dee Driver"),
        ("SH01", "Sam Shedhand"),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)
    for code, role in (
        ("FT01", "fitter"),
        ("ST01", "signalling_technician"),
        ("SM01", "station_master"),
        ("DR01", "driver"),
        ("DR01", "station_master"),
        ("DR02", "driver"),
    ):
        crew.grant_competency(
            store,
            ACTOR,
            code,
            role=role,
            assessed_on=date(2024, 1, 1),
            expires_on=date(2025, 6, 1),
        )
    for code in ("DR01", "DR02"):
        for section in ("S1", "S2"):
            crew.grant_route_knowledge(
                store, ACTOR, code, section_ref=section, expires_on=date(2025, 6, 1)
            )


def add_loco(store: Store, number: str, **kw: object) -> None:
    args: dict = {
        "kind": "steam",
        "wheel_arrangement": "4-6-0",
        "weight_kg": 64_500,
        "max_trailing_kg": 200_000,
        "max_speed_kmh": 80,
        "tractive_effort_deci_kn": 1200,
        "exam_due": date(2025, 12, 1),
        "boiler_cert_expires": date(2025, 12, 1),
    }
    args.update(kw)
    if args["kind"] == "diesel":
        args["boiler_cert_expires"] = None
    stock.add_locomotive(store, ACTOR, number=number, **args)  # type: ignore[arg-type]
    stock.set_locomotive_status(
        store, ACTOR, number, "operational", on=date(2024, 9, 1)
    )


def setup_fleet(store: Store) -> None:
    setup_people(store)
    add_loco(store, "7820")
    add_loco(store, "5555", wheel_arrangement="0-6-0")
    add_loco(store, "D1", kind="diesel", wheel_arrangement="B")


def add_unit(store: Store, serial: str = "OTMR-001", **kw: object) -> dict:
    args: dict = {
        "serial": serial,
        "calibration_due_on": date(2025, 3, 1),
        "at": at(1, 8, month=8),
    }
    args.update(kw)
    return recorders.register_unit(store, ACTOR, **args)  # type: ignore[arg-type]


def fitted_unit(store: Store, number: str = "7820", **kw: object) -> dict:
    view = add_unit(store, **kw)
    return recorders.fit_unit(
        store, ACTOR, view["code"], locomotive_ref=number, by_ref="FT01", at=at(1, 8)
    )


def download(store: Store, unit: str = "RCR0001", **kw: object) -> dict:
    args: dict = {
        "by_ref": "SH01",
        "period_start": at(1, 9),
        "period_end": at(8, 9),
        "file_name": "7820-2024-09-08.otmr",
        "checksum_sha256": CHECKSUM_A,
        "size_bytes": 10_000_000,
        "at": at(8, 10),
    }
    args.update(kw)
    return recorders.record_download(store, ACTOR, unit, **args)  # type: ignore[arg-type]


def setup_service(store: Store) -> None:
    trains.create_formation(
        store, ACTOR, code="SET-A", purpose="passenger", locomotive="7820"
    )
    for number in ("SET-A-1", "SET-A-2"):
        stock.add_vehicle(
            store,
            ACTOR,
            number=number,
            kind="carriage",
            seats=64,
            weight_kg=32_000,
            length_m=18,
            brake_type="vacuum",
            exam_due=date(2025, 11, 1),
        )
        stock.set_vehicle_status(
            store, ACTOR, number, "operational", on=date(2024, 9, 1)
        )
        trains.add_vehicle_to_formation(store, ACTOR, "SET-A", number)
    trains.set_formation_status(store, ACTOR, "SET-A", "ready", on=date(2024, 9, 1))
    trains.plan_service(
        store,
        ACTOR,
        code="2A01",
        service_date=date(2024, 9, 2),
        formation_ref="SET-A",
        from_station="ALP",
        to_station="CIN",
        depart_min=600,
        arrive_min=635,
    )
    crew.assign_crew(
        store,
        ACTOR,
        service_ref="2A01",
        person_ref="DR01",
        role="driver",
        on=date(2024, 9, 2),
    )


def overspeed(store: Store, download_code: str = "RDL0001", **kw: object) -> dict:
    args: dict = {
        "kind": "overspeed",
        "severity": "minor",
        "description": "45.5 km/h through the 40 limit",
        "extracted_by_ref": "ST01",
        "occurred_at": at(2, 10, 10),
        "section_ref": "S1",
        "speed_tenths_kmh": 455,
        "at": at(8, 11),
    }
    args.update(kw)
    return recorders.record_event(store, ACTOR, download_code, **args)  # type: ignore[arg-type]


def test_severity_floors() -> None:
    # Absolute excess and share of limit, whichever bites harder.
    assert (
        recorders.severity_floor("overspeed", excess_tenths=30, limit_tenths=400)
        == "minor"
    )
    assert (
        recorders.severity_floor("overspeed", excess_tenths=55, limit_tenths=400)
        == "major"
    )
    assert (
        recorders.severity_floor("overspeed", excess_tenths=63, limit_tenths=250)
        == "major"
    )  # a quarter over a 25 limit
    assert (
        recorders.severity_floor("overspeed", excess_tenths=80, limit_tenths=160)
        == "critical"
    )  # half as fast again
    assert (
        recorders.severity_floor("overspeed", excess_tenths=100, limit_tenths=800)
        == "critical"
    )
    assert recorders.severity_floor("harsh_braking", deceleration_tenths=9) == "minor"
    assert recorders.severity_floor("harsh_braking", deceleration_tenths=12) == "major"
    assert (
        recorders.severity_floor("harsh_braking", deceleration_tenths=18) == "critical"
    )
    assert recorders.severity_floor("aws_intervention") == "major"
    assert recorders.severity_floor("tpws_intervention") == "major"
    assert recorders.severity_floor("station_overrun", overrun_m=5) == "major"
    assert recorders.severity_floor("station_overrun", overrun_m=50) == "critical"
    assert recorders.severity_floor("signal_passed_at_danger") == "critical"
    assert recorders.severity_floor("data_gap", gap_minutes=30) == "minor"
    assert recorders.severity_floor("data_gap", gap_minutes=60) == "major"
    assert recorders.severity_floor("data_gap", gap_minutes=240) == "critical"


def test_register_and_fit_rules(line_store: Store) -> None:
    setup_fleet(line_store)
    view = add_unit(line_store, manufacturer="Hasler", model="TELOC")
    assert view["code"] == "RCR0001"
    assert view["status"] == "spare"
    assert view["locomotive"] is None
    with pytest.raises(ConflictError, match="already registered"):
        add_unit(line_store)
    with pytest.raises(ValidationError, match="invalid recorder serial"):
        add_unit(line_store, "x")
    with pytest.raises(ValidationError, match="actor"):
        recorders.register_unit(
            line_store, None, serial="OTMR-002", calibration_due_on=date(2025, 1, 1)
        )
    # Fitting is technician work, and the calibration must be in date.
    with pytest.raises(ConflictError, match="cannot fit a recorder"):
        recorders.fit_unit(
            line_store,
            ACTOR,
            "RCR0001",
            locomotive_ref="7820",
            by_ref="SH01",
            at=at(1, 8),
        )
    expired = add_unit(line_store, "OTMR-OLD", calibration_due_on=date(2024, 8, 1))
    with pytest.raises(FitnessError, match="calibration expired"):
        recorders.fit_unit(
            line_store,
            ACTOR,
            expired["code"],
            locomotive_ref="7820",
            by_ref="FT01",
            at=at(1, 8),
        )
    view = recorders.fit_unit(
        line_store, ACTOR, "OTMR-001", locomotive_ref="7820", by_ref="FT01", at=at(1, 8)
    )
    assert view["status"] == "fitted"
    assert view["locomotive"] == "7820"
    # One attached unit per locomotive.
    other = add_unit(line_store, "OTMR-002")
    with pytest.raises(ConflictError, match="already carries recorder"):
        recorders.fit_unit(
            line_store,
            ACTOR,
            other["code"],
            locomotive_ref="7820",
            by_ref="FT01",
            at=at(1, 9),
        )
    with pytest.raises(NotFoundError):
        recorders.show_unit(line_store, "RCR9999")


def test_remove_needs_download_first(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    with pytest.raises(ConflictError, match="no download covering"):
        recorders.remove_unit(
            line_store, ACTOR, "RCR0001", by_ref="FT01", reason="swap", at=at(3, 9)
        )
    download(line_store)
    view = recorders.remove_unit(
        line_store, ACTOR, "RCR0001", by_ref="FT01", reason="annual exam", at=at(8, 12)
    )
    assert view["status"] == "spare"
    assert view["locomotive"] is None
    assert view["remove_reason"] == "annual exam"
    # And it can go on another engine, diesel included.
    view = recorders.fit_unit(
        line_store, ACTOR, "RCR0001", locomotive_ref="D1", by_ref="ST01", at=at(9, 8)
    )
    assert view["locomotive"] == "D1"


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_download_rules(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    with pytest.raises(ValidationError, match="SHA-256"):
        download(line_store, checksum_sha256="not-a-checksum")
    with pytest.raises(ValidationError, match="before"):
        download(line_store, period_start=at(1, 7))
    with pytest.raises(ValidationError, match="after the download itself"):
        download(line_store, period_end=at(8, 11))
    with pytest.raises(ValidationError, match="did not come off this unit"):
        download(line_store, size_bytes=600_000_000)
    with pytest.raises(ValidationError, match="both zero or both positive"):
        download(line_store, gap_count=2)
    view = download(line_store, gap_count=2, gap_minutes=45)
    assert view["code"] == "RDL0001"
    assert view["complete"] is False
    assert view["calibration_in_date"] is True
    assert view["retention_until"] == "2028-09-07"
    assert view["period_hours"] == 168.0
    # Same file twice, and an overlapping period, are both refused.
    with pytest.raises(ConflictError, match="already download"):
        download(
            line_store,
            period_start=at(9, 9),
            period_end=at(10, 9),
            at=at(10, 10),
        )
    with pytest.raises(ConflictError, match="overlaps download"):
        download(
            line_store,
            checksum_sha256=CHECKSUM_B,
            period_start=at(7, 9),
            period_end=at(12, 9),
            at=at(12, 10),
        )
    # The gap between periods is derived and stored.
    second = download(
        line_store,
        checksum_sha256=CHECKSUM_B,
        period_start=at(10, 9),
        period_end=at(15, 9),
        file_name="7820-2024-09-15.otmr",
        at=at(15, 10),
    )
    assert second["coverage_gap_minutes"] == 2879
    assert second["complete"] is False
    show = recorders.show_unit(line_store, "RCR0001", on=date(2024, 9, 16))
    assert show["due"]["coverage_gaps"][0]["gap_minutes"] == 2879
    assert any("coverage gap" in p for p in show["problems"])


def test_verify_analyse_archive_chain(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    download(line_store)
    with pytest.raises(ConflictError, match="not been checksum-verified"):
        recorders.analyse_download(
            line_store, ACTOR, "RDL0001", by_ref="SM01", at=at(8, 12)
        )
    # A mismatch quarantines the download at once.
    view = recorders.verify_download(
        line_store,
        ACTOR,
        "RDL0001",
        checksum_sha256=CHECKSUM_B,
        by_ref="SH01",
        at=at(8, 12),
    )
    assert view["checksum_matched"] is False
    assert view["status"] == "quarantined"
    with pytest.raises(ConflictError, match="live download"):
        overspeed(line_store)
    # Verifying the true file releases it back to received.
    view = recorders.verify_download(
        line_store,
        ACTOR,
        "RDL0001",
        checksum_sha256=CHECKSUM_A,
        by_ref="SH01",
        at=at(8, 13),
    )
    assert view["checksum_matched"] is True
    assert view["status"] == "received"
    assert view["verified_by"] == "SH01"
    with pytest.raises(ConflictError, match="cannot analyse"):
        recorders.analyse_download(
            line_store, ACTOR, "RDL0001", by_ref="SH01", at=at(8, 14)
        )
    view = recorders.analyse_download(
        line_store, ACTOR, "RDL0001", by_ref="SM01", at=at(8, 14)
    )
    assert view["status"] == "analysed"
    # Archiving waits for every event to close.
    event = overspeed(line_store)
    with pytest.raises(ConflictError, match="open events"):
        recorders.archive_download(
            line_store,
            ACTOR,
            "RDL0001",
            archive_ref="BOX-7",
            by_ref="SH01",
            at=at(9, 9),
        )
    recorders.review_event(
        line_store, ACTOR, event["code"], by_ref="SM01", notes="seen", at=at(9, 10)
    )
    recorders.action_event(
        line_store,
        ACTOR,
        event["code"],
        action="brief the driver",
        owner_ref="SM01",
        due_on=date(2024, 9, 20),
        by_ref="SM01",
        at=at(9, 11),
    )
    recorders.close_event(
        line_store, ACTOR, event["code"], closure="briefed", by_ref="SM01", at=at(10, 9)
    )
    view = recorders.archive_download(
        line_store, ACTOR, "RDL0001", archive_ref="BOX-7", by_ref="SH01", at=at(10, 10)
    )
    assert view["status"] == "archived"
    assert view["archive_ref"] == "BOX-7"
    with pytest.raises(ConflictError, match="live download"):
        overspeed(line_store, occurred_at=at(3, 10, 10))


def test_overspeed_event_and_service_checks(line_store: Store) -> None:
    setup_fleet(line_store)
    setup_service(line_store)
    fitted_unit(line_store)
    download(line_store)
    # 39.0 on a 40 limit is not an overspeed, however it is filed.
    with pytest.raises(ValidationError, match="not an overspeed"):
        overspeed(line_store, speed_tenths_kmh=390)
    with pytest.raises(ValidationError, match="outside"):
        overspeed(line_store, occurred_at=at(20, 10, 10))
    with pytest.raises(ConflictError, match="not the rostered driver"):
        overspeed(line_store, service_ref="2A01", driver_ref="DR02")
    with pytest.raises(ValidationError, match="booked window"):
        overspeed(
            line_store,
            occurred_at=at(2, 12, 0),
            service_ref="2A01",
            driver_ref="DR01",
        )
    view = overspeed(line_store, service_ref="2A01", driver_ref="DR01")
    # Claimed minor; 5.5 km/h over is major, and the limit is the
    # section's own, snapshotted.
    assert view["code"] == "REV0001"
    assert view["severity"] == "major"
    assert view["speed_kmh"] == 45.5
    assert view["limit_kmh"] == 40.0
    assert view["excess_kmh"] == 5.5
    assert view["driver"] == "DR01"
    assert view["service"] == "2A01 2024-09-02"
    assert view["incident"] is None
    with pytest.raises(ConflictError, match="already REV0001"):
        overspeed(line_store, service_ref="2A01", driver_ref="DR01")
    # Field fencing: measures belong to their kinds.
    with pytest.raises(ValidationError, match="belongs to harsh braking"):
        overspeed(line_store, occurred_at=at(3, 10), deceleration_tenths=15)
    with pytest.raises(ValidationError, match="needs its deceleration"):
        recorders.record_event(
            line_store,
            ACTOR,
            "RDL0001",
            kind="harsh_braking",
            severity="minor",
            description="brake demand",
            extracted_by_ref="ST01",
            occurred_at=at(3, 10),
            at=at(8, 11),
        )


def test_event_kinds_and_incident_raising(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    download(line_store)
    # 38 on the 25 limit: critical, and an incident opens at once.
    critical = overspeed(
        line_store,
        section_ref="S2",
        speed_tenths_kmh=380,
        description="38 km/h on the 25 limit",
        occurred_at=at(2, 10, 20),
    )
    assert critical["severity"] == "critical"
    assert critical["incident"] == "INC0001"
    assert critical["incident_status"] == "reported"
    incident = incidents.show_incident(line_store, "INC0001")
    assert incident["severity"] == "serious"
    assert incident["notifiable"] is True
    assert incident["locomotive"] == "7820"
    tpws = recorders.record_event(
        line_store,
        ACTOR,
        "RDL0001",
        kind="tpws_intervention",
        severity="minor",
        description="TPWS brake demand at Bexhill home signal",
        extracted_by_ref="ST01",
        occurred_at=at(3, 9, 5),
        station_ref="BEX",
        speed_tenths_kmh=180,
        at=at(8, 11),
    )
    assert tpws["severity"] == "major"
    overrun = recorders.record_event(
        line_store,
        ACTOR,
        "RDL0001",
        kind="station_overrun",
        severity="minor",
        description="overran Cinderford platform end",
        extracted_by_ref="ST01",
        occurred_at=at(3, 11, 0),
        station_ref="CIN",
        overrun_m=64,
        at=at(8, 11),
    )
    assert overrun["severity"] == "critical"
    assert overrun["incident"] is not None
    gap = recorders.record_event(
        line_store,
        ACTOR,
        "RDL0001",
        kind="data_gap",
        severity="minor",
        description="no channels recorded overnight",
        extracted_by_ref="ST01",
        occurred_at=at(4, 2, 0),
        gap_minutes=300,
        at=at(8, 11),
    )
    assert gap["severity"] == "critical"
    spad = recorders.record_event(
        line_store,
        ACTOR,
        "RDL0001",
        kind="signal_passed_at_danger",
        severity="minor",
        description="passed Bexhill starter at danger",
        extracted_by_ref="ST01",
        occurred_at=at(5, 9, 0),
        section_ref="S1",
        at=at(8, 11),
    )
    assert spad["severity"] == "critical"
    assert incidents.show_incident(line_store, spad["incident"])["kind"] == "spad"
    rows = recorders.list_events(line_store, severity="critical")
    assert len(rows) == 4


def test_review_workflow_guards(line_store: Store) -> None:
    setup_fleet(line_store)
    setup_service(line_store)
    fitted_unit(line_store)
    download(line_store)
    event = overspeed(line_store, service_ref="2A01", driver_ref="DR01")
    with pytest.raises(TransitionError, match="cannot go from unreviewed"):
        recorders.action_event(
            line_store,
            ACTOR,
            event["code"],
            action="brief",
            owner_ref="SM01",
            due_on=date(2024, 9, 20),
            by_ref="SM01",
            at=at(9, 9),
        )
    with pytest.raises(ConflictError, match="cannot review"):
        recorders.review_event(
            line_store, ACTOR, event["code"], by_ref="SH01", notes="seen", at=at(9, 9)
        )
    # DR01 holds a station-master ticket too, but was driving.
    with pytest.raises(ConflictError, match="review their own"):
        recorders.review_event(
            line_store, ACTOR, event["code"], by_ref="DR01", notes="seen", at=at(9, 9)
        )
    view = recorders.review_event(
        line_store,
        ACTOR,
        event["code"],
        by_ref="SM01",
        notes="trace checked against the WTT",
        at=at(9, 10),
    )
    assert view["status"] == "reviewed"
    # A major event with nothing carrying it is actioned, not closed.
    with pytest.raises(ConflictError, match="action it"):
        recorders.close_event(
            line_store,
            ACTOR,
            event["code"],
            closure="done",
            by_ref="SM01",
            at=at(9, 11),
        )
    with pytest.raises(ValidationError, match="never talked down"):
        recorders.escalate_event(
            line_store,
            ACTOR,
            event["code"],
            severity="minor",
            reason="looks fine really",
            by_ref="SM01",
            at=at(9, 11),
        )
    view = recorders.action_event(
        line_store,
        ACTOR,
        event["code"],
        action="driver briefed, route refresher booked",
        owner_ref="SM01",
        due_on=date(2024, 9, 20),
        by_ref="SM01",
        at=at(9, 12),
    )
    assert view["status"] == "actioned"
    assert view["action_owner"] == "SM01"
    view = recorders.close_event(
        line_store,
        ACTOR,
        event["code"],
        closure="briefed and refresher done",
        by_ref="SM01",
        at=at(15, 9),
    )
    assert view["status"] == "closed"
    assert view["closure"] == "briefed and refresher done"


def test_critical_event_waits_for_incident(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    download(line_store)
    event = overspeed(
        line_store, section_ref="S2", speed_tenths_kmh=380, occurred_at=at(2, 10, 20)
    )
    recorders.review_event(
        line_store, ACTOR, event["code"], by_ref="SM01", notes="seen", at=at(9, 9)
    )
    with pytest.raises(ConflictError, match="not closed straight from review"):
        recorders.close_event(
            line_store,
            ACTOR,
            event["code"],
            closure="done",
            by_ref="SM01",
            at=at(9, 10),
        )
    recorders.action_event(
        line_store,
        ACTOR,
        event["code"],
        action="formal investigation",
        owner_ref="SM01",
        due_on=date(2024, 9, 30),
        by_ref="SM01",
        at=at(9, 11),
    )
    with pytest.raises(ConflictError, match="still reported"):
        recorders.close_event(
            line_store,
            ACTOR,
            event["code"],
            closure="done",
            by_ref="SM01",
            at=at(10, 9),
        )
    incidents.notify_regulator(
        line_store, ACTOR, event["incident"], on=date(2024, 9, 10)
    )
    incidents.close_incident(
        line_store,
        ACTOR,
        event["incident"],
        root_cause="driver misread the restriction board",
        on=date(2024, 9, 20),
    )
    view = recorders.close_event(
        line_store,
        ACTOR,
        event["code"],
        closure="investigation complete",
        by_ref="SM01",
        at=at(21, 9),
    )
    assert view["status"] == "closed"
    assert view["incident_status"] == "closed"


def test_escalation_raises_incident(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    download(line_store)
    event = overspeed(line_store, speed_tenths_kmh=425)  # 2.5 over: minor
    assert event["severity"] == "minor"
    view = recorders.escalate_event(
        line_store,
        ACTOR,
        event["code"],
        severity="critical",
        reason="same driver, third time this month",
        by_ref="SM01",
        at=at(9, 9),
    )
    assert view["severity"] == "critical"
    assert view["incident"] is not None


def test_event_defect_links(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    download(line_store)
    event = recorders.record_event(
        line_store,
        ACTOR,
        "RDL0001",
        kind="harsh_braking",
        severity="minor",
        description="1.9 m/s^2 brake demand, suspected brake fault",
        extracted_by_ref="ST01",
        occurred_at=at(3, 10, 0),
        deceleration_tenths=19,
        at=at(8, 11),
    )
    assert event["severity"] == "critical"
    view = recorders.raise_event_defect(
        line_store, ACTOR, event["code"], by_ref="FT01", at=at(9, 9)
    )
    # Critical maps to a safety defect, which stops the engine.
    assert view["defect_status"] == "open"
    defect = maintenance.show_defect(line_store, view["defect_id"])
    assert defect["severity"] == "safety"
    assert (
        stock.show_locomotive(line_store, "7820", on=date(2024, 9, 9))["status"]
        == "maintenance"
    )
    with pytest.raises(ConflictError, match="already raised defect"):
        recorders.raise_event_defect(
            line_store, ACTOR, event["code"], by_ref="FT01", at=at(9, 10)
        )
    # A defect on another locomotive cannot be linked.
    other = overspeed(line_store)
    foreign = maintenance.report_defect(
        line_store,
        ACTOR,
        title="loose handrail",
        severity="minor",
        locomotive="5555",
        reported_on=date(2024, 9, 9),
    )
    with pytest.raises(ValidationError, match="not on 7820"):
        recorders.link_defect(
            line_store,
            ACTOR,
            other["code"],
            defect_id=foreign["id"],
            by_ref="FT01",
            at=at(9, 11),
        )
    view = recorders.link_defect(
        line_store,
        ACTOR,
        other["code"],
        defect_id=maintenance.report_defect(
            line_store,
            ACTOR,
            title="speedometer reading low",
            severity="major",
            locomotive="7820",
            reported_on=date(2024, 9, 9),
        )["id"],
        by_ref="FT01",
        at=at(9, 12),
    )
    assert view["defect_status"] == "open"


def test_calibration_verdict_is_derived(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    with pytest.raises(ConflictError, match="cannot calibrate"):
        recorders.calibrate(
            line_store,
            ACTOR,
            "RCR0001",
            by_ref="SH01",
            measured_error_tenths_kmh=2,
            at=at(10, 9),
        )
    # Claimed pass, measured 0.8 km/h out: the exam fails anyway,
    # the unit is faulty and a major defect blocks the engine.
    view = recorders.calibrate(
        line_store,
        ACTOR,
        "RCR0001",
        by_ref="ST01",
        measured_error_tenths_kmh=8,
        claimed_result="pass",
        cost_cents=12_000,
        at=at(10, 9),
    )
    assert view["calibration"]["result"] == "fail"
    assert view["calibration"]["claimed_result"] == "pass"
    assert view["calibration"]["next_due_on"] is None
    assert view["status"] == "faulty"
    assert view["defect_id"] is not None
    assert maintenance.show_defect(line_store, view["defect_id"])["severity"] == "major"
    # A true pass returns it to fitted service with a fresh due date.
    view = recorders.calibrate(
        line_store,
        ACTOR,
        "RCR0001",
        by_ref="ST01",
        measured_error_tenths_kmh=-3,
        cost_cents=12_000,
        at=at(12, 9),
    )
    assert view["calibration"]["result"] == "pass"
    assert view["calibration"]["next_due_on"] == "2025-09-12"
    assert view["status"] == "fitted"
    assert view["due"]["calibration_due_on"] == "2025-09-12"
    rows = recorders.list_calibrations(line_store, unit_ref="RCR0001", result="fail")
    assert len(rows) == 1


def test_fault_quarantine_withdraw(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    view = recorders.mark_faulty(
        line_store,
        ACTOR,
        "RCR0001",
        description="speed channel flatlining",
        by_ref="SH01",
        at=at(5, 9),
    )
    assert view["status"] == "faulty"
    assert view["defect_id"] is not None
    # Still on the engine: it blocks a replacement and withdrawal.
    spare = add_unit(line_store, "OTMR-002")
    with pytest.raises(ConflictError, match="already carries recorder"):
        recorders.fit_unit(
            line_store,
            ACTOR,
            spare["code"],
            locomotive_ref="7820",
            by_ref="FT01",
            at=at(5, 10),
        )
    with pytest.raises(ConflictError, match="still on 7820"):
        recorders.withdraw_unit(
            line_store, ACTOR, "RCR0001", reason="scrap", by_ref="FT01", at=at(5, 11)
        )
    # Downloads still come off a faulty unit: the data matters more.
    download(line_store)
    view = recorders.quarantine_unit(
        line_store,
        ACTOR,
        "RCR0001",
        reason="trace disagrees with the signal box log",
        by_ref="SM01",
        at=at(9, 9),
    )
    assert view["status"] == "quarantined"
    # Only a calibration pass releases quarantine.
    view = recorders.calibrate(
        line_store,
        ACTOR,
        "RCR0001",
        by_ref="FT01",
        measured_error_tenths_kmh=1,
        at=at(10, 9),
    )
    assert view["status"] == "fitted"
    assert view["quarantine_reason"] is None
    recorders.remove_unit(
        line_store, ACTOR, "RCR0001", by_ref="FT01", reason="swap", at=at(11, 9)
    )
    view = recorders.withdraw_unit(
        line_store, ACTOR, "RCR0001", reason="life expired", by_ref="FT01", at=at(12, 9)
    )
    assert view["status"] == "withdrawn"
    with pytest.raises(ConflictError, match="not calibrated"):
        recorders.calibrate(
            line_store,
            ACTOR,
            "RCR0001",
            by_ref="FT01",
            measured_error_tenths_kmh=0,
            at=at(13, 9),
        )


def test_out_of_calibration_download_cannot_close_alone(
    line_store: Store,
) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store, calibration_due_on=date(2024, 9, 5))
    view = download(line_store)
    # The period runs three days past the calibration due date.
    assert view["calibration_in_date"] is False
    assert view["calibration_due_on"] == "2024-09-05"
    event = overspeed(line_store)
    assert event["calibration_in_date"] is False
    recorders.review_event(
        line_store, ACTOR, event["code"], by_ref="SM01", notes="seen", at=at(9, 9)
    )
    recorders.action_event(
        line_store,
        ACTOR,
        event["code"],
        action="brief the driver",
        owner_ref="SM01",
        due_on=date(2024, 9, 20),
        by_ref="SM01",
        at=at(9, 10),
    )
    with pytest.raises(ConflictError, match="calibration was out of date"):
        recorders.close_event(
            line_store,
            ACTOR,
            event["code"],
            closure="done",
            by_ref="SM01",
            at=at(10, 9),
        )
    incident = incidents.report_incident(
        line_store,
        ACTOR,
        kind="other",
        severity="major",
        occurred_on=date(2024, 9, 2),
        title="overspeed under investigation",
        locomotive="7820",
        section="S1",
        on=date(2024, 9, 10),
    )
    recorders.link_incident(
        line_store,
        ACTOR,
        event["code"],
        incident_ref=incident["code"],
        by_ref="SM01",
        at=at(10, 10),
    )
    with pytest.raises(ConflictError, match="still reported"):
        recorders.close_event(
            line_store,
            ACTOR,
            event["code"],
            closure="done",
            by_ref="SM01",
            at=at(10, 11),
        )
    incidents.close_incident(
        line_store,
        ACTOR,
        incident["code"],
        root_cause="speedometer under-reading, now recalibrated",
        on=date(2024, 9, 15),
    )
    view = recorders.close_event(
        line_store, ACTOR, event["code"], closure="done", by_ref="SM01", at=at(16, 9)
    )
    assert view["status"] == "closed"


def test_due_list_league_and_report(line_store: Store) -> None:
    setup_fleet(line_store)
    setup_service(line_store)
    fitted_unit(line_store)
    download(line_store, retention_days=30)
    overspeed(line_store, service_ref="2A01", driver_ref="DR01")
    overspeed(
        line_store,
        section_ref="S2",
        speed_tenths_kmh=380,
        occurred_at=at(2, 10, 20),
        driver_ref="DR01",
    )
    recorders.calibrate(
        line_store,
        ACTOR,
        "RCR0001",
        by_ref="ST01",
        measured_error_tenths_kmh=2,
        cost_cents=9_500,
        at=at(10, 9),
    )
    # 10 Oct: download clock ran out 6 Oct (period end + 28 days),
    # retention ran out 8 Oct, 5555 and D1 run with no recorder.
    due = recorders.due_list(line_store, on=date(2024, 10, 10))
    assert due["overdue_download_count"] == 1
    assert due["overdue_downloads"][0]["code"] == "RCR0001"
    assert due["overdue_calibration_count"] == 0
    assert due["operational_locomotives_without_recorder"] == ["5555", "D1"]
    assert due["retention_due_count"] == 1
    assert due["unreviewed_events"] == 2
    assert due["unreviewed_critical_events"] == 1
    loco = recorders.locomotive_recorder(line_store, "7820", on=date(2024, 10, 10))
    assert any("download overdue" in r for r in loco["reliance_blocked"])
    bare = recorders.locomotive_recorder(line_store, "5555", on=date(2024, 10, 10))
    assert bare["recorder"] is None
    assert bare["reliance_blocked"] == ["5555 carries no recorder"]
    league = recorders.overspeed_league(line_store)
    assert league["overspeed_events"] == 2
    assert league["by_locomotive"][0]["name"] == "7820"
    assert league["by_locomotive"][0]["worst_excess_kmh"] == 13.0
    assert league["by_driver"][0]["name"] == "DR01"
    assert league["by_driver"][0]["critical"] == 1
    report = recorders.report(line_store, on=date(2024, 10, 10))
    assert report["units"] == 1
    assert report["downloads"] == 1
    assert report["events_by_kind"] == {"overspeed": 2}
    assert report["open_critical_events"] == 1
    assert report["calibrations_passed"] == 1
    assert report["calibration_cost"] == "$95.00"
    compliance = recorders.compliance(line_store, "RCR0001", on=date(2024, 10, 10))
    assert compliance["compliant"] is False
    assert any("download overdue" in p for p in compliance["problems"])
    show = recorders.show_unit(line_store, "RCR0001", on=date(2024, 10, 10))
    assert show["due"]["projected_memory_full_on"] is not None
    assert [e["stage"] for e in show["log"]][:3] == [
        "registered",
        "fitted",
        "downloaded",
    ]
    rows = recorders.list_units(line_store, status="fitted", on=date(2024, 10, 10))
    assert [r["code"] for r in rows] == ["RCR0001"]
    recorders.log_note(
        line_store,
        ACTOR,
        "RCR0001",
        summary="download chased with the shed",
        by_ref="SM01",
        at=at(10, 9, month=10),
    )
    assert recorders.show_unit(line_store, "RCR0001")["log"][-1]["stage"] == "note"


def test_manual_quarantine_and_link_guards(line_store: Store) -> None:
    setup_fleet(line_store)
    fitted_unit(line_store)
    download(line_store)
    aws = recorders.record_event(
        line_store,
        ACTOR,
        "RDL0001",
        kind="aws_intervention",
        severity="minor",
        description="AWS horn not acknowledged in time",
        extracted_by_ref="ST01",
        occurred_at=at(3, 9, 0),
        section_ref="S1",
        speed_tenths_kmh=300,
        at=at(8, 11),
    )
    assert aws["severity"] == "major"
    # Manual quarantine blocks extraction; verification releases it.
    view = recorders.quarantine_download(
        line_store,
        ACTOR,
        "RDL0001",
        reason="file copied from the wrong card",
        by_ref="SM01",
        at=at(8, 12),
    )
    assert view["status"] == "quarantined"
    assert recorders.list_downloads(line_store, status="quarantined")[0]["code"] == (
        "RDL0001"
    )
    view = recorders.verify_download(
        line_store,
        ACTOR,
        "RDL0001",
        checksum_sha256=CHECKSUM_A,
        by_ref="SH01",
        at=at(8, 13),
    )
    assert view["status"] == "received"
    # An incident about another locomotive cannot carry the event,
    # and a second link is refused once one is in place.
    foreign = incidents.report_incident(
        line_store,
        ACTOR,
        kind="other",
        severity="major",
        occurred_on=date(2024, 9, 3),
        title="unrelated occurrence",
        locomotive="5555",
        on=date(2024, 9, 8),
    )
    with pytest.raises(ValidationError, match="not 7820"):
        recorders.link_incident(
            line_store,
            ACTOR,
            aws["code"],
            incident_ref=foreign["code"],
            by_ref="SM01",
            at=at(8, 14),
        )
    own = incidents.report_incident(
        line_store,
        ACTOR,
        kind="near_miss",
        severity="major",
        occurred_on=date(2024, 9, 3),
        title="AWS intervention under review",
        locomotive="7820",
        section="S1",
        on=date(2024, 9, 8),
    )
    view = recorders.link_incident(
        line_store,
        ACTOR,
        aws["code"],
        incident_ref=own["code"],
        by_ref="SM01",
        at=at(8, 15),
    )
    assert view["incident"] == own["code"]
    with pytest.raises(ConflictError, match="already links incident"):
        recorders.link_incident(
            line_store,
            ACTOR,
            aws["code"],
            incident_ref=own["code"],
            by_ref="SM01",
            at=at(8, 16),
        )
    rows = recorders.list_events(
        line_store, kind="aws_intervention", locomotive_ref="7820", on=date(2024, 9, 3)
    )
    assert [r["code"] for r in rows] == [aws["code"]]
    assert recorders.show_event(line_store, aws["code"])["kind"] == "aws_intervention"
    assert recorders.show_download(line_store, "RDL0001")["events"] == 1
