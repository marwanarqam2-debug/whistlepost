from datetime import date

import pytest
from conftest import ACTOR
from test_trains import ready_passenger

from whistlepost import crew, lamps, trains
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="SIG01", name="Sue Signalman")
    crew.add_person(store, ACTOR, code="GRD01", name="Gus Guard")


def add_lamps(store: Store) -> None:
    lamps.add_lamp(
        store,
        ACTOR,
        code="TAIL-01",
        kind="tail",
        power="oil",
        station_ref="ALP",
        registered_on=ON,
    )
    lamps.add_lamp(
        store,
        ACTOR,
        code="TAIL-02",
        kind="tail",
        power="oil",
        station_ref="ALP",
        registered_on=ON,
    )
    lamps.add_lamp(
        store,
        ACTOR,
        code="HAND-01",
        kind="hand",
        power="electric",
        station_ref="ALP",
        registered_on=ON,
    )
    lamps.add_lamp(
        store,
        ACTOR,
        code="PLAT-01",
        kind="platform",
        power="oil",
        station_ref="ALP",
        registered_on=ON,
    )


def pass_service(store: Store, code: str, on: date = ON, level: int = 800) -> None:
    lamps.record_service(
        store,
        ACTOR,
        code,
        by_ref="SIG01",
        result="pass",
        fuel_level_ml=level,
        wick_trimmed=True,
        on=on,
    )


def stock_up(store: Store, ml: int = 20_000) -> None:
    lamps.deliver_fuel(
        store,
        ACTOR,
        "ALP",
        ml=ml,
        by_ref="SIG01",
        cost_cents=4200,
        on=ON,
        note="paraffin drum from the oil merchant",
    )


def test_registration_rules(line_store: Store):
    setup_world(line_store)
    with pytest.raises(NotFoundError):
        lamps.add_lamp(
            line_store,
            ACTOR,
            code="TAIL-X",
            kind="tail",
            power="oil",
            station_ref="NOPE",
        )
    add_lamps(line_store)
    view = lamps.show_lamp(line_store, "TAIL-01", on=ON)
    assert view["kind"] == "tail"
    assert view["home_station"] == "ALP"
    with pytest.raises(ConflictError, match="already exists"):
        lamps.add_lamp(
            line_store,
            ACTOR,
            code="TAIL-01",
            kind="tail",
            power="oil",
            station_ref="ALP",
        )
    with pytest.raises(NotFoundError):
        lamps.show_lamp(line_store, "NOPE")


def test_fitness_is_derived_from_services(line_store: Store):
    setup_world(line_store)
    add_lamps(line_store)
    view = lamps.show_lamp(line_store, "TAIL-01", on=ON)
    assert view["fit"] is False
    assert "never serviced" in view["fitness_reasons"]
    pass_service(line_store, "TAIL-01")
    view = lamps.show_lamp(line_store, "TAIL-01", on=ON)
    assert view["fit"] is True
    assert view["service_due_on"] == "2026-06-13"  # tail lamps weekly
    # A week later the wick clock has run out.
    view = lamps.show_lamp(line_store, "TAIL-01", on=date(2026, 6, 20))
    assert view["fit"] is False
    assert any("fell due" in reason for reason in view["fitness_reasons"])
    # A near-empty tank at service is not fit to start a turn.
    pass_service(line_store, "TAIL-02", level=50)
    view = lamps.show_lamp(line_store, "TAIL-02", on=ON)
    assert view["fit"] is False
    assert any("50ml" in reason for reason in view["fitness_reasons"])
    # A flat battery likewise, on the hand lamp's monthly clock.
    lamps.record_service(
        line_store,
        ACTOR,
        "HAND-01",
        by_ref="SIG01",
        result="pass",
        battery_percent=10,
        on=ON,
    )
    view = lamps.show_lamp(line_store, "HAND-01", on=ON)
    assert view["fit"] is False
    assert view["service_due_on"] == "2026-07-06"
    assert any("battery" in reason for reason in view["fitness_reasons"])


def test_service_must_match_the_lamp(line_store: Store):
    setup_world(line_store)
    add_lamps(line_store)
    with pytest.raises(ValidationError, match="trimming the wick"):
        lamps.record_service(
            line_store,
            ACTOR,
            "TAIL-01",
            by_ref="SIG01",
            result="pass",
            fuel_level_ml=800,
            on=ON,
        )
    with pytest.raises(ValidationError, match="fuel level"):
        lamps.record_service(
            line_store,
            ACTOR,
            "TAIL-01",
            by_ref="SIG01",
            result="pass",
            wick_trimmed=True,
            on=ON,
        )
    with pytest.raises(ValidationError, match="will not go in"):
        pass_service(line_store, "TAIL-01", level=5000)
    with pytest.raises(ValidationError, match="no battery"):
        lamps.record_service(
            line_store,
            ACTOR,
            "TAIL-01",
            by_ref="SIG01",
            result="pass",
            fuel_level_ml=800,
            battery_percent=90,
            wick_trimmed=True,
            on=ON,
        )
    with pytest.raises(ValidationError, match="no wick"):
        lamps.record_service(
            line_store,
            ACTOR,
            "HAND-01",
            by_ref="SIG01",
            result="pass",
            battery_percent=90,
            wick_trimmed=True,
            on=ON,
        )


def test_issue_only_fit_lamps_and_draws_paraffin(line_store: Store):
    setup_world(line_store)
    add_lamps(line_store)
    pass_service(line_store, "PLAT-01", level=1200)
    with pytest.raises(ValidationError, match="stays where it is fixed"):
        lamps.issue_lamp(line_store, ACTOR, "PLAT-01", holder_ref="GRD01", on=ON)
    with pytest.raises(ConflictError, match="not fit to issue"):
        lamps.issue_lamp(line_store, ACTOR, "TAIL-01", holder_ref="GRD01", on=ON)
    pass_service(line_store, "TAIL-01")
    # Fit, but the lamp room is dry: issuing draws a 250ml top-up.
    with pytest.raises(ConflictError, match="take a delivery first"):
        lamps.issue_lamp(line_store, ACTOR, "TAIL-01", holder_ref="GRD01", on=ON)
    stock_up(line_store)
    view = lamps.issue_lamp(line_store, ACTOR, "TAIL-01", holder_ref="GRD01", on=ON)
    assert view["issued_to"] == {
        "person": "GRD01",
        "service": None,
        "since": "2026-06-06",
        "fuel_ml": 250,
    }
    assert lamps.fuel_report(line_store, "ALP", on=ON)["balance_ml"] == 19_750
    with pytest.raises(ConflictError, match="already issued"):
        lamps.issue_lamp(line_store, ACTOR, "TAIL-01", holder_ref="SIG01", on=ON)
    view = lamps.return_lamp(line_store, ACTOR, "TAIL-01", on=ON)
    assert view["issued_to"] is None
    with pytest.raises(ConflictError, match="not issued out"):
        lamps.return_lamp(line_store, ACTOR, "TAIL-01", on=ON)


def test_one_tail_lamp_per_train(line_store: Store):
    setup_world(line_store)
    add_lamps(line_store)
    stock_up(line_store)
    ready_passenger(line_store)
    trains.plan_service(
        line_store,
        ACTOR,
        code="2A01",
        service_date=ON,
        formation_ref="SET-A",
        from_station="ALP",
        to_station="CIN",
        depart_min=600,
        arrive_min=660,
    )
    pass_service(line_store, "TAIL-01")
    pass_service(line_store, "TAIL-02")
    view = lamps.issue_lamp(
        line_store,
        ACTOR,
        "TAIL-01",
        holder_ref="GRD01",
        service_ref="2A01",
        on=ON,
    )
    assert view["issued_to"]["service"] == "2A01"
    with pytest.raises(ConflictError, match="a train has one"):
        lamps.issue_lamp(
            line_store,
            ACTOR,
            "TAIL-02",
            holder_ref="SIG01",
            service_ref="2A01",
            on=ON,
        )
    # No such train that day is a plain unknown reference.
    lamps.return_lamp(line_store, ACTOR, "TAIL-01", on=ON)
    with pytest.raises(NotFoundError):
        lamps.issue_lamp(
            line_store,
            ACTOR,
            "TAIL-01",
            holder_ref="GRD01",
            service_ref="9Z99",
            on=ON,
        )


def test_returned_damaged_raises_a_defect(line_store: Store):
    setup_world(line_store)
    add_lamps(line_store)
    stock_up(line_store)
    pass_service(line_store, "TAIL-01")
    lamps.issue_lamp(line_store, ACTOR, "TAIL-01", holder_ref="GRD01", on=ON)
    with pytest.raises(ValidationError, match="what is damaged"):
        lamps.return_lamp(line_store, ACTOR, "TAIL-01", condition_in="damaged", on=ON)
    view = lamps.return_lamp(
        line_store,
        ACTOR,
        "TAIL-01",
        condition_in="damaged",
        on=ON,
        note="dropped on the platform; red glass cracked",
    )
    assert view["status"] == "out_of_service"
    assert view["open_defects"][0]["severity"] == "major"
    assert view["open_defects"][0]["due_on"] == "2026-06-13"
    assert view["fit"] is False


def test_returned_empty_waits_for_a_service(line_store: Store):
    setup_world(line_store)
    add_lamps(line_store)
    stock_up(line_store)
    pass_service(line_store, "TAIL-01")
    lamps.issue_lamp(line_store, ACTOR, "TAIL-01", holder_ref="GRD01", on=ON)
    with pytest.raises(ValidationError, match="comes back empty"):
        lamps.return_lamp(
            line_store, ACTOR, "TAIL-01", condition_in="flat_battery", on=ON
        )
    view = lamps.return_lamp(line_store, ACTOR, "TAIL-01", condition_in="empty", on=ON)
    assert view["status"] == "out_of_service"
    assert view["open_defects"] == []
    with pytest.raises(ConflictError, match="not fit to issue"):
        lamps.issue_lamp(line_store, ACTOR, "TAIL-01", holder_ref="GRD01", on=ON)
    pass_service(line_store, "TAIL-01", on=date(2026, 6, 7))
    view = lamps.show_lamp(line_store, "TAIL-01", on=date(2026, 6, 7))
    assert view["status"] == "in_service"
    assert view["fit"] is True


def test_failed_service_defects_and_repair_needs_proving(line_store: Store):
    setup_world(line_store)
    add_lamps(line_store)
    pass_service(line_store, "TAIL-01")
    with pytest.raises(ValidationError, match="what failed"):
        lamps.record_service(
            line_store, ACTOR, "TAIL-01", by_ref="SIG01", result="fail", on=ON
        )
    view = lamps.record_service(
        line_store,
        ACTOR,
        "TAIL-01",
        by_ref="SIG01",
        result="fail",
        on=ON,
        note="burner choked; flame smokes and dies",
    )
    assert view["status"] == "out_of_service"
    defect_code = view["open_defects"][0]["code"]
    view = lamps.remedy_defect(
        line_store,
        ACTOR,
        defect_code,
        by_ref="SIG01",
        remedy_note="burner stripped and cleaned",
        cost_cents=900,
        on=date(2026, 6, 8),
    )
    # Repaired is not proved: still out until a service passes.
    assert view["status"] == "out_of_service"
    assert view["open_defects"] == []
    pass_service(line_store, "TAIL-01", on=date(2026, 6, 8))
    view = lamps.show_lamp(line_store, "TAIL-01", on=date(2026, 6, 8))
    assert view["status"] == "in_service"
    assert view["fit"] is True
    with pytest.raises(ConflictError, match="already remedied"):
        lamps.remedy_defect(
            line_store,
            ACTOR,
            defect_code,
            by_ref="SIG01",
            remedy_note="again",
            on=date(2026, 6, 9),
        )


def test_fuel_ledger_and_low_stock(line_store: Store):
    setup_world(line_store)
    add_lamps(line_store)
    view = lamps.fuel_report(line_store, "ALP", on=ON)
    assert view["balance_ml"] == 0
    assert view["low_stock"] is True
    stock_up(line_store, ml=5000)
    view = lamps.fuel_report(line_store, "ALP", on=ON)
    assert view["balance_ml"] == 5000
    assert view["delivered_ml"] == 5000
    assert view["issued_ml"] == 0
    assert view["low_stock"] is False
    report = lamps.fuel_report(line_store, on=ON)
    assert report["balance_ml"] == 5000
    assert report["low_stock"] == []
    # A station with no oil lamps and no ledger stays off the report.
    assert [v["station"] for v in report["stations"]] == ["ALP"]


def test_withdrawal_gates_due_list_and_report(line_store: Store):
    setup_world(line_store)
    add_lamps(line_store)
    stock_up(line_store, ml=1000)  # under the 2000ml low-stock line
    pass_service(line_store, "TAIL-01")
    lamps.issue_lamp(line_store, ACTOR, "TAIL-01", holder_ref="GRD01", on=ON)
    with pytest.raises(ConflictError, match="issued out"):
        lamps.set_status(
            line_store, ACTOR, "TAIL-01", "withdrawn", reason="end of life", on=ON
        )
    lamps.return_lamp(line_store, ACTOR, "TAIL-01", on=ON)
    view = lamps.set_status(
        line_store, ACTOR, "TAIL-01", "withdrawn", reason="end of life", on=ON
    )
    assert view["status"] == "withdrawn"
    report = lamps.report(line_store, on=ON)
    assert report["lamps"] == 4
    assert report["by_kind"] == {"tail": 2, "hand": 1, "platform": 1}
    assert report["issues"] == 1
    assert report["fuel_issued_ml"] == 250
    assert report["fuel_balance_ml"] == 750
    assert report["low_fuel_stock"] == ["ALP"]
    due = lamps.due_list(line_store, on=ON)
    # TAIL-02, HAND-01 and PLAT-01 were never serviced; stock is low.
    assert {entry["lamp"] for entry in due["unfit_lamps"]} == {
        "TAIL-02",
        "HAND-01",
        "PLAT-01",
    }
    assert due["low_fuel_stock"] == ["ALP"]
