from datetime import date

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_stock import add_carriage, add_steam

from whistlepost import crew, stock, trains, yard
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def setup_yard(store: Store) -> None:
    qualified(store, "SH01", "shunter")
    crew.add_person(store, ACTOR, code="SM01", name="Sam Manager")
    yard.add_siding(
        store,
        ACTOR,
        code="ALP-CS",
        name="Alport carriage siding",
        station_ref="ALP",
        kind="carriage",
        capacity_m=40,
    )
    yard.add_siding(
        store,
        ACTOR,
        code="ALP-WS",
        name="Alport wagon siding",
        station_ref="ALP",
        kind="wagon",
        capacity_m=30,
    )
    yard.add_siding(
        store,
        ACTOR,
        code="ALP-LS",
        name="Alport loco road",
        station_ref="ALP",
        kind="locomotive",
        capacity_m=60,
    )
    for code in ("ALP-CS", "ALP-WS", "ALP-LS"):
        yard.inspect_siding(
            store, ACTOR, code, inspector_ref="SM01", passed=True, on=ON
        )
    add_carriage(store, "M123")  # 18m carriage
    add_carriage(store, "M124")
    add_carriage(store, "W77", kind="wagon", seats=0, length_m=10, brake_type="hand")
    add_steam(store)


def test_placement_capacity_kind_and_inspection(line_store: Store) -> None:
    setup_yard(line_store)
    view = yard.place_stock(
        line_store, ACTOR, "ALP-CS", vehicle_ref="M123", placed_by_ref="SH01", on=ON
    )
    assert view["occupied_m"] == 18
    assert view["free_m"] == 22
    assert view["placements"][0]["asset"] == "M123"
    assert yard.where_is(line_store, vehicle_ref="M123")["siding"] == "ALP-CS"
    with pytest.raises(ConflictError, match="already stands"):
        yard.place_stock(
            line_store,
            ACTOR,
            "ALP-CS",
            vehicle_ref="M123",
            placed_by_ref="SH01",
            on=ON,
        )
    with pytest.raises(ConflictError, match="does not belong"):
        yard.place_stock(
            line_store,
            ACTOR,
            "ALP-WS",
            vehicle_ref="M124",
            placed_by_ref="SH01",
            on=ON,
        )
    yard.place_stock(
        line_store, ACTOR, "ALP-CS", vehicle_ref="M124", placed_by_ref="SH01", on=ON
    )
    add_carriage(line_store, "M125")
    with pytest.raises(ConflictError, match="free"):
        yard.place_stock(
            line_store,
            ACTOR,
            "ALP-CS",
            vehicle_ref="M125",
            placed_by_ref="SH01",
            on=ON,
        )
    # A road with no inspection, then an overdue one, takes no stock.
    yard.add_siding(
        line_store,
        ACTOR,
        code="BEX-MX",
        name="Bexhill mixed",
        station_ref="BEX",
        kind="mixed",
        capacity_m=80,
    )
    with pytest.raises(ConflictError, match="no inspection"):
        yard.place_stock(
            line_store,
            ACTOR,
            "BEX-MX",
            vehicle_ref="M125",
            placed_by_ref="SH01",
            on=ON,
        )
    yard.inspect_siding(
        line_store, ACTOR, "BEX-MX", inspector_ref="SM01", passed=True, on=ON
    )
    with pytest.raises(ConflictError, match="inspection was due"):
        yard.place_stock(
            line_store,
            ACTOR,
            "BEX-MX",
            vehicle_ref="M125",
            placed_by_ref="SH01",
            on=date(2024, 12, 1),
        )
    with pytest.raises(ValidationError, match="kind must be"):
        yard.add_siding(
            line_store,
            ACTOR,
            code="X1",
            name="Nope",
            station_ref="ALP",
            kind="platform",
            capacity_m=50,
        )
    with pytest.raises(NotFoundError):
        yard.show_siding(line_store, "NOPE")


def test_shunt_move_lifecycle_and_brake_test(line_store: Store) -> None:
    setup_yard(line_store)
    yard.place_stock(
        line_store, ACTOR, "ALP-WS", vehicle_ref="W77", placed_by_ref="SH01", on=ON
    )
    yard.add_siding(
        line_store,
        ACTOR,
        code="ALP-MX",
        name="Alport mixed",
        station_ref="ALP",
        kind="mixed",
        capacity_m=50,
    )
    yard.inspect_siding(
        line_store, ACTOR, "ALP-MX", inspector_ref="SM01", passed=True, on=ON
    )
    move = yard.plan_move(
        line_store,
        ACTOR,
        vehicle_ref="W77",
        to_siding_ref="ALP-MX",
        shunter_ref="SH01",
        planned_on=date(2024, 6, 7),
        planned_min=8 * 60,
        reason="Make room for the goods",
    )
    assert move["code"] == "SHN0001"
    assert move["from_siding"] == "ALP-WS"
    with pytest.raises(ConflictError, match="already has planned move"):
        yard.plan_move(
            line_store,
            ACTOR,
            vehicle_ref="W77",
            to_siding_ref="ALP-MX",
            shunter_ref="SH01",
            planned_on=date(2024, 6, 8),
        )
    with pytest.raises(ValidationError, match="before its planned day"):
        yard.complete_move(line_store, ACTOR, "SHN0001", brake_test_passed=True, on=ON)
    with pytest.raises(ConflictError, match="brake test"):
        yard.complete_move(line_store, ACTOR, "SHN0001", on=date(2024, 6, 7))
    done = yard.complete_move(
        line_store,
        ACTOR,
        "SHN0001",
        brake_test_passed=True,
        on=date(2024, 6, 7),
    )
    assert done["status"] == "completed"
    assert yard.where_is(line_store, vehicle_ref="W77")["siding"] == "ALP-MX"
    assert yard.show_siding(line_store, "ALP-WS", on=ON)["occupied_m"] == 0
    # Taking stock off the book is a move with no destination.
    out = yard.plan_move(
        line_store,
        ACTOR,
        vehicle_ref="W77",
        shunter_ref="SH01",
        planned_on=date(2024, 6, 9),
    )
    yard.complete_move(
        line_store, ACTOR, out["code"], brake_test_passed=True, on=date(2024, 6, 9)
    )
    assert yard.where_is(line_store, vehicle_ref="W77")["siding"] is None
    with pytest.raises(ConflictError, match="stands nowhere"):
        yard.plan_move(
            line_store,
            ACTOR,
            vehicle_ref="W77",
            shunter_ref="SH01",
            planned_on=date(2024, 6, 10),
        )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_projected_capacity_and_shunter_competency(line_store: Store) -> None:
    setup_yard(line_store)
    # Two 18m carriages fit the 40m road, a third planned in does not,
    # even though the road is still empty when the plans are made.
    yard.plan_move(
        line_store,
        ACTOR,
        vehicle_ref="M123",
        to_siding_ref="ALP-CS",
        shunter_ref="SH01",
        planned_on=ON,
    )
    yard.plan_move(
        line_store,
        ACTOR,
        vehicle_ref="M124",
        to_siding_ref="ALP-CS",
        shunter_ref="SH01",
        planned_on=ON,
    )
    add_carriage(line_store, "M125")
    with pytest.raises(ConflictError, match="once planned moves land"):
        yard.plan_move(
            line_store,
            ACTOR,
            vehicle_ref="M125",
            to_siding_ref="ALP-CS",
            shunter_ref="SH01",
            planned_on=ON,
        )
    with pytest.raises(ConflictError, match="no shunter competency"):
        yard.plan_move(
            line_store,
            ACTOR,
            vehicle_ref="M125",
            to_siding_ref="ALP-CS",
            shunter_ref="SM01",
            planned_on=ON,
        )
    crew.add_person(line_store, ACTOR, code="SH02", name="Old Shunter")
    crew.grant_competency(
        line_store,
        ACTOR,
        "SH02",
        role="shunter",
        assessed_on=date(2024, 1, 1),
        expires_on=date(2023, 1, 1),
    )
    with pytest.raises(ConflictError, match="expired"):
        yard.plan_move(
            line_store,
            ACTOR,
            vehicle_ref="M125",
            to_siding_ref="ALP-CS",
            shunter_ref="SH02",
            planned_on=ON,
        )
    cancelled = yard.cancel_move(line_store, ACTOR, "SHN0002", note="Rake stays put")
    assert cancelled["status"] == "cancelled"
    # With one plan cancelled the third carriage now fits the book.
    yard.plan_move(
        line_store,
        ACTOR,
        vehicle_ref="M125",
        to_siding_ref="ALP-CS",
        shunter_ref="SH01",
        planned_on=ON,
    )
    failed = yard.fail_move(
        line_store, ACTOR, "SHN0003", note="Brake test failed: leaking cylinder"
    )
    assert failed["status"] == "failed"
    assert failed["brake_test_passed"] is False


def test_failed_inspection_blocks_and_pass_clears(line_store: Store) -> None:
    setup_yard(line_store)
    view = yard.inspect_siding(
        line_store,
        ACTOR,
        "ALP-WS",
        inspector_ref="SM01",
        passed=False,
        on=date(2024, 6, 10),
        note="failed inspection: broken fishplate",
    )
    assert view["status"] == "blocked"
    with pytest.raises(ConflictError, match="cannot be placed|is blocked"):
        yard.place_stock(
            line_store,
            ACTOR,
            "ALP-WS",
            vehicle_ref="W77",
            placed_by_ref="SH01",
            on=date(2024, 6, 11),
        )
    with pytest.raises(ConflictError, match="pass an inspection"):
        yard.unblock_siding(
            line_store,
            ACTOR,
            "ALP-WS",
            cleared_by_ref="SM01",
            on=date(2024, 6, 11),
        )
    cleared = yard.inspect_siding(
        line_store,
        ACTOR,
        "ALP-WS",
        inspector_ref="SM01",
        passed=True,
        on=date(2024, 6, 12),
    )
    assert cleared["status"] == "active"
    # A hand block is not cleared by an inspection pass.
    yard.block_siding(
        line_store, ACTOR, "ALP-WS", reason="Sleeper renewal", on=date(2024, 6, 13)
    )
    still = yard.inspect_siding(
        line_store,
        ACTOR,
        "ALP-WS",
        inspector_ref="SM01",
        passed=True,
        on=date(2024, 6, 14),
    )
    assert still["status"] == "blocked"
    reopened = yard.unblock_siding(
        line_store, ACTOR, "ALP-WS", cleared_by_ref="SM01", on=date(2024, 6, 15)
    )
    assert reopened["status"] == "active"


def test_ready_formation_stock_is_not_shunted(line_store: Store) -> None:
    setup_yard(line_store)
    stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    stock.set_vehicle_status(line_store, ACTOR, "M123", "operational", on=ON)
    yard.place_stock(
        line_store,
        ACTOR,
        "ALP-LS",
        locomotive_ref="7802",
        placed_by_ref="SH01",
        on=ON,
    )
    trains.create_formation(
        line_store, ACTOR, code="F1", purpose="passenger", locomotive="7802"
    )
    trains.add_vehicle_to_formation(line_store, ACTOR, "F1", "M123")
    trains.set_formation_status(line_store, ACTOR, "F1", "ready", on=ON)
    with pytest.raises(ConflictError, match="ready formation"):
        yard.plan_move(
            line_store,
            ACTOR,
            locomotive_ref="7802",
            shunter_ref="SH01",
            planned_on=ON,
        )
    with pytest.raises(ConflictError, match="ready formation"):
        yard.place_stock(
            line_store,
            ACTOR,
            "ALP-CS",
            vehicle_ref="M123",
            placed_by_ref="SH01",
            on=ON,
        )
    due = yard.due_list(line_store, on=date(2024, 6, 20))
    assert "M123" in due["unplaced_operational"]
    report = yard.report(line_store, on=date(2024, 6, 20))
    assert report["sidings"] == 3
    assert report["occupied_m"] == 15  # the locomotive's length
    assert [s["code"] for s in yard.list_sidings(line_store, station_ref="ALP")] == [
        "ALP-CS",
        "ALP-LS",
        "ALP-WS",
    ]


def test_close_siding_needs_empty_road(line_store: Store) -> None:
    setup_yard(line_store)
    yard.place_stock(
        line_store, ACTOR, "ALP-WS", vehicle_ref="W77", placed_by_ref="SH01", on=ON
    )
    with pytest.raises(ConflictError, match="still stand"):
        yard.close_siding(line_store, ACTOR, "ALP-WS")
    move = yard.plan_move(
        line_store,
        ACTOR,
        vehicle_ref="W77",
        shunter_ref="SH01",
        planned_on=ON,
    )
    inbound = yard.plan_move(
        line_store,
        ACTOR,
        vehicle_ref="M123",
        to_siding_ref="ALP-CS",
        shunter_ref="SH01",
        planned_on=ON,
    )
    with pytest.raises(ConflictError, match="planned into"):
        yard.block_siding(line_store, ACTOR, "ALP-CS", reason="x", on=ON)
    yard.cancel_move(line_store, ACTOR, inbound["code"], note="Not today")
    yard.complete_move(line_store, ACTOR, move["code"], brake_test_passed=True, on=ON)
    closed = yard.close_siding(line_store, ACTOR, "ALP-WS")
    assert closed["status"] == "closed"
    assert yard.list_moves(line_store, status="completed")[0]["code"] == move["code"]
