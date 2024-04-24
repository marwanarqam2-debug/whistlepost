from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, stock, turntables
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="FIT01", name="Fred Fitter")
    crew.add_person(store, ACTOR, code="SHU01", name="Shona Shunter")
    crew.add_person(store, ACTOR, code="GRD01", name="Gus Guard")
    crew.grant_competency(
        store,
        ACTOR,
        "SHU01",
        role="shunter",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2027, 1, 1),
    )
    # 72t steam locomotive, 18.2m with tender as presented.
    stock.add_locomotive(
        store,
        ACTOR,
        number="7802",
        kind="steam",
        wheel_arrangement="4-6-0",
        weight_kg=72_000,
        max_trailing_kg=300_000,
        max_speed_kmh=60,
        tractive_effort_deci_kn=1200,
        boiler_cert_expires=date(2027, 1, 1),
        exam_due=date(2027, 1, 1),
        home_station="ALP",
    )
    # A heavier, longer engine for the fit rules.
    stock.add_locomotive(
        store,
        ACTOR,
        number="92220",
        kind="steam",
        wheel_arrangement="2-10-0",
        weight_kg=86_000,
        max_trailing_kg=400_000,
        max_speed_kmh=60,
        tractive_effort_deci_kn=1500,
        boiler_cert_expires=date(2027, 1, 1),
        exam_due=date(2027, 1, 1),
        home_station="ALP",
    )


def add_tables(store: Store) -> None:
    turntables.add_table(
        store,
        ACTOR,
        code="TT-ALP",
        station_ref="ALP",
        kind="turntable",
        drive="manual",
        deck_length_mm=19_000,
        capacity_kg=80_000,
        built_year=1911,
        registered_on=ON,
    )
    turntables.add_table(
        store,
        ACTOR,
        code="TT-CIN",
        station_ref="CIN",
        kind="turntable",
        drive="electric",
        deck_length_mm=21_000,
        capacity_kg=100_000,
        registered_on=ON,
    )


def pass_inspection(store: Store, code: str, on: date = ON) -> None:
    turntables.record_inspection(
        store, ACTOR, code, by_ref="FIT01", verdict="pass", on=on
    )


def test_registration_rules(line_store: Store):
    setup_world(line_store)
    add_tables(line_store)
    # One turntable per station; a traverser alongside it is fine.
    with pytest.raises(ConflictError, match="already the turntable"):
        turntables.add_table(
            line_store,
            ACTOR,
            code="TT-AL2",
            station_ref="ALP",
            deck_length_mm=15_000,
            capacity_kg=50_000,
        )
    turntables.add_table(
        line_store,
        ACTOR,
        code="TR-ALP",
        station_ref="ALP",
        kind="traverser",
        drive="electric",
        deck_length_mm=12_000,
        capacity_kg=60_000,
        registered_on=ON,
    )
    with pytest.raises(ConflictError, match="already exists"):
        turntables.add_table(
            line_store,
            ACTOR,
            code="TT-ALP",
            station_ref="BEX",
            deck_length_mm=15_000,
            capacity_kg=50_000,
        )
    with pytest.raises(ValidationError, match="drive"):
        turntables.add_table(
            line_store,
            ACTOR,
            code="TT-BEX",
            station_ref="BEX",
            drive="horse",
            deck_length_mm=15_000,
            capacity_kg=50_000,
        )
    with pytest.raises(NotFoundError):
        turntables.show_table(line_store, "NOPE")


def test_fitness_is_derived_from_inspections(line_store: Store):
    setup_world(line_store)
    add_tables(line_store)
    view = turntables.show_table(line_store, "TT-ALP", on=ON)
    assert view["fit"] is False
    assert "never inspected" in view["fitness_reasons"]
    assert view["wind_limit_kmh"] == 40
    pass_inspection(line_store, "TT-ALP")
    view = turntables.show_table(line_store, "TT-ALP", on=ON)
    assert view["fit"] is True
    assert view["inspection_due_on"] == "2026-12-05"
    # Half a year later the inspection has lapsed.
    view = turntables.show_table(line_store, "TT-ALP", on=date(2026, 12, 20))
    assert view["fit"] is False
    assert any("fell due" in reason for reason in view["fitness_reasons"])
    # Passing with defects needs the defects named, but stays fit.
    with pytest.raises(ValidationError, match="names the defects"):
        turntables.record_inspection(
            line_store,
            ACTOR,
            "TT-CIN",
            by_ref="FIT01",
            verdict="pass_with_defects",
            on=ON,
        )
    view = turntables.record_inspection(
        line_store,
        ACTOR,
        "TT-CIN",
        by_ref="FIT01",
        verdict="pass_with_defects",
        on=ON,
        note="deck boards worn at the rim; booked for renewal",
    )
    assert view["fit"] is True


def test_turning_rules_fit_weight_wind_and_operator(line_store: Store):
    setup_world(line_store)
    add_tables(line_store)
    pass_inspection(line_store, "TT-ALP")
    # Too long for the deck as presented with tender.
    with pytest.raises(ConflictError, match="does not fit"):
        turntables.turn_locomotive(
            line_store,
            ACTOR,
            "TT-ALP",
            locomotive_ref="7802",
            operator_ref="SHU01",
            loco_length_mm=19_400,
            wind_kmh=10,
            on=ON,
        )
    # Fits the deck but outweighs the centre bearing.
    with pytest.raises(ConflictError, match="centre bearing"):
        turntables.turn_locomotive(
            line_store,
            ACTOR,
            "TT-ALP",
            locomotive_ref="92220",
            operator_ref="SHU01",
            loco_length_mm=18_500,
            wind_kmh=10,
            on=ON,
        )
    # A hand-pushed table records the wind, and refuses in a gale.
    with pytest.raises(ValidationError, match="records the wind"):
        turntables.turn_locomotive(
            line_store,
            ACTOR,
            "TT-ALP",
            locomotive_ref="7802",
            operator_ref="SHU01",
            loco_length_mm=18_200,
            on=ON,
        )
    with pytest.raises(ConflictError, match="sail"):
        turntables.turn_locomotive(
            line_store,
            ACTOR,
            "TT-ALP",
            locomotive_ref="7802",
            operator_ref="SHU01",
            loco_length_mm=18_200,
            wind_kmh=55,
            on=ON,
        )
    # The operator holds a shunter competency in date.
    with pytest.raises(ConflictError, match="shunter"):
        turntables.turn_locomotive(
            line_store,
            ACTOR,
            "TT-ALP",
            locomotive_ref="7802",
            operator_ref="GRD01",
            loco_length_mm=18_200,
            wind_kmh=10,
            on=ON,
        )
    view = turntables.turn_locomotive(
        line_store,
        ACTOR,
        "TT-ALP",
        locomotive_ref="7802",
        operator_ref="SHU01",
        loco_length_mm=18_200,
        wind_kmh=10,
        from_road="arrival",
        to_road="shed road 2",
        on=ON,
    )
    assert view["movement"]["clearance_mm"] == 800
    assert view["movement"]["locomotive"] == "7802"
    assert view["movements"] == 1


def test_tight_fit_names_its_banksman(line_store: Store):
    setup_world(line_store)
    add_tables(line_store)
    pass_inspection(line_store, "TT-ALP")
    with pytest.raises(ValidationError, match="banked it"):
        turntables.turn_locomotive(
            line_store,
            ACTOR,
            "TT-ALP",
            locomotive_ref="7802",
            operator_ref="SHU01",
            loco_length_mm=18_850,
            wind_kmh=10,
            on=ON,
        )
    view = turntables.turn_locomotive(
        line_store,
        ACTOR,
        "TT-ALP",
        locomotive_ref="7802",
        operator_ref="SHU01",
        loco_length_mm=18_850,
        wind_kmh=10,
        on=ON,
        note="banked on by FIT01, watching the tender wheels",
    )
    assert view["movement"]["clearance_mm"] == 150


def test_failed_inspection_defects_and_proving(line_store: Store):
    setup_world(line_store)
    add_tables(line_store)
    pass_inspection(line_store, "TT-ALP")
    with pytest.raises(ValidationError, match="what failed"):
        turntables.record_inspection(
            line_store, ACTOR, "TT-ALP", by_ref="FIT01", verdict="fail", on=ON
        )
    view = turntables.record_inspection(
        line_store,
        ACTOR,
        "TT-ALP",
        by_ref="FIT01",
        verdict="fail",
        on=ON,
        note="centre casting cracked at the pivot",
    )
    assert view["status"] == "out_of_service"
    assert view["open_defects"][0]["severity"] == "major"
    assert view["open_defects"][0]["due_on"] == "2026-06-20"
    assert view["fit"] is False
    with pytest.raises(ConflictError, match="not fit to turn"):
        turntables.turn_locomotive(
            line_store,
            ACTOR,
            "TT-ALP",
            locomotive_ref="7802",
            operator_ref="SHU01",
            loco_length_mm=18_200,
            wind_kmh=10,
            on=ON,
        )
    defect_code = view["open_defects"][0]["code"]
    view = turntables.remedy_defect(
        line_store,
        ACTOR,
        defect_code,
        by_ref="FIT01",
        remedy_note="casting stitched and load-tested",
        cost_cents=250_000,
        on=date(2026, 6, 12),
    )
    # Repaired is not proved: still out until an inspection passes.
    assert view["status"] == "out_of_service"
    assert view["open_defects"] == []
    view = turntables.record_inspection(
        line_store,
        ACTOR,
        "TT-ALP",
        by_ref="FIT01",
        verdict="pass",
        on=date(2026, 6, 12),
    )
    assert view["status"] == "in_service"
    assert view["fit"] is True
    with pytest.raises(ConflictError, match="already remedied"):
        turntables.remedy_defect(
            line_store,
            ACTOR,
            defect_code,
            by_ref="FIT01",
            remedy_note="again",
            on=date(2026, 6, 13),
        )


def test_minor_defect_does_not_stop_the_table(line_store: Store):
    setup_world(line_store)
    add_tables(line_store)
    pass_inspection(line_store, "TT-ALP")
    view = turntables.report_defect(
        line_store,
        ACTOR,
        "TT-ALP",
        severity="minor",
        description="handrail bent at the pushing end",
        by_ref="SHU01",
        on=ON,
    )
    assert view["status"] == "in_service"
    assert view["fit"] is True
    assert view["open_defects"][0]["due_on"] == "2026-08-05"
    # A critical defect takes it out at once.
    view = turntables.report_defect(
        line_store,
        ACTOR,
        "TT-ALP",
        severity="critical",
        description="deck dropped 40mm at the rim under load",
        by_ref="SHU01",
        on=ON,
    )
    assert view["status"] == "out_of_service"
    assert view["fit"] is False


def test_lockout_blocks_and_releases(line_store: Store):
    setup_world(line_store)
    add_tables(line_store)
    pass_inspection(line_store, "TT-ALP")
    view = turntables.lock_out(
        line_store,
        ACTOR,
        "TT-ALP",
        by_ref="FIT01",
        reason="pit drained for centre bearing renewal",
        starts_on=ON,
        ends_on=date(2026, 6, 20),
    )
    assert view["fit"] is False
    assert view["lockout"]["reason"].startswith("pit drained")
    lockout_code = view["lockout"]["code"]
    with pytest.raises(ConflictError, match="do not overlap"):
        turntables.lock_out(
            line_store,
            ACTOR,
            "TT-ALP",
            by_ref="FIT01",
            reason="second job",
            starts_on=date(2026, 6, 10),
        )
    with pytest.raises(ConflictError, match="not fit to turn"):
        turntables.turn_locomotive(
            line_store,
            ACTOR,
            "TT-ALP",
            locomotive_ref="7802",
            operator_ref="SHU01",
            loco_length_mm=18_200,
            wind_kmh=10,
            on=date(2026, 6, 10),
        )
    # After the planned end the table is usable again even unreleased;
    # releasing early names who did it.
    view = turntables.show_table(line_store, "TT-ALP", on=date(2026, 6, 21))
    assert view["lockout"] is None
    view = turntables.release_lockout(
        line_store, ACTOR, lockout_code, by_ref="FIT01", on=date(2026, 6, 15)
    )
    assert view["fit"] is True
    with pytest.raises(ConflictError, match="was released"):
        turntables.release_lockout(
            line_store, ACTOR, lockout_code, by_ref="FIT01", on=date(2026, 6, 16)
        )


def test_withdrawal_gates_due_and_report(line_store: Store):
    setup_world(line_store)
    add_tables(line_store)
    pass_inspection(line_store, "TT-ALP")
    turntables.turn_locomotive(
        line_store,
        ACTOR,
        "TT-ALP",
        locomotive_ref="7802",
        operator_ref="SHU01",
        loco_length_mm=18_200,
        wind_kmh=10,
        on=ON,
    )
    turntables.lock_out(
        line_store,
        ACTOR,
        "TT-CIN",
        by_ref="FIT01",
        reason="motor rewind",
        starts_on=ON,
    )
    with pytest.raises(ConflictError, match="locked out"):
        turntables.set_status(
            line_store, ACTOR, "TT-CIN", "withdrawn", reason="end of life", on=ON
        )
    due = turntables.due_list(line_store, on=ON)
    assert {entry["table"] for entry in due["unfit_tables"]} == {"TT-CIN"}
    assert [entry["table"] for entry in due["active_lockouts"]] == ["TT-CIN"]
    # TT-CIN was never inspected, so it owes one now.
    assert "TT-CIN" in {entry["table"] for entry in due["inspections_due"]}
    report = turntables.report(line_store, on=ON)
    assert report["tables"] == 2
    assert report["by_drive"] == {"manual": 1, "electric": 1}
    assert report["movements"] == 1
    assert report["busiest_table"] == "TT-ALP"
    assert report["locked_out"] == 1
    view = turntables.set_status(
        line_store, ACTOR, "TT-ALP", "withdrawn", reason="replaced", on=ON
    )
    assert view["status"] == "withdrawn"
    # Withdrawing frees the station for its replacement.
    turntables.add_table(
        line_store,
        ACTOR,
        code="TT-AL2",
        station_ref="ALP",
        drive="vacuum",
        deck_length_mm=20_000,
        capacity_kg=90_000,
        registered_on=ON,
    )
