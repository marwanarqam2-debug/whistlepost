from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, fire, stock
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="FS01", name="Fran Safety")
    stock.add_locomotive(
        store,
        ACTOR,
        number="7802",
        kind="steam",
        wheel_arrangement="2-6-0",
        weight_kg=52000,
        max_trailing_kg=240000,
        max_speed_kmh=60,
        tractive_effort_deci_kn=850,
        boiler_cert_expires=date(2025, 3, 31),
        exam_due=date(2024, 12, 1),
        home_station="ALP",
    )


def add_equipment(store: Store) -> None:
    fire.add_equipment(
        store,
        ACTOR,
        code="EXT-ALP-1",
        kind="extinguisher_foam",
        station_ref="ALP",
        location_note="booking hall by the door",
        capacity="9l",
        registered_on=date(2024, 1, 1),
    )
    fire.add_equipment(
        store,
        ACTOR,
        code="EXT-7802",
        kind="extinguisher_dry_powder",
        locomotive_ref="7802",
        location_note="cab, fireman's side",
        capacity="6kg",
        registered_on=date(2024, 1, 1),
    )
    fire.add_equipment(
        store,
        ACTOR,
        code="ALM-ALP-1",
        kind="alarm_point",
        station_ref="ALP",
        location_note="platform 1 ramp",
        registered_on=date(2024, 1, 1),
    )


def check_both(store: Store, code: str, on: date) -> None:
    fire.record_check(
        store,
        ACTOR,
        code,
        kind="routine",
        result="pass",
        checked_by_ref="FS01",
        on=on,
    )
    fire.record_check(
        store,
        ACTOR,
        code,
        kind="service",
        result="pass",
        checked_by_ref="FS01",
        on=on,
    )


def test_registration_rules(line_store: Store) -> None:
    setup_world(line_store)
    add_equipment(line_store)
    view = fire.show_equipment(line_store, "EXT-ALP-1", on=ON)
    assert view["place"] == "station ALP"
    assert view["routine_interval_days"] == 30
    assert view["service_interval_days"] == 365
    assert view["fit"] is False  # never checked
    alarm = fire.show_equipment(line_store, "ALM-ALP-1", on=ON)
    assert alarm["routine_interval_days"] == 7
    assert alarm["service_interval_days"] == 182
    with pytest.raises(ValidationError, match="not carried on a locomotive"):
        fire.add_equipment(
            line_store,
            ACTOR,
            code="EXT-BAD",
            kind="extinguisher_water",
            locomotive_ref="7802",
        )
    with pytest.raises(ValidationError, match="exactly one"):
        fire.add_equipment(
            line_store,
            ACTOR,
            code="EXT-BAD",
            kind="extinguisher_co2",
            station_ref="ALP",
            locomotive_ref="7802",
        )
    with pytest.raises(ValidationError, match="plumbed in"):
        fire.add_equipment(
            line_store,
            ACTOR,
            code="HSE-BAD",
            kind="hose_reel",
            locomotive_ref="7802",
        )


def test_check_clocks_and_failed_checks(line_store: Store) -> None:
    setup_world(line_store)
    add_equipment(line_store)
    check_both(line_store, "EXT-ALP-1", date(2024, 6, 1))
    view = fire.show_equipment(line_store, "EXT-ALP-1", on=ON)
    assert view["fit"] is True
    assert view["routine_due_on"] == "2024-07-01"
    assert view["service_due_on"] == "2025-06-01"
    # A failed routine check is a minor defect; a failed service major.
    failed = fire.record_check(
        line_store,
        ACTOR,
        "ALM-ALP-1",
        kind="routine",
        result="fail",
        checked_by_ref="FS01",
        on=date(2024, 6, 2),
        note="glass cracked, no sounder",
    )
    assert failed["open_defects"][0]["severity"] == "minor"
    assert failed["fit"] is False
    failed_service = fire.record_check(
        line_store,
        ACTOR,
        "EXT-7802",
        kind="service",
        result="fail",
        checked_by_ref="FS01",
        on=date(2024, 6, 2),
        note="pressure gauge in the red",
    )
    assert failed_service["open_defects"][0]["severity"] == "major"
    assert failed_service["open_defects"][0]["due_on"] == "2024-06-16"
    with pytest.raises(ValidationError, match="failure note"):
        fire.record_check(
            line_store,
            ACTOR,
            "EXT-ALP-1",
            kind="routine",
            result="fail",
            checked_by_ref="FS01",
            on=ON,
        )


def test_discharge_and_return_to_use(line_store: Store) -> None:
    setup_world(line_store)
    add_equipment(line_store)
    check_both(line_store, "EXT-7802", date(2024, 6, 1))
    discharged = fire.record_discharge(
        line_store,
        ACTOR,
        "EXT-7802",
        reason="fire",
        reported_by_ref="FS01",
        on=date(2024, 6, 3),
        note="ashpan fire at Bexhill, put out in seconds",
    )
    assert discharged["status"] == "discharged"
    assert discharged["fit"] is False
    assert discharged["discharges"] == 1
    # A routine look-over does not return it to use.
    with pytest.raises(ConflictError, match="only a service check"):
        fire.record_check(
            line_store,
            ACTOR,
            "EXT-7802",
            kind="routine",
            result="pass",
            checked_by_ref="FS01",
            on=date(2024, 6, 4),
        )
    back = fire.record_check(
        line_store,
        ACTOR,
        "EXT-7802",
        kind="service",
        result="pass",
        checked_by_ref="FS01",
        on=date(2024, 6, 5),
        note="refilled and re-pressurised",
    )
    assert back["status"] == "active"
    with pytest.raises(ConflictError, match="cannot discharge"):
        fire.record_discharge(
            line_store,
            ACTOR,
            "ALM-ALP-1",
            reason="accidental",
            reported_by_ref="FS01",
            on=ON,
            note="knocked",
        )
    with pytest.raises(ValidationError, match="record a discharge"):
        fire.set_status(line_store, ACTOR, "EXT-ALP-1", "discharged", reason="used")


def test_defect_remedy(line_store: Store) -> None:
    setup_world(line_store)
    add_equipment(line_store)
    check_both(line_store, "EXT-ALP-1", date(2024, 6, 1))
    defect = fire.report_defect(
        line_store,
        ACTOR,
        "EXT-ALP-1",
        severity="critical",
        description="Hose perished through",
        reported_by_ref="FS01",
        on=date(2024, 6, 2),
    )["defect"]["code"]
    with pytest.raises(ConflictError, match="open defect"):
        fire.set_status(
            line_store, ACTOR, "EXT-ALP-1", "withdrawn", reason="Scrapped", on=ON
        )
    remedied = fire.remedy_defect(
        line_store,
        ACTOR,
        defect,
        remedied_by_ref="FS01",
        note="New hose fitted",
        cost_cents=4500,
        on=date(2024, 6, 4),
    )
    assert remedied["defect"]["days_open"] == 2
    assert remedied["open_defects"] == []
    assert remedied["fit"] is True


def test_drills_and_station_readiness(line_store: Store) -> None:
    setup_world(line_store)
    add_equipment(line_store)
    check_both(line_store, "EXT-ALP-1", date(2024, 6, 1))
    check_both(line_store, "ALM-ALP-1", date(2024, 6, 5))
    ready = fire.station_readiness(line_store, "ALP", on=ON)
    assert ready["ready"] is False  # never drilled
    assert any("never drilled" in r for r in ready["readiness_reasons"])
    drilled = fire.record_drill(
        line_store,
        ACTOR,
        station_ref="ALP",
        scenario="station_building",
        led_by_ref="FS01",
        people_present=42,
        people_evacuated=42,
        evacuation_minutes=4,
        on=date(2024, 6, 6),
    )
    assert drilled["drill"]["verdict"] == "pass"
    assert drilled["ready"] is True
    assert drilled["drill_due_on"] == "2024-12-05"
    slow = fire.record_drill(
        line_store,
        ACTOR,
        station_ref="BEX",
        scenario="train_at_platform",
        led_by_ref="FS01",
        people_present=80,
        people_evacuated=80,
        evacuation_minutes=9,
        on=date(2024, 6, 6),
    )
    assert slow["drill"]["verdict"] == "advisory"
    with pytest.raises(ValidationError, match="follow-up note"):
        fire.record_drill(
            line_store,
            ACTOR,
            station_ref="BEX",
            scenario="station_building",
            led_by_ref="FS01",
            people_present=10,
            people_evacuated=9,
            evacuation_minutes=3,
            on=date(2024, 6, 6),
        )
    failed = fire.record_drill(
        line_store,
        ACTOR,
        station_ref="BEX",
        scenario="station_building",
        led_by_ref="FS01",
        people_present=10,
        people_evacuated=9,
        evacuation_minutes=3,
        on=date(2024, 6, 6),
        note="one volunteer in the ticket office missed the alarm",
    )
    assert failed["drill"]["verdict"] == "fail"
    assert failed["ready"] is False
    with pytest.raises(ValidationError, match="more people got out"):
        fire.record_drill(
            line_store,
            ACTOR,
            station_ref="ALP",
            scenario="other",
            led_by_ref="FS01",
            people_present=5,
            people_evacuated=6,
            evacuation_minutes=2,
            on=ON,
        )


def test_due_and_report(line_store: Store) -> None:
    setup_world(line_store)
    add_equipment(line_store)
    check_both(line_store, "EXT-ALP-1", date(2024, 6, 1))
    fire.record_discharge(
        line_store,
        ACTOR,
        "EXT-7802",
        reason="training",
        reported_by_ref="FS01",
        on=date(2024, 6, 3),
        note="new fireman practice",
    )
    due = fire.due_list(line_store, on=ON)
    assert due["discharged"] == ["EXT-7802"]
    assert {d["equipment"] for d in due["routine_overdue"]} == {"ALM-ALP-1"}
    assert {r["station"] for r in due["stations_not_ready"]} == {
        "ALP",
        "BEX",
        "CIN",
    }
    report = fire.report(line_store, on=ON)
    assert report["equipment"] == 3
    assert report["by_kind"]["alarm_point"] == 1
    assert report["discharges_by_reason"] == {"training": 1}
    listed = fire.list_equipment(line_store, station_ref="ALP", on=ON)
    assert [v["code"] for v in listed] == ["ALM-ALP-1", "EXT-ALP-1"]
    with pytest.raises(ValidationError, match="kind"):
        fire.list_equipment(line_store, kind="bucket_of_sand", on=ON)
