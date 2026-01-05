"""Departures: boards, next trains and journey options."""

from __future__ import annotations

import pytest
from conftest import ACTOR
from test_trains import ON, plan, ready_passenger

from whistlepost import departures, trains
from whistlepost.errors import ValidationError
from whistlepost.store import Store


def seed(store: Store) -> None:
    ready_passenger(store)
    plan(store)  # 2A01 ALP 09:00 -> CIN 09:35
    trains.set_service_status(store, ACTOR, "2A01", "confirmed")
    plan(
        store,
        code="2A02",
        from_station="CIN",
        to_station="ALP",
        depart_min=11 * 60,
        arrive_min=11 * 60 + 35,
    )
    trains.set_service_status(store, ACTOR, "2A02", "confirmed")


def test_board_interpolates_intermediate_calls(line_store: Store) -> None:
    seed(line_store)
    board = departures.board(line_store, "BEX", on=ON)
    assert board["count"] == 2
    first, second = board["departures"]
    assert first["service"] == "2A01"
    assert first["destination"] == "Cinderford"
    # Bexhill Road is 6.4 of 11.8 km: 09:00 + 19 of 35 minutes.
    assert first["time"] == "09:19"
    assert first["calling_at"] == ["CIN"]
    assert first["is_origin"] is False
    assert second["service"] == "2A02"
    assert second["calling_at"] == ["ALP"]


def test_next_departures_skips_past_and_terminus(
    line_store: Store,
) -> None:
    seed(line_store)
    nxt = departures.next_departures(line_store, "BEX", on=ON, after_min=9 * 60 + 10)
    assert [row["service"] for row in nxt["departures"]] == ["2A01", "2A02"]
    later = departures.next_departures(line_store, "BEX", on=ON, after_min=9 * 60 + 20)
    assert [row["service"] for row in later["departures"]] == ["2A02"]
    terminus = departures.next_departures(line_store, "CIN", on=ON)
    assert [row["service"] for row in terminus["departures"]] == ["2A02"]


def test_cancelled_stays_on_board_but_not_catchable(
    line_store: Store,
) -> None:
    seed(line_store)
    trains.set_service_status(line_store, ACTOR, "2A01", "cancelled")
    board = departures.board(line_store, "ALP", on=ON)
    cancelled = [r for r in board["departures"] if r["status"] == "cancelled"]
    assert [r["service"] for r in cancelled] == ["2A01"]
    assert board["cancelled"] == 1
    nxt = departures.next_departures(line_store, "ALP", on=ON)
    assert nxt["departures"] == []
    journey = departures.journey(line_store, "ALP", "CIN", on=ON)
    assert journey["options"] == []


def test_journey_direct_and_connection_rules(line_store: Store) -> None:
    seed(line_store)
    plan(
        store=line_store,
        code="2A03",
        from_station="ALP",
        to_station="BEX",
        depart_min=10 * 60,
        arrive_min=10 * 60 + 20,
    )
    plan(
        store=line_store,
        code="2A04",
        from_station="BEX",
        to_station="CIN",
        depart_min=10 * 60 + 23,
        arrive_min=10 * 60 + 45,
    )
    journey = departures.journey(line_store, "ALP", "CIN", on=ON)
    direct = [o for o in journey["options"] if o["changes"] == 0]
    assert direct[0]["legs"][0]["service"] == "2A01"
    assert direct[0]["duration_min"] == 35
    # The 3-minute connection is under the 5-minute minimum; the
    # only one-change option rides 2A01 to Bexhill and waits.
    tight = [o for o in journey["options"] if o["changes"] == 1]
    assert [o["legs"][0]["service"] for o in tight] == ["2A01"]
    relaxed = departures.journey(line_store, "ALP", "CIN", on=ON, min_connection_min=3)
    changes = [
        o
        for o in relaxed["options"]
        if o["changes"] == 1 and o["connection_min"] == 3
    ]
    assert len(changes) == 1
    assert changes[0]["change_at"] == "BEX"
    assert changes[0]["arrive"] == "10:45"
    with pytest.raises(ValidationError, match="two different"):
        departures.journey(line_store, "ALP", "ALP", on=ON)


def test_timetable_day_calling_pattern(line_store: Store) -> None:
    seed(line_store)
    day = departures.timetable_day(line_store, on=ON)
    assert day["count"] == 2
    first = day["services"][0]
    assert [call["station"] for call in first["calls"]] == [
        "ALP",
        "BEX",
        "CIN",
    ]
    assert first["calls"][0]["time"] == "09:00"
    assert first["calls"][-1]["time"] == "09:35"
