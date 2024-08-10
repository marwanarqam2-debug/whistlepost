import pytest
from conftest import ACTOR
from test_crew import qualified
from test_tickets import setup_train
from test_trains import ON

from whistlepost import block, line, trains
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store


def second_service(store: Store) -> None:
    trains.plan_service(
        store,
        ACTOR,
        code="2A02",
        service_date=ON,
        formation_ref="SET-A",
        from_station="ALP",
        to_station="CIN",
        depart_min=11 * 60,
        arrive_min=11 * 60 + 35,
    )


def accept(store: Store, **kw: object) -> dict:
    args: dict = {
        "section_ref": "S1",
        "service_ref": "2A01",
        "signalman_ref": "SG01",
        "accepted_min": 8 * 60 + 55,
        "on": ON,
    }
    args.update(kw)
    return block.accept_train(store, ACTOR, **args)  # type: ignore[arg-type]


def test_accept_enter_clear_cycle(line_store: Store) -> None:
    setup_train(line_store)
    qualified(line_store, "SG01", "signalman")
    movement = accept(line_store)
    assert movement["code"] == "BLK0001"
    assert movement["direction"] == "down"
    assert movement["expected_min"] == 10  # 6.4 km at 40 km/h
    state = block.section_state(line_store, "S1")
    assert state["occupied"] is True
    assert state["live_movement"]["service"] == "2A01"
    with pytest.raises(ValidationError):  # register runs forwards
        block.enter_section(
            line_store,
            ACTOR,
            movement_ref="BLK0001",
            entered_min=8 * 60 + 50,
        )
    entered = block.enter_section(
        line_store, ACTOR, movement_ref="BLK0001", entered_min=9 * 60
    )
    assert entered["status"] == "entered"
    with pytest.raises(ConflictError):  # in section: clear, never cancel
        block.cancel_movement(
            line_store, ACTOR, movement_ref="BLK0001", reason="changed mind"
        )
    cleared = block.clear_section(
        line_store,
        ACTOR,
        movement_ref="BLK0001",
        cleared_min=9 * 60 + 11,
    )
    assert cleared["occupation_min"] == 11
    assert cleared["overlong"] is False
    state = block.section_state(line_store, "S1")
    assert state["occupied"] is False
    assert state["last_cleared"]["code"] == "BLK0001"
    with pytest.raises(NotFoundError):
        block.enter_section(line_store, ACTOR, movement_ref="BLK9999", entered_min=600)


def test_one_train_in_section(line_store: Store) -> None:
    setup_train(line_store)
    second_service(line_store)
    qualified(line_store, "SG01", "signalman")
    accept(line_store)
    with pytest.raises(ConflictError):  # token is out
        accept(line_store, service_ref="2A02", accepted_min=10 * 60 + 55)
    # The other section is free for the same train's next leg.
    other = accept(line_store, section_ref="S2", accepted_min=9 * 60 + 12)
    assert other["section"] == "S2"
    cancelled = block.cancel_movement(
        line_store,
        ACTOR,
        movement_ref=other["code"],
        reason="train failed at Bexhill Road",
    )
    assert cancelled["status"] == "cancelled"
    again = accept(line_store, section_ref="S2", accepted_min=9 * 60 + 20)
    assert again["status"] == "accepted"


def test_signalman_competency_required(line_store: Store) -> None:
    setup_train(line_store)
    qualified(line_store, "DR01", "driver")
    with pytest.raises(ConflictError):  # driver is not a signalman
        accept(line_store, signalman_ref="DR01")
    from datetime import date

    qualified(line_store, "SG02", "signalman", expires=date(2024, 1, 1))
    with pytest.raises(ConflictError):  # expired before ON
        accept(line_store, signalman_ref="SG02")


def test_section_and_service_rules(line_store: Store) -> None:
    setup_train(line_store)
    qualified(line_store, "SG01", "signalman")
    line.add_station(line_store, ACTOR, code="DUN", name="Dunmere", milepost_m=15000)
    line.add_section(
        line_store,
        ACTOR,
        code="S3",
        from_station="CIN",
        to_station="DUN",
        length_m=3200,
        gradient_denominator=0,
        speed_limit_kmh=25,
    )
    with pytest.raises(ConflictError):  # 2A01 never reaches S3
        accept(line_store, section_ref="S3")
    trains.set_service_status(line_store, ACTOR, "2A01", "cancelled", on=ON)
    with pytest.raises(ConflictError):
        accept(line_store)


def test_overlong_occupation_flagged(line_store: Store) -> None:
    setup_train(line_store)
    qualified(line_store, "SG01", "signalman")
    movement = accept(line_store)
    block.enter_section(
        line_store, ACTOR, movement_ref=movement["code"], entered_min=9 * 60
    )
    cleared = block.clear_section(
        line_store,
        ACTOR,
        movement_ref=movement["code"],
        cleared_min=9 * 60 + 45,  # 45 min against 10 expected
    )
    assert cleared["overlong"] is True
    report = block.block_report(line_store, from_date=ON, to_date=ON)
    assert report["movements"] == 1
    assert report["average_occupation_min"] == 45.0
    assert [i["code"] for i in report["irregularities"]] == [movement["code"]]
    assert report["by_section"][0]["overlong"] == 1
    assert report["by_signalman"][0]["signalman"] == "SG01"
    with pytest.raises(ValidationError):
        block.list_movements(line_store, status="lost")
    assert len(block.list_movements(line_store, on=ON)) == 1
